#!/usr/bin/env python3
"""PS4 Custom Garlic-LLM Auto-Downloader, Local Model Builder, Validator, 150 GiB Planner & 1-Stream FTP Uploader.

Pure Python standard library for downloading, validation, planning, and FTP delivery
(uses local `numpy` + `garlic-llm-main/pc/*` for 9B/27B conversion, and optional
`torch`/`transformers`/`peft` only when merging a PEFT LoRA adapter locally).

Capabilities:
1. Auto-download official stock Garlic LLM v1.22 `.pkg`s from HuggingFace with
   resumable HTTP `Range:` downloads, `.part` atomic rename, SHA-256 verification,
   `\x7fCNT` header check, and dual Master Killswitch polling.
2. Auto-download HuggingFace model files (`config.json`, `*.safetensors`, `*.gguf`, etc.)
   using pure stdlib HTTPS (`Range:` resume, redirect token stripping, `.part` cleanup).
3. Build PS4-ready Qwen3.5-9B (`PMQ5`) folders 100% locally WITHOUT a Modal cloud account:
   optional BF16 PEFT LoRA merge -> `pc/checkpoint.py` validation -> local `q4`/`q3`
   `<slug>-mix.bin/.json` writer -> `pc/convert_9b_q4s.py --mix=... --out=models/<slug>`.
4. Build PS4-ready Ternary Bonsai 2.5 27B (`PMT5`) folders via HF GGUF auto-discovery
   -> `pc/variant_27b.py --gguf=... --base=... --out=models/<slug>`.
5. <10 ms binary pre-flight validator mirroring `chat/models.c` (`PMQ5`/`PMT5`/`PMTP`),
   configurable PS4 HDD 2x peak budget planner, and 1-stream GoldHEN FTP with 64-bit `LIST`.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import ftplib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import build_work as _build_work
except ImportError:  # pragma: no cover - supports standalone drop-in execution
    _build_work = None  # type: ignore[assignment]

RESERVED_STOCK_IDS = frozenset({
    "PSAI00001",
    "PSAI00002",
    "PSAI00003",
    "PSAI00009",
    "PSAI00027",
    "PSAI00029",
    "GARLIC009",
    "GARLIC027",
    "GARLIC927",
    "GRLC00009",
    "GRLC00027",
    "GRLC92700",
})

FORBIDDEN_FTP_PREFIXES = (
    "/system",
    "/system_ex",
    "/update",
    "/dev_flash",
    "/dev_blind",
    "/dev_rewrite",
    "/preinst",
    "flash:",
    "nand:",
)

STOCK_GARLIC_V1_22_PKGS: dict[str, dict[str, Any]] = {
    "9b": {
        "filename": "Garlic-LLM-9B-1.22.pkg",
        "url": "https://huggingface.co/garlic-llm/garlic-llm-ps4/resolve/main/Garlic-LLM-9B-1.22.pkg",
        "sha256": "dcfbb87dbaf1a62b245af4ca0482718dd7a13d8b0652c372d18c4d6dd517c2bc",
        "approx_gb": 6.03,
        "title_id": "PSAI00001",
    },
    "27b": {
        "filename": "Garlic-LLM-27B-1.22.pkg",
        "url": "https://huggingface.co/garlic-llm/garlic-llm-ps4/resolve/main/Garlic-LLM-27B-1.22.pkg",
        "sha256": "e4803c71c9f52ca0ab6426f6e90726ea36cbeea4b8d51493a7e25555f1a131b8",
        "approx_gb": 6.81,
        "title_id": "PSAI00027",
    },
    "dual": {
        "filename": "Garlic-LLM-9B-27B-1.22.pkg",
        "url": "https://huggingface.co/garlic-llm/garlic-llm-ps4/resolve/main/Garlic-LLM-9B-27B-1.22.pkg",
        "sha256": "a39b7148198647384edebf724e98e07cd40b3cfb60a4e30b5e8d1bdbcbe5d2ae",
        "approx_gb": 12.1,
        "title_id": "PSAI00001",
    },
}

IDX_PATH_OFF = 52
MTP_PATH_OFF = 8
PATH_LEN = 128
FMT_EMBED_ROWS = 4
FMT_T27_EMBED = 10


@dataclass(frozen=True)
class ModelPreset:
    slug: str
    engine: str  # "9b" | "27b" | "4b" | "2b"
    hf_source: str
    base_model: str
    is_lora: bool
    approx_gib: float
    has_mtp: bool
    role: str
    notes: str


CURATED_PS4_PRESETS: dict[str, ModelPreset] = {
    "qwen35-9b-stock": ModelPreset(
        slug="qwen35-9b-stock",
        engine="9b",
        hf_source="Qwen/Qwen3.5-9B",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=True,
        role="baseline",
        notes="Official Qwen3.5-9B baseline (PMQ5 + MTP head; 41-60 t/s).",
    ),
    "garlic-decomp-lifter-9b": ModelPreset(
        slug="garlic-decomp-lifter-9b",
        engine="9b",
        hf_source="freeqaz/decomp-synth-lifter-v14-evalformat-qwen3.5-9b-lora",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=True,
        approx_gib=4.52,
        has_mtp=True,
        role="decomp",
        notes="Xbox 360 MSVC PowerPC objdiff -> matching C++ multi-turn specialist (merges PEFT LoRA in BF16 first).",
    ),
    "qwopus-9b-coder-flash-v2": ModelPreset(
        slug="qwopus-9b-coder-flash-v2",
        engine="9b",
        hf_source="Jackrong/Qwopus3.5-9B-Coder-Flash-v2",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=True,
        role="coder",
        notes="Cuts wasted reasoning tokens ~79% while keeping MTP speculative weights intact.",
    ),
    "qwen35-9b-rl-if-math": ModelPreset(
        slug="qwen35-9b-rl-if-math",
        engine="9b",
        hf_source="wflying/Qwen3.5-9B-RL-IF-MATH-LOGIC",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=True,
        role="math",
        notes="Trained for enable_thinking=False; fast 1-2s ORACLE_EXEC / NEED_WIKI turns.",
    ),
    "deepseek-v4-pro-qwen35-9b": ModelPreset(
        slug="deepseek-v4-pro-qwen35-9b",
        engine="9b",
        hf_source="Jackrong/DeepSeek-V4-Pro-Qwen3.5-9B",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=True,
        role="stem",
        notes="Strong STEM/math & strict output format compliance on 9B engine.",
    ),
    "ornith-1.5-9b": ModelPreset(
        slug="ornith-1.5-9b",
        engine="9b",
        hf_source="ornith-ai/Ornith-1.5-9B",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=True,
        role="general",
        notes="MIT-licensed Qwen3.5-vocab 9B with MTP head (proven in garlicornith / Station AI).",
    ),
    "qwen35-9b-abliterated": ModelPreset(
        slug="qwen35-9b-abliterated",
        engine="9b",
        hf_source="huihui-ai/Huihui-Qwen3.5-9B-abliterated",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=False,
        role="re_unfiltered",
        notes="Abliterated Qwen3.5-9B BF16 checkpoint; eliminates false refusals on binary RE & patching.",
    ),
    "qwopus-9b-abliterated": ModelPreset(
        slug="qwopus-9b-abliterated",
        engine="9b",
        hf_source="Jackrong/Qwopus3.5-9B-Abliterated",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=False,
        approx_gib=4.52,
        has_mtp=False,
        role="coder_re",
        notes="Qwopus 3.5 9B coding strength with zero false refusals on reverse-engineering prompts.",
    ),
    "bonsai-27b-stock": ModelPreset(
        slug="bonsai-27b-stock",
        engine="27b",
        hf_source="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        base_model="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        is_lora=False,
        approx_gib=5.64,
        has_mtp=True,
        role="baseline_27b",
        notes="Official Ternary Bonsai 2.5 27B PTQ1_0 baseline (91% MATH-500, 17-20 t/s on PS4).",
    ),
    "bonsai-27b-uncensored": ModelPreset(
        slug="bonsai-27b-uncensored",
        engine="27b",
        hf_source="AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF",
        base_model="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        is_lora=False,
        approx_gib=5.64,
        has_mtp=True,
        role="deep_re",
        notes="Exact byte-for-byte PTQ1_0 ternary drop-in (AtomicChat, 81.2% MMLU); zero false RE refusals.",
    ),
    "bonsai-27b-uncensored-morse": ModelPreset(
        slug="bonsai-27b-uncensored-morse",
        engine="27b",
        hf_source="Morse-AI/Ternary-Bonsai-2.5-27B-Uncensored-GGUF",
        base_model="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        is_lora=False,
        approx_gib=5.64,
        has_mtp=False,
        role="deep_re_alt",
        notes="Alternative Morse-AI PTQ1_0 ternary 27B drop-in preserving FP16 scales with zero RE refusals.",
    ),
    "qwen35-4b-fast": ModelPreset(
        slug="qwen35-4b-fast",
        engine="4b",
        hf_source="Qwen/Qwen3.5-4B",
        base_model="Qwen/Qwen3.5-4B",
        is_lora=False,
        approx_gib=2.50,
        has_mtp=False,
        role="fast",
        notes="Fast triage & log parsing tier (requires garlic-llm --4b / pc/convert_4b* converter).",
    ),
}


class _NoAuthAcrossHosts(urllib.request.HTTPRedirectHandler):
    """Strip Authorization header when HuggingFace redirects to a CDN host."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            if urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
                new_req.remove_header("Authorization")
        return new_req


_HF_OPENER = urllib.request.build_opener(_NoAuthAcrossHosts)


def check_dual_killswitch(extra_roots: Sequence[Path | str] = ()) -> str | None:
    """Fail-closed check across both GARLIC_MASTER_OFF and GARLIC_SUITE_OFF / SUITE_OFF.flag."""
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = [Path(r) for r in extra_roots if r]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    roots.append((Path(xdg) if xdg else Path.home() / ".config") / "garlic-queue")
    if os.name == "nt" and os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "garlic-queue")
    for root in roots:
        for rel in (
            "MASTER_OFF",
            "SUITE_OFF.flag",
            "GARLIC_MASTER_OFF",
            "data/MASTER_OFF",
            ".garlic_portable/state/SUITE_OFF.flag",
        ):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({root / rel})"
            except OSError:
                continue
    return None


def is_private_lan_host(host: str) -> bool:
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback)


def sanitize_slug(raw: str) -> str:
    """Normalize a HuggingFace repo or folder name into a valid <=32-byte PS4 model slug."""
    tail = (raw or "").strip().split("@")[0].rstrip("/").rsplit("/", 1)[-1]
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", tail).strip(".-")
    clean = clean[:32] or "custom-model"
    return clean


def model_name_ok(name: str) -> bool:
    """Mirrors chat/models.c model_name_ok(): 1..32 UTF-8 bytes, no '/', '\\', ctrl, or leading '.'."""
    if not isinstance(name, str) or not name:
        return False
    try:
        raw = name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if not (1 <= len(raw) <= 32):
        return False
    if name.startswith(".") or "/" in name or "\\" in name:
        return False
    return not any(ord(c) < 0x20 or ord(c) == 0x7F for c in name)


def _hf_headers(token: str | None = None) -> dict[str, str]:
    headers = {"User-Agent": "garlic-queue-ps4-model-porter/1.0"}
    tok = (token if token is not None else os.environ.get("HF_TOKEN", "")).strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def download_file_resumable(
    url: str,
    dest: Path | str,
    *,
    expected_sha256: str = "",
    hf_token: str | None = None,
    timeout_seconds: float = 60.0,
    chunk_bytes: int = 1024 * 1024,
    extra_killswitch_roots: Sequence[Path | str] = (),
    log_fn: Callable[[str], None] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Download an HTTPS file with HTTP Range resume, `.part` atomic rename, SHA-256 check, and killswitch polling."""
    ks = check_dual_killswitch(extra_killswitch_roots)
    if ks:
        raise RuntimeError(ks)
    parsed = urllib.parse.urlsplit((url or "").strip())
    if parsed.scheme not in ("https", "http"):
        raise ValueError(f"Unsupported download URL scheme: {url!r}")

    target = Path(dest).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    say = log_fn or (lambda _m: None)

    if target.is_file() and target.stat().st_size > 0:
        if not expected_sha256:
            return {"ok": True, "path": str(target), "bytes": target.stat().st_size, "resumed": False, "cached": True}
        existing_hash = _sha256_file(target)
        if existing_hash.lower() == expected_sha256.lower():
            say(f"[OK] Cached & SHA-256 verified: {target.name}")
            return {"ok": True, "path": str(target), "bytes": target.stat().st_size, "sha256": existing_hash, "cached": True}
        say(f"[WARN] Cached {target.name} SHA-256 mismatch; re-downloading.")
        target.unlink()

    existing_part = part.stat().st_size if part.is_file() else 0
    headers = _hf_headers(hf_token)
    if existing_part > 0:
        headers["Range"] = f"bytes={existing_part}-"

    req = urllib.request.Request(url, headers=headers, method="GET")
    open_fn = opener or _HF_OPENER.open
    resumed = False
    try:
        resp_ctx = open_fn(req, timeout=float(timeout_seconds))
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing_part > 0:
            # Range not satisfiable -> restart cleanly from byte 0
            part.unlink(missing_ok=True)
            existing_part = 0
            headers.pop("Range", None)
            req = urllib.request.Request(url, headers=headers, method="GET")
            resp_ctx = open_fn(req, timeout=float(timeout_seconds))
        else:
            raise

    with resp_ctx as resp:
        status = getattr(resp, "status", 200)
        if status == 206 and existing_part > 0:
            resumed = True
            mode = "ab"
            written = existing_part
        else:
            mode = "wb"
            written = 0

        next_log = written + (128 * 1024 * 1024)
        with part.open(mode) as fh:
            while True:
                ks_now = check_dual_killswitch(extra_killswitch_roots)
                if ks_now:
                    raise RuntimeError(ks_now)
                buf = resp.read(chunk_bytes)
                if not buf:
                    break
                fh.write(buf)
                written += len(buf)
                if written >= next_log:
                    next_log = written + (128 * 1024 * 1024)
                    say(f"  downloading {target.name}: {written / (1024**2):.0f} MiB...")

    got_sha = ""
    if expected_sha256:
        got_sha = _sha256_file(part)
        if got_sha.lower() != expected_sha256.lower():
            part.unlink(missing_ok=True)
            raise RuntimeError(
                f"SHA-256 mismatch for {target.name}: expected {expected_sha256}, got {got_sha}."
            )

    os.replace(part, target)
    return {
        "ok": True,
        "path": str(target),
        "bytes": target.stat().st_size,
        "sha256": got_sha,
        "resumed": resumed,
        "cached": False,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_stock_garlic_pkg(
    variant: str,
    dest_dir: Path | str,
    *,
    verify_sha256: bool = True,
    hf_token: str | None = None,
    log_fn: Callable[[str], None] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Download an official stock Garlic LLM v1.22 `.pkg` (9b, 27b, or dual) with SHA-256 & `\x7fCNT` checks."""
    key = (variant or "").strip().lower()
    if key not in STOCK_GARLIC_V1_22_PKGS:
        raise ValueError(f"Unknown stock variant {variant!r}; choose one of {sorted(STOCK_GARLIC_V1_22_PKGS)}.")
    spec = STOCK_GARLIC_V1_22_PKGS[key]
    dst = Path(dest_dir).expanduser().resolve() / spec["filename"]
    say = log_fn or (lambda _m: None)
    say(f"[DL] Fetching official {spec['filename']} (~{spec['approx_gb']} GB) from HuggingFace...")
    res = download_file_resumable(
        spec["url"],
        dst,
        expected_sha256=spec["sha256"] if verify_sha256 else "",
        hf_token=hf_token,
        log_fn=say,
        opener=opener,
    )
    with Path(res["path"]).open("rb") as fh:
        if not fh.read(4).startswith(b"\x7fCNT"):
            raise RuntimeError(f"Downloaded file {dst.name} does not start with PS4 \\x7fCNT magic.")
    res["variant"] = key
    res["title_id"] = spec["title_id"]
    return res


def list_hf_repo_files(
    repo_id: str,
    *,
    revision: str = "main",
    hf_token: str | None = None,
    timeout_seconds: float = 30.0,
    opener: Callable[..., Any] | None = None,
) -> list[str]:
    """Query HuggingFace model metadata API to list files in `repo_id` (pure stdlib)."""
    repo = repo_id.split("@")[0].strip().strip("/")
    rev = revision or "main"
    api_url = f"https://huggingface.co/api/models/{repo}/revision/{urllib.parse.quote(rev, safe='')}"
    req = urllib.request.Request(api_url, headers=_hf_headers(hf_token), method="GET")
    open_fn = opener or _HF_OPENER.open
    with open_fn(req, timeout=float(timeout_seconds)) as resp:
        data = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace"))
    siblings = data.get("siblings") if isinstance(data, dict) else []
    files: list[str] = []
    for item in siblings or []:
        if isinstance(item, dict) and item.get("rfilename"):
            files.append(str(item["rfilename"]))
    return sorted(files)


def resolve_hf_gguf_url(
    repo_or_url: str,
    *,
    hf_token: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> tuple[str, str]:
    """Resolve a HuggingFace 27B GGUF repository or direct URL/path to `(source_url_or_path, filename)`."""
    raw = (repo_or_url or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw, raw.rsplit("/", 1)[-1].split("?")[0]
    p = Path(raw).expanduser()
    if p.is_file():
        return str(p.resolve()), p.name
    if p.is_dir():
        ggufs = sorted(p.glob("*.gguf"))
        if not ggufs:
            raise FileNotFoundError(f"No .gguf file found inside local directory: {p}")
        return str(ggufs[0].resolve()), ggufs[0].name

    repo, _, rev = raw.partition("@")
    rev = rev or "main"
    files = list_hf_repo_files(repo, revision=rev, hf_token=hf_token, opener=opener)
    ggufs = [f for f in files if f.lower().endswith(".gguf")]
    if not ggufs:
        raise FileNotFoundError(f"No .gguf files found in HuggingFace repo {repo!r}@{rev}")
    # Prefer PTQ1_0 / Q1_0 / Bonsai ternary GGUF if multiple exist
    preferred = sorted(
        ggufs,
        key=lambda fn: (
            0 if any(tag in fn.lower() for tag in ("ptq1_0", "q1_0", "bonsai", "ternary")) else 1,
            len(fn),
            fn,
        ),
    )
    chosen = preferred[0]
    url = f"https://huggingface.co/{repo}/resolve/{rev}/{urllib.parse.quote(chosen, safe='/')}"
    return url, Path(chosen).name


def download_hf_repo_files(
    repo_id: str,
    dest_dir: Path | str,
    *,
    revision: str = "main",
    suffixes: Sequence[str] = (".json", ".safetensors", ".jinja", "merges.txt"),
    hf_token: str | None = None,
    log_fn: Callable[[str], None] | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Download matching files from a HuggingFace repo into `dest_dir` with resumable `.part` downloads."""
    repo, _, rev_part = repo_id.partition("@")
    rev = rev_part or revision or "main"
    say = log_fn or (lambda _m: None)
    files = list_hf_repo_files(repo, revision=rev, hf_token=hf_token, opener=opener)
    wanted = [
        f for f in files
        if any(f.lower().endswith(s.lower()) or Path(f).name.lower() == s.lower() for s in suffixes)
    ]
    if not wanted:
        raise FileNotFoundError(f"No files matching {suffixes} found in {repo}@{rev}")

    root = Path(dest_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    downloaded: list[str] = []
    for rel in wanted:
        url = f"https://huggingface.co/{repo}/resolve/{rev}/{urllib.parse.quote(rel, safe='/')}"
        dst = (root / rel).resolve()
        if not str(dst).startswith(str(root)):
            raise ValueError(f"Refusing path traversal in HF filename: {rel!r}")
        say(f"[HF] Fetching {repo}/{rel}...")
        download_file_resumable(url, dst, hf_token=hf_token, log_fn=say, opener=opener)
        downloaded.append(rel)
    return {"ok": True, "repo": repo, "revision": rev, "dir": str(root), "files": downloaded}


def convert_qwen35_9b_to_mix_local(
    repo_dir: Path | str,
    src: str,
    mix_out_bin: Path | str,
    *,
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Convert any validated Qwen3.5-9B checkpoint (local folder or HF repo) to `<slug>-mix.bin/.json`
    100% locally using `garlic-llm-main/pc/{checkpoint,q3,q4}.py` + NumPy (ZERO Modal cloud needed!).
    """
    ks = check_dual_killswitch((repo_dir,))
    if ks:
        raise RuntimeError(ks)
    say = log_fn or (lambda _m: None)
    pc_dir = Path(repo_dir).expanduser().resolve() / "pc"
    if not (pc_dir / "checkpoint.py").is_file() or not (pc_dir / "q4.py").is_file() or not (pc_dir / "q3.py").is_file():
        raise FileNotFoundError(f"Missing pc/checkpoint.py, pc/q4.py, or pc/q3.py inside {repo_dir}")

    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Local 9B conversion requires numpy (`pip install numpy`).") from exc

    pc_str = str(pc_dir)
    if pc_str not in sys.path:
        sys.path.insert(0, pc_str)
    import checkpoint as ck_mod  # type: ignore[import-not-found]
    import q3 as q3_mod  # type: ignore[import-not-found]
    import q4 as q4_mod  # type: ignore[import-not-found]

    say(f"[9B] Checking Qwen3.5-9B tensor shapes & config for {src} ...")
    ck = ck_mod.Checkpoint(src)
    ck_mod.check(ck)
    cfg = ck.text_config if hasattr(ck, "text_config") else ck.config.get("text_config", ck.config)
    prefix = ck.prefix

    out_bin = Path(mix_out_bin).expanduser().resolve()
    out_json = out_bin.with_suffix(".json")
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    tmp_bin = out_bin.with_suffix(".bin.part")
    tmp_json = out_json.with_suffix(".json.part")

    index: dict[str, Any] = {}
    offset = 0

    with tmp_bin.open("wb") as out:
        def put(key: str, data: bytes, **meta: Any) -> None:
            nonlocal offset
            pad = (-offset) % 256
            if pad:
                out.write(bytes(pad))
                offset += pad
            out.write(data)
            index[key] = dict(offset=offset, size=len(data), **meta)
            offset += len(data)

        def put_f32(key: str, arr: Any) -> None:
            put(key, np.ascontiguousarray(arr, dtype=np.float32).tobytes(), n=int(np.size(arr)))

        def put_q4i(key: str, mat: Any) -> None:
            packed, d16 = q4_mod.quantize_q4(np.ascontiguousarray(mat, dtype=np.float32))
            nib, sc = q4_mod.interleave_q4(packed, d16)
            put(key, nib + sc, rows=int(mat.shape[0]), cols=int(mat.shape[1]), scales=len(nib), fmt="q4i")

        def put_q3i(key: str, mat: Any) -> None:
            q, d16 = q3_mod.quantize_q3(np.ascontiguousarray(mat, dtype=np.float32))
            words, sc = q3_mod.interleave_q3(q, d16)
            put(key, words + sc, rows=int(mat.shape[0]), cols=int(mat.shape[1]), scales=len(words), fmt="q3i")

        put_f32("final_norm", 1.0 + ck.tensor(prefix + "norm.weight"))
        nh, hd = int(cfg["num_attention_heads"]), int(cfg["head_dim"])
        for i, kind in enumerate(cfg["layer_types"]):
            ks_now = check_dual_killswitch((repo_dir,))
            if ks_now:
                raise RuntimeError(ks_now)
            p = f"{prefix}layers.{i}."
            put_f32(f"{i}.attn_norm", 1.0 + ck.tensor(p + "input_layernorm.weight"))
            put_f32(f"{i}.mlp_norm", 1.0 + ck.tensor(p + "post_attention_layernorm.weight"))
            if kind == "full_attention":
                a = p + "self_attn."
                put_f32(f"{i}.q_norm", 1.0 + ck.tensor(a + "q_norm.weight"))
                put_f32(f"{i}.k_norm", 1.0 + ck.tensor(a + "k_norm.weight"))
                qg = ck.tensor(a + "q_proj.weight").reshape(nh, 2, hd, -1)
                q_mat, gate_mat = qg[:, 0].reshape(nh * hd, -1), qg[:, 1].reshape(nh * hd, -1)
                put_q4i(f"{i}.wqkv", np.concatenate([q_mat, ck.tensor(a + "k_proj.weight"), ck.tensor(a + "v_proj.weight"), gate_mat]))
                put_q4i(f"{i}.wo", ck.tensor(a + "o_proj.weight"))
            else:
                a = p + "linear_attn."
                put_q4i(
                    f"{i}.w_in",
                    np.concatenate([
                        ck.tensor(a + "in_proj_qkv.weight"),
                        ck.tensor(a + "in_proj_z.weight"),
                        ck.tensor(a + "in_proj_b.weight"),
                        ck.tensor(a + "in_proj_a.weight"),
                    ]),
                )
                put_f32(f"{i}.conv", ck.tensor(a + "conv1d.weight").reshape(-1, int(cfg["linear_conv_kernel_dim"])))
                put_f32(f"{i}.A", -np.exp(ck.tensor(a + "A_log")))
                put_f32(f"{i}.dt_bias", ck.tensor(a + "dt_bias"))
                put_f32(f"{i}.gnorm", ck.tensor(a + "norm.weight"))
                put_q4i(f"{i}.wout", ck.tensor(a + "out_proj.weight"))
            put_q3i(f"{i}.wgu", np.concatenate([ck.tensor(p + "mlp.gate_proj.weight"), ck.tensor(p + "mlp.up_proj.weight")]))
            put_q4i(f"{i}.wdown", ck.tensor(p + "mlp.down_proj.weight"))
            say(f"  [9B mix] layer {i + 1}/{len(cfg['layer_types'])} ({kind}) -> {offset / (1024**2):.0f} MiB")

        put_q4i("lm_head", ck.tensor("lm_head.weight"))
        gpu_size = (offset + 4095) // 4096 * 4096
        if gpu_size > offset:
            out.write(bytes(gpu_size - offset))
            offset = gpu_size

        emb = ck.tensor(prefix + "embed_tokens.weight")
        rows, cols = int(emb.shape[0]), int(emb.shape[1])
        rowbytes = cols // 2 + (cols // 32) * 2
        start = offset
        for r0 in range(0, rows, 8192):
            packed, d16 = q4_mod.quantize_q4(emb[r0 : r0 + 8192])
            out.write(np.concatenate([packed, d16.view(np.uint8)], axis=1).tobytes())
        offset = start + rows * rowbytes
        index["embed"] = dict(
            offset=start,
            size=rows * rowbytes,
            rows=rows,
            cols=cols,
            scales=cols // 2,
            rowbytes=rowbytes,
            fmt="q4row",
        )

    tmp_json.write_text(
        json.dumps(dict(config=cfg, size=offset, gpu_size=gpu_size, tensors=index, checkpoint=str(src)), indent=1),
        encoding="utf-8",
    )
    os.replace(tmp_bin, out_bin)
    os.replace(tmp_json, out_json)
    say(f"[OK] Wrote local 9B mix: {out_bin.name} ({offset / (1024**2):.1f} MiB)")
    return {"ok": True, "mix_bin": str(out_bin), "mix_json": str(out_json), "bytes": offset, "has_mtp": bool(getattr(ck, "has_mtp", False))}


def merge_peft_lora_local(
    base_model: str,
    lora_repo: str,
    out_dir: Path | str,
    *,
    runner: Callable[..., Any] = subprocess.run,
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Auto-download & merge a PEFT LoRA adapter into `base_model` in BF16 on CPU/local disk."""
    ks = check_dual_killswitch((out_dir,))
    if ks:
        raise RuntimeError(ks)
    say = log_fn or (lambda _m: None)
    dst = Path(out_dir).expanduser().resolve()
    if (dst / "config.json").is_file() and (dst / "model.safetensors.index.json").is_file():
        say(f"[OK] Reusing already-merged BF16 checkpoint at {dst}")
        return {"ok": True, "merged_dir": str(dst), "cached": True}

    dst.mkdir(parents=True, exist_ok=True)
    merge_code = (
        "import sys; "
        "import torch; "
        "from transformers import AutoModelForCausalLM, AutoTokenizer; "
        "from peft import PeftModel; "
        "base_id, lora_id, out_path = sys.argv[1], sys.argv[2], sys.argv[3]; "
        "base = AutoModelForCausalLM.from_pretrained(base_id, torch_dtype=torch.bfloat16, device_map='cpu'); "
        "merged = PeftModel.from_pretrained(base, lora_id).merge_and_unload(); "
        "merged.save_pretrained(out_path, max_shard_size='4GB'); "
        "AutoTokenizer.from_pretrained(base_id).save_pretrained(out_path)"
    )
    say(f"[LoRA] Downloading & merging {lora_repo} into {base_model} (BF16 CPU) -> {dst} ...")
    proc = runner(
        [sys.executable, "-c", merge_code, base_model, lora_repo, str(dst)],
        capture_output=True,
        text=True,
        timeout=3600,
    )
    if getattr(proc, "returncode", 1) != 0:
        err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", ""))[-600:]
        hint = ""
        if "No module named" in err:
            hint = " Install LoRA merge deps first: pip install torch transformers peft safetensors accelerate"
        raise RuntimeError(f"PEFT LoRA merge failed (exit {getattr(proc, 'returncode', 1)}): {err}{hint}")
    return {"ok": True, "merged_dir": str(dst), "cached": False}


def build_ps4_model_folder(
    repo_dir: Path | str,
    model_spec: str,
    *,
    slug: str = "",
    engine: str = "",
    base_model: str = "",
    is_lora: bool | None = None,
    out_dir: Path | str | None = None,
    base_27b_weights: Path | str | None = None,
    download_hf_first: bool = False,
    keep_mix_cache: bool = False,
    work_dir: Path | str | None = None,
    clean_cache_after: bool = False,
    hf_token: str | None = None,
    runner: Callable[..., Any] = subprocess.run,
    log_fn: Callable[[str], None] | None = None,
    opener: Callable[..., Any] | None = None,
    mix_builder: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """End-to-end auto-download + convert + validate a PS4 Garlic-LLM model folder (`PMQ5` 9B or `PMT5` 27B).

    Accepts either a preset slug from `CURATED_PS4_PRESETS`, a HuggingFace `owner/repo`,
    a direct `.gguf` URL, or a local checkpoint folder.
    """
    ks = check_dual_killswitch((repo_dir,))
    if ks:
        return {"ok": False, "error": ks}
    say = log_fn or (lambda _m: None)
    repo = Path(repo_dir).expanduser().resolve()
    pc_dir = repo / "pc"

    preset = CURATED_PS4_PRESETS.get(model_spec)
    if preset is not None:
        final_slug = sanitize_slug(slug or preset.slug)
        final_engine = (engine or preset.engine).lower()
        hf_src = preset.hf_source
        final_base = base_model or preset.base_model
        lora_flag = preset.is_lora if is_lora is None else bool(is_lora)
    else:
        final_slug = sanitize_slug(slug or model_spec)
        hf_src = model_spec.strip()
        final_engine = (engine or ("27b" if ("27b" in hf_src.lower() or "bonsai" in hf_src.lower() or hf_src.lower().endswith(".gguf")) else "9b")).lower()
        final_base = base_model or ("prism-ml/Ternary-Bonsai-2.5-27B-GGUF" if final_engine == "27b" else "Qwen/Qwen3.5-9B")
        lora_flag = bool(is_lora) if is_lora is not None else ("lora" in hf_src.lower())

    target_dir = Path(out_dir).expanduser().resolve() if out_dir else (repo / "models" / final_slug)
    builtin_9b = repo / "chat" / "assets_9b" / "model.idx"
    builtin_27b = repo / "chat" / "assets_27b" / "model.idx"

    # Fast path: already built and valid on disk!
    if target_dir.is_dir():
        ref = builtin_27b if (final_engine == "27b" and builtin_27b.is_file()) else (builtin_9b if builtin_9b.is_file() else None)
        existing_val = validate_ps4_model_folder(target_dir, builtin_idx=ref)
        if existing_val.get("ok"):
            say(f"[OK] Model {final_slug} already built & verified at {target_dir} ({existing_val['folder_gib']} GiB)")
            return {"ok": True, "cached": True, "model_dir": str(target_dir), "validation": existing_val}

    explicit_work = work_dir or os.environ.get("GARLIC_WORK_DIR_PS4") or os.environ.get("GARLIC_WORK_DIR")
    if explicit_work and _build_work is not None:
        work_base = _build_work.resolve_work_dir("ps4", override=work_dir, create=True)
        cache_root = work_base / "model_cache" / final_slug
        sub_env: dict[str, str] | None = _build_work.build_subprocess_env(work_base)
    elif explicit_work:
        work_base = Path(str(explicit_work)).expanduser().resolve()
        cache_root = work_base / "model_cache" / final_slug
        sub_env = dict(os.environ)
        sub_env["TMPDIR"] = sub_env["TEMP"] = sub_env["TMP"] = str(work_base / "tmp")
        (work_base / "tmp").mkdir(parents=True, exist_ok=True)
    else:
        cache_root = repo / ".runtime" / "model_build_cache" / final_slug
        sub_env = _build_work.build_subprocess_env(repo / ".runtime" / "work" / "ps4") if _build_work is not None else None
    cache_root.mkdir(parents=True, exist_ok=True)

    # ---- ENGINE 27B (Ternary Bonsai 2.5 27B PTQ1_0 GGUF -> pc/variant_27b.py) ----
    if final_engine == "27b":
        variant_script = pc_dir / "variant_27b.py"
        if not variant_script.is_file():
            return {"ok": False, "error": f"Missing {variant_script}; point repo_dir to a garlic-llm v1.22 clone."}
        base_bin = (
            Path(base_27b_weights).expanduser().resolve()
            if base_27b_weights
            else (repo / "models" / "bonsai-2.5-27b-t1.bin")
        )
        if not base_bin.is_file() and not str(base_27b_weights or "").startswith(("http://", "https://")):
            return {
                "ok": False,
                "status": "missing_base_27b",
                "error": (
                    f"Missing built-in 27B base weights at {base_bin}. "
                    "Supply --base-27b <path_or_url_to_bonsai-2.5-27b-t1.bin> (from your PS4 /data/ or Garlic-LLM-27B build)."
                ),
            }

        gguf_src, gguf_name = resolve_hf_gguf_url(hf_src, hf_token=hf_token, opener=opener)
        if download_hf_first and gguf_src.startswith(("http://", "https://")):
            dl = download_file_resumable(gguf_src, cache_root / gguf_name, hf_token=hf_token, log_fn=say, opener=opener)
            gguf_src = dl["path"]

        say(f"[27B] Checking GGUF compatibility via pc/variant_27b.py --check ({gguf_name})...")
        chk_kwargs: dict[str, Any] = {"cwd": str(repo), "capture_output": True, "text": True, "timeout": 120}
        if sub_env is not None:
            chk_kwargs["env"] = sub_env
        chk = runner(
            [sys.executable, str(variant_script), f"--gguf={gguf_src}", "--check"],
            **chk_kwargs,
        )
        if getattr(chk, "returncode", 1) != 0:
            err = (getattr(chk, "stderr", "") or getattr(chk, "stdout", ""))[-500:]
            return {"ok": False, "status": "gguf_check_failed", "error": f"27B GGUF incompatible: {err}"}

        target_dir.mkdir(parents=True, exist_ok=True)
        say(f"[27B] Converting {gguf_name} -> {target_dir} via pc/variant_27b.py...")
        base_arg = str(base_27b_weights) if str(base_27b_weights or "").startswith(("http://", "https://")) else str(base_bin)
        conv_kwargs: dict[str, Any] = {"cwd": str(repo), "capture_output": True, "text": True, "timeout": 3600}
        if sub_env is not None:
            conv_kwargs["env"] = sub_env
        conv = runner(
            [
                sys.executable,
                str(variant_script),
                f"--gguf={gguf_src}",
                f"--base={base_arg}",
                f"--out={target_dir}",
                f"--cache={cache_root / 'gguf_ranges'}",
            ],
            **conv_kwargs,
        )
        if getattr(conv, "returncode", 1) != 0:
            err = (getattr(conv, "stderr", "") or getattr(conv, "stdout", ""))[-600:]
            return {"ok": False, "status": "variant_27b_failed", "error": err}

        val = validate_ps4_model_folder(target_dir, builtin_idx=builtin_27b if builtin_27b.is_file() else None)
        if clean_cache_after and val.get("ok"):
            shutil.rmtree(cache_root, ignore_errors=True)
        return {"ok": bool(val.get("ok")), "cached": False, "model_dir": str(target_dir), "cache_dir": str(cache_root), "validation": val}

    # ---- ENGINE 9B (Qwen3.5-9B -> optional LoRA merge -> local mix -> pc/convert_9b_q4s.py) ----
    if final_engine == "9b":
        conv_q4s = pc_dir / "convert_9b_q4s.py"
        if not conv_q4s.is_file():
            return {"ok": False, "error": f"Missing {conv_q4s}; point repo_dir to a garlic-llm v1.22 clone."}

        checkpoint_src = hf_src
        if lora_flag:
            merged_dir = cache_root / "merged_bf16"
            merge_peft_lora_local(final_base, hf_src, merged_dir, runner=runner, log_fn=say)
            checkpoint_src = str(merged_dir)
        elif download_hf_first and not Path(hf_src).expanduser().is_dir():
            local_hf = cache_root / "hf_snapshot"
            download_hf_repo_files(hf_src, local_hf, hf_token=hf_token, log_fn=say, opener=opener)
            checkpoint_src = str(local_hf)

        mix_bin = cache_root / f"{final_slug}-mix.bin"
        mix_json = mix_bin.with_suffix(".json")
        if not (mix_bin.is_file() and mix_json.is_file()):
            mk_mix = mix_builder or convert_qwen35_9b_to_mix_local
            mk_mix(repo, checkpoint_src, mix_bin, log_fn=say)
        else:
            say(f"[OK] Reusing cached 9B mix file: {mix_bin.name}")

        target_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            str(conv_q4s),
            f"--mix={mix_bin}",
            f"--out={target_dir}",
            f"--src={checkpoint_src}",
        ]
        say(f"[9B] Packing PS4 SWAR PMQ5 folder via pc/convert_9b_q4s.py -> {target_dir} ...")
        q4s_kwargs: dict[str, Any] = {"cwd": str(repo), "capture_output": True, "text": True, "timeout": 3600}
        if sub_env is not None:
            q4s_kwargs["env"] = sub_env
        proc = runner(cmd, **q4s_kwargs)
        if getattr(proc, "returncode", 1) != 0:
            err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", ""))[-600:]
            return {"ok": False, "status": "convert_9b_q4s_failed", "error": err}

        if not keep_mix_cache:
            mix_bin.unlink(missing_ok=True)
            mix_json.unlink(missing_ok=True)

        val = validate_ps4_model_folder(target_dir, builtin_idx=builtin_9b if builtin_9b.is_file() else None)
        if clean_cache_after and val.get("ok"):
            shutil.rmtree(cache_root, ignore_errors=True)
        return {"ok": bool(val.get("ok")), "cached": False, "model_dir": str(target_dir), "cache_dir": str(cache_root), "validation": val}

    # ---- ENGINE 4B (Qwen3.5-4B -> optional pc/convert_4b*.py if present in repo) ----
    if final_engine == "4b":
        conv_4b = next(
            (cand for cand in (pc_dir / "convert_4b_q4i.py", pc_dir / "convert_4b.py") if cand.is_file()),
            None,
        )
        if conv_4b is None:
            return {
                "ok": False,
                "status": "unsupported_engine",
                "error": (
                    "Selected 4B preset requires `pc/convert_4b_q4i.py` (or `build_chat.py --4b`) inside garlic-llm. "
                    "For custom GRLCCST01 dual 9B+27B multi-model PKGs, select 9B (PMQ5) or 27B (PMT5) models."
                ),
            }
        target_dir.mkdir(parents=True, exist_ok=True)
        say(f"[4B] Converting {hf_src} -> {target_dir} via {conv_4b.name} ...")
        q4b_kwargs: dict[str, Any] = {"cwd": str(repo), "capture_output": True, "text": True, "timeout": 3600}
        if sub_env is not None:
            q4b_kwargs["env"] = sub_env
        proc4 = runner([sys.executable, str(conv_4b), f"--src={hf_src}", f"--out={target_dir}"], **q4b_kwargs)
        if getattr(proc4, "returncode", 1) != 0:
            err = (getattr(proc4, "stderr", "") or getattr(proc4, "stdout", ""))[-600:]
            return {"ok": False, "status": "convert_4b_failed", "error": err}
        val4 = validate_ps4_model_folder(target_dir)
        return {"ok": bool(val4.get("ok")), "cached": False, "model_dir": str(target_dir), "cache_dir": str(cache_root), "validation": val4}

    return {
        "ok": False,
        "status": "unsupported_engine",
        "error": f"Auto-builder currently supports '9b' (PMQ5), '27b' (PMT5), and optional '4b'; got engine={final_engine!r}.",
    }


def _idx_path_filename(idx_bytes: bytes, offset: int) -> str:
    raw = idx_bytes[offset : offset + PATH_LEN].split(b"\x00", 1)[0]
    text = raw.decode("utf-8", errors="strict")
    return text.rsplit("/", 1)[-1]


def parse_model_idx(idx_bytes: bytes) -> dict[str, Any]:
    """Parse binary PMQ5 / PMDL / PMT5 model.idx exactly like chat/models.c."""
    if len(idx_bytes) < 192:
        raise ValueError(f"model.idx too short ({len(idx_bytes)} bytes; expected >= 192)")
    magic = idx_bytes[:4]
    if magic not in (b"PMQ5", b"PMDL", b"PMT5"):
        raise ValueError(f"Unsupported model.idx magic {magic!r}; expected PMQ5, PMDL, or PMT5")
    t27 = magic == b"PMT5"
    q5 = magic == b"PMQ5"
    n_tensors = struct.unpack_from("<I", idx_bytes, 188)[0]
    rec0 = 256 if t27 else (224 if q5 else 192)
    if len(idx_bytes) < rec0:
        raise ValueError(f"Truncated header for {magic.decode('ascii')}")
    flags = struct.unpack_from("<I", idx_bytes, 224 if t27 else 220)[0] if (t27 or q5) else 0
    if not (1 <= n_tensors <= 1_000_000) or len(idx_bytes) < rec0 + n_tensors * 36:
        raise ValueError(f"Invalid tensor count {n_tensors} for index size {len(idx_bytes)}")

    recs = [struct.unpack_from("<QQIIQI", idx_bytes, rec0 + i * 36) for i in range(n_tensors)]
    end = max(off + size for off, size, *_ in recs)
    at = rec0 + n_tensors * 36
    has_ext = False
    has_embedded_mtp = False
    if t27 and (flags & 64) and at + 48 <= len(idx_bytes) and idx_bytes[at : at + 4] == b"PEXT":
        has_ext = True
        eoff, esize = struct.unpack_from("<QQ", idx_bytes, at + 32)
        end = max(end, eoff + esize)
        ne = struct.unpack_from("<I", idx_bytes, at + 4)[0]
        at += 48 + ne * 36
    if (flags & 128) and at + 24 <= len(idx_bytes) and idx_bytes[at : at + 4] == b"PMTP":
        has_embedded_mtp = True
        moff, msize = struct.unpack_from("<QQ", idx_bytes, at + 8)
        end = max(end, moff + msize)

    weights_name = _idx_path_filename(idx_bytes, IDX_PATH_OFF)
    embed_rec = recs[0]
    ids_rec = recs[-1] if (flags & 4) else None
    embed_fmt = embed_rec[5]
    vocab_bound = embed_rec[2] if embed_fmt == (FMT_T27_EMBED if t27 else FMT_EMBED_ROWS) else 0

    return {
        "magic": magic.decode("ascii"),
        "engine": "27b" if t27 else "9b",
        "n_tensors": n_tensors,
        "flags": flags,
        "expected_weights_bytes": end,
        "weights_filename": weights_name,
        "vocab_bound": vocab_bound,
        "ids_record": ids_rec,
        "has_ext": has_ext,
        "has_embedded_mtp": has_embedded_mtp,
    }


def first_idx_difference(a: bytes, b: bytes, *, skip_offset: int) -> int:
    """Return first differing byte index outside [skip_offset, skip_offset + PATH_LEN), else -1."""
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i] and not (skip_offset <= i < skip_offset + PATH_LEN):
            return i
    return n if len(a) != len(b) else -1


def validate_ps4_model_folder(
    model_dir: str | Path,
    *,
    builtin_idx: str | Path | None = None,
    builtin_mtp_idx: str | Path | None = None,
) -> dict[str, Any]:
    """<10 ms PC pre-flight check mirroring chat/models.c model_check() + model_check_mtp()."""
    folder = Path(model_dir).expanduser().resolve()
    if not folder.is_dir():
        return {"ok": False, "error": f"Model folder not found: {folder}"}
    if not model_name_ok(folder.name):
        return {"ok": False, "error": f"Invalid PS4 model folder name {folder.name!r} (1..32 UTF-8 bytes, no leading '.')"}

    own_idx_path = folder / "model.idx"
    ref_idx_path = Path(builtin_idx).expanduser().resolve() if builtin_idx else own_idx_path
    if not ref_idx_path.is_file():
        return {"ok": False, "error": f"Missing model.idx (neither builtin_idx nor {own_idx_path} exists)"}

    ref_bytes = ref_idx_path.read_bytes()
    try:
        info = parse_model_idx(ref_bytes)
    except ValueError as exc:
        return {"ok": False, "error": f"Invalid reference model.idx: {exc}"}

    if builtin_idx and own_idx_path.is_file():
        own_bytes = own_idx_path.read_bytes()
        diff_at = first_idx_difference(ref_bytes, own_bytes, skip_offset=IDX_PATH_OFF)
        if diff_at >= 0:
            return {
                "ok": False,
                "error": f"Folder model.idx differs from built-in at byte {diff_at} (incompatible shape/conversion)",
            }

    w_path = folder / info["weights_filename"]
    if not w_path.is_file():
        return {"ok": False, "error": f"Missing weights file: {w_path.name}"}
    have_size = w_path.stat().st_size
    want_size = info["expected_weights_bytes"]
    if have_size != want_size:
        return {
            "ok": False,
            "error": f"{w_path.name} has {have_size} bytes, expected {want_size} bytes (truncated or mismatched conversion)",
        }

    ids_rec = info["ids_record"]
    if ids_rec is not None and info["vocab_bound"] > 0:
        off, _sz, count, *_ = ids_rec
        bound = info["vocab_bound"]
        with w_path.open("rb") as fh:
            fh.seek(off)
            raw_ids = fh.read(count * 4)
        if len(raw_ids) != count * 4:
            return {"ok": False, "error": f"Could not read {count} token IDs at offset {off}"}
        ids = struct.unpack(f"<{count}I", raw_ids)
        bad_idx = next((i for i, tok in enumerate(ids) if tok >= bound), None)
        if bad_idx is not None:
            return {
                "ok": False,
                "error": f"Vocabulary ID entry {bad_idx} ({ids[bad_idx]}) >= vocab bound {bound}",
            }

    mtp_status = "none"
    mtp_idx_path = Path(builtin_mtp_idx).expanduser().resolve() if builtin_mtp_idx else (folder / "mtp.idx")
    if mtp_idx_path.is_file():
        mb = mtp_idx_path.read_bytes()
        if len(mb) < 156 or mb[:4] != b"PMTP":
            return {"ok": False, "error": f"Corrupt mtp.idx in {mtp_idx_path}"}
        mtp_file = _idx_path_filename(mb, MTP_PATH_OFF)
        mtp_total = struct.unpack_from("<Q", mb, 136)[0] + struct.unpack_from("<Q", mb, 144)[0]
        mtp_bin = folder / mtp_file
        if mtp_bin.is_file():
            own_mtp_idx = folder / "mtp.idx"
            if builtin_mtp_idx and own_mtp_idx.is_file():
                d_mtp = first_idx_difference(mb, own_mtp_idx.read_bytes(), skip_offset=MTP_PATH_OFF)
                if d_mtp >= 0:
                    return {"ok": False, "error": f"Folder mtp.idx differs from built-in at byte {d_mtp}"}
            if mtp_bin.stat().st_size != mtp_total:
                return {
                    "ok": False,
                    "error": f"{mtp_file} has {mtp_bin.stat().st_size} bytes, expected {mtp_total}",
                }
            mtp_status = "custom_valid"
        else:
            mtp_status = "fallback_builtin"

    total_bytes = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
    return {
        "ok": True,
        "slug": folder.name,
        "engine": info["engine"],
        "magic": info["magic"],
        "weights_file": w_path.name,
        "weights_bytes": have_size,
        "folder_bytes": total_bytes,
        "folder_gib": round(total_bytes / (1024**3), 3),
        "mtp_status": mtp_status,
    }


def plan_ps4_storage_budget(
    embedded_models: Sequence[str],
    sideloaded_models: Sequence[str] = (),
    *,
    free_gib: float = 150.0,
    thin_shell: bool = False,
    include_stock_dual: bool = True,
    conv_disk_quota_gib: float = 4.0,
    os_reserve_gib: float = 10.0,
) -> dict[str, Any]:
    """Compute exact 2x FTP peak and post-cleanup space for any PS4 HDD budget (default 150 GiB)."""
    def _size_gib(item: str) -> float:
        p = Path(item)
        if p.is_dir():
            return sum(f.stat().st_size for f in p.iterdir() if f.is_file()) / (1024**3)
        if item in CURATED_PS4_PRESETS:
            return CURATED_PS4_PRESETS[item].approx_gib
        return 5.64 if "27b" in item.lower() else (2.50 if "4b" in item.lower() else 4.52)

    if thin_shell:
        base_pkg_gib = 0.65
        embed_gib = 0.0
    else:
        base_pkg_gib = 12.1 if include_stock_dual else 0.65
        embed_gib = sum(_size_gib(m) for m in embedded_models)

    pkg_gib = round(base_pkg_gib + embed_gib, 2)
    ftp_peak_gib = round(pkg_gib * 2.0, 2)
    sideload_gib = round(sum(_size_gib(m) for m in sideloaded_models), 2)
    final_used_gib = round(pkg_gib + sideload_gib + conv_disk_quota_gib, 2)
    peak_with_sideload_gib = round(ftp_peak_gib + sideload_gib + conv_disk_quota_gib, 2)
    remaining_after_cleanup_gib = round(free_gib - final_used_gib, 2)
    fits_with_reserve = (peak_with_sideload_gib + os_reserve_gib) <= free_gib
    extra_9b_capacity = max(0, int((remaining_after_cleanup_gib - os_reserve_gib) // 4.52))

    return {
        "ok": fits_with_reserve,
        "mode": "option_b_thin_shell" if thin_shell else "option_a_multi_model_pkg",
        "free_gib": round(free_gib, 2),
        "pkg_gib": pkg_gib,
        "ftp_install_peak_gib": ftp_peak_gib,
        "sideload_gib": sideload_gib,
        "conv_disk_quota_gib": conv_disk_quota_gib,
        "os_reserve_gib": os_reserve_gib,
        "peak_total_gib": peak_with_sideload_gib,
        "final_used_gib": final_used_gib,
        "remaining_free_gib": remaining_after_cleanup_gib,
        "extra_9b_models_capacity": extra_9b_capacity,
        "warning": "" if fits_with_reserve else (
            f"Peak footprint ({peak_with_sideload_gib} GiB + {os_reserve_gib} GiB OS reserve) exceeds {free_gib} GiB; "
            "switch to --thin-shell or move models to 1x side-load."
        ),
    }


def _parse_ftp_list_size(lines: Sequence[str], target_name: str = "") -> int:
    """Parse 64-bit file size from Unix-style FTP LIST output (GoldHEN SIZE wraps at 32 bits)."""
    for line in lines:
        parts = line.split()
        if target_name and not line.strip().endswith(target_name):
            continue
        if len(parts) >= 5 and parts[4].isdigit():
            return int(parts[4])
    return -1


def upload_model_folder_ftp(
    model_dir: str | Path,
    host: str,
    *,
    port: int = 2121,
    custom_fork: bool = True,
    user: str = "anonymous",
    password: str = "",
    dry_run: bool = True,
    timeout_seconds: float = 600.0,
    builtin_idx: str | Path | None = None,
    ftp_factory: Callable[[], Any] = ftplib.FTP,
) -> dict[str, Any]:
    """Validate and upload a converted PS4 model folder over 1-stream RFC 1918 GoldHEN FTP."""
    ks = check_dual_killswitch()
    if ks:
        return {"ok": False, "error": ks}
    if not is_private_lan_host(host):
        return {"ok": False, "error": f"Blocked non-private LAN host: {host!r}"}

    val = validate_ps4_model_folder(model_dir, builtin_idx=builtin_idx)
    if not val.get("ok"):
        return val

    folder = Path(model_dir).expanduser().resolve()
    slug = folder.name
    remote_root = "/data/garlic_custom/models" if custom_fork else "/data/garlic/models"
    remote_dir = f"{remote_root}/{slug}"
    if any(remote_dir.lower().startswith(bad) for bad in FORBIDDEN_FTP_PREFIXES):
        return {"ok": False, "error": f"Refusing forbidden remote path: {remote_dir}"}

    files = sorted(p for p in folder.iterdir() if p.is_file() and p.name in (
        val["weights_file"], "model.idx", "qwen3.5-9b-mtp.bin", "mtp.idx"
    ))
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "endpoint": f"ftp://{host}:{port}{remote_dir}",
            "files": [{"name": f.name, "bytes": f.stat().st_size} for f in files],
            "validation": val,
        }

    uploaded: list[dict[str, Any]] = []

    def _chunk_guard(_chunk: bytes) -> None:
        hit = check_dual_killswitch()
        if hit:
            raise RuntimeError(hit)

    with ftp_factory() as ftp:
        ftp.connect(host, int(port), timeout=float(timeout_seconds))
        ftp.login(user or "anonymous", password or "")
        if hasattr(ftp, "set_pasv"):
            ftp.set_pasv(True)
        cur = ""
        for part in remote_dir.strip("/").split("/"):
            cur += "/" + part
            try:
                ftp.mkd(cur)
            except ftplib.error_perm:
                pass
        for fpath in files:
            part_remote = f"{remote_dir}/{fpath.name}.part"
            final_remote = f"{remote_dir}/{fpath.name}"
            with fpath.open("rb") as fh:
                ftp.storbinary(f"STOR {part_remote}", fh, blocksize=1024 * 1024, callback=_chunk_guard)
            list_lines: list[str] = []
            ftp.retrlines(f"LIST {part_remote}", list_lines.append)
            remote_sz = _parse_ftp_list_size(list_lines)
            local_sz = fpath.stat().st_size
            if remote_sz != local_sz:
                raise RuntimeError(
                    f"64-bit LIST size mismatch for {fpath.name}: remote={remote_sz}, local={local_sz}"
                )
            try:
                ftp.delete(final_remote)
            except ftplib.error_perm:
                pass
            ftp.rename(part_remote, final_remote)
            uploaded.append({"file": fpath.name, "bytes": local_sz, "remote": final_remote})

    return {
        "ok": True,
        "dry_run": False,
        "endpoint": f"ftp://{host}:{port}{remote_dir}",
        "uploaded": uploaded,
        "validation": val,
    }


def build_lora_merge_snippet(base_model: str, lora_repo: str, out_dir: str | Path) -> str:
    """Return an auditable BF16 PEFT LoRA merge command for Qwen3.5-9B."""
    return (
        "python3 -c \""
        "import torch; from transformers import AutoModelForCausalLM, AutoTokenizer; "
        "from peft import PeftModel; "
        f"base = AutoModelForCausalLM.from_pretrained({base_model!r}, torch_dtype=torch.bfloat16, device_map='cpu'); "
        f"m = PeftModel.from_pretrained(base, {lora_repo!r}).merge_and_unload(); "
        f"m.save_pretrained({str(out_dir)!r}, max_shard_size='4GB'); "
        f"AutoTokenizer.from_pretrained({base_model!r}).save_pretrained({str(out_dir)!r})"
        "\""
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS4 Custom Garlic-LLM Model Auto-Downloader, Converter, Planner & Uploader.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("presets", help="List curated PS4-compatible 9B / 27B / 4B model presets")

    p_dl = sub.add_parser("download-stock-pkg", help="Auto-download official Garlic LLM v1.22 .pkg with SHA-256 verification")
    p_dl.add_argument("--variant", required=True, choices=sorted(STOCK_GARLIC_V1_22_PKGS))
    p_dl.add_argument("--out-dir", default=".")

    p_build = sub.add_parser("build-model", help="Auto-download, merge (if LoRA), convert locally (no Modal), and validate a PS4 model")
    p_build.add_argument("--repo", required=True, help="Path to local garlic-llm-main checkout")
    p_build.add_argument("--model", required=True, help="Preset slug (e.g. qwopus-9b-coder-flash-v2) OR HuggingFace owner/repo")
    p_build.add_argument("--slug", default="", help="Override output folder name under <repo>/models/<slug>")
    p_build.add_argument("--engine", default="", choices=("", "9b", "27b"))
    p_build.add_argument("--base-27b", default="", help="Path/URL to bonsai-2.5-27b-t1.bin for 27B variants")
    p_build.add_argument("--download-first", action="store_true", help="Download full HF shards locally before converting")
    p_build.add_argument("--keep-mix", action="store_true", help="Keep intermediate -mix.bin/.json cache after packing")

    p_val = sub.add_parser("validate", help="Validate a converted PS4 model folder (<10 ms)")
    p_val.add_argument("--dir", required=True)
    p_val.add_argument("--builtin-idx", default="")
    p_val.add_argument("--builtin-mtp-idx", default="")

    p_plan = sub.add_parser("budget", help="Calculate 2x FTP peak and remaining space on PS4 HDD")
    p_plan.add_argument("--free-gib", type=float, default=150.0)
    p_plan.add_argument("--thin-shell", action="store_true")
    p_plan.add_argument("--embed", action="append", default=[])
    p_plan.add_argument("--sideload", action="append", default=[])

    p_up = sub.add_parser("upload", help="Upload a validated model folder over 1-stream GoldHEN FTP")
    p_up.add_argument("--dir", required=True)
    p_up.add_argument("--host", required=True)
    p_up.add_argument("--port", type=int, default=2121)
    p_up.add_argument("--stock-dir", action="store_true", help="Upload to /data/garlic/models instead of /data/garlic_custom/models")
    p_up.add_argument("--execute", action="store_true", help="Perform FTP transfer (default dry-run)")

    args = parser.parse_args(argv)
    if args.cmd == "presets":
        print(json.dumps({k: asdict(v) for k, v in CURATED_PS4_PRESETS.items()}, indent=2))
        return 0
    if args.cmd == "download-stock-pkg":
        res = download_stock_garlic_pkg(args.variant, args.out_dir, log_fn=print)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "build-model":
        res = build_ps4_model_folder(
            args.repo,
            args.model,
            slug=args.slug,
            engine=args.engine,
            base_27b_weights=args.base_27b or None,
            download_hf_first=args.download_first,
            keep_mix_cache=args.keep_mix,
            log_fn=print,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "validate":
        res = validate_ps4_model_folder(
            args.dir,
            builtin_idx=args.builtin_idx or None,
            builtin_mtp_idx=args.builtin_mtp_idx or None,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "budget":
        res = plan_ps4_storage_budget(
            args.embed,
            args.sideload,
            free_gib=args.free_gib,
            thin_shell=args.thin_shell,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "upload":
        res = upload_model_folder_ftp(
            args.dir,
            args.host,
            port=args.port,
            custom_fork=not args.stock_dir,
            dry_run=not args.execute,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
