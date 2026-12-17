#!/usr/bin/env python3
"""PS4 Custom Garlic-LLM Multi-Model Porter, Validator, 150 GiB Planner & 1-Stream FTP Uploader.

Pure Python standard library (with optional subprocess handoffs to `pc/checkpoint.py`,
`pc/convert_9b_q4s.py`, `pc/variant_27b.py`, and `build_chat.py` in `garlic-llm-main`).

Features:
- Curated preset catalog covering Qwen3.5-9B (`PMQ5`), Ternary Bonsai 2.5 27B (`PMT5`),
  and optional Qwen3.5-4B/2B fast triage tiers, plus unlimited custom HuggingFace/local
  LoRAs and checkpoints.
- <10 ms binary pre-flight validator mirroring `chat/models.c` (`PMQ5`/`PMT5`/`PMTP`
  `idx_end()`, `first_difference()` outside 128-byte `IDX_PATH`, `model_name_ok()`,
  and vocabulary token-ID bounds).
- Configurable PS4 HDD budget planner (default 150 GiB free, reserving >= 10 GiB for
  Orbis OS + 8-slot `conv_disk` KV cache) comparing Option A (Multi-Model Embedded `.pkg`,
  2x FTP install peak) vs. Option B (`--thin-shell` ~0.65 GiB + 1x side-loaded models).
- Safe 1-stream RFC 1918 GoldHEN FTP uploader using `.part` -> 64-bit `LIST` size
  verification (GoldHEN `SIZE` truncates at 32 bits / 4 GiB) -> atomic `RENAME`,
  with dual Master Killswitch polling (`MASTER_OFF` + `SUITE_OFF.flag`) per chunk.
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
    "garlic-decomp-lifter-9b": ModelPreset(
        slug="garlic-decomp-lifter-9b",
        engine="9b",
        hf_source="freeqaz/decomp-synth-lifter-v14-evalformat-qwen3.5-9b-lora",
        base_model="Qwen/Qwen3.5-9B",
        is_lora=True,
        approx_gib=4.52,
        has_mtp=True,
        role="decomp",
        notes="Xbox 360 MSVC PowerPC objdiff -> matching C++ multi-turn specialist (merge PEFT LoRA in BF16 first).",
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
    "bonsai-27b-uncensored": ModelPreset(
        slug="bonsai-27b-uncensored",
        engine="27b",
        hf_source="AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF",
        base_model="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        is_lora=False,
        approx_gib=5.64,
        has_mtp=True,
        role="deep_re",
        notes="Exact byte-for-byte PTQ1_0 ternary drop-in; zero false refusals on RE/binary patching.",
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
        notes="Fast triage & log parsing tier (requires optional eboot4.bin build).",
    ),
}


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

    # Check trimmed lm_head token-ID table bounds if present (flags & 4)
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

    # Optional MTP head validation (9B)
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


def _parse_ftp_list_size(lines: Sequence[str]) -> int:
    """Parse 64-bit file size from Unix-style FTP LIST output (GoldHEN SIZE wraps at 32 bits)."""
    for line in lines:
        parts = line.split()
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
        # Ensure remote directory hierarchy exists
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
    """Return a clean, offline-auditable BF16 PEFT LoRA merge command for Qwen3.5-9B."""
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
    parser = argparse.ArgumentParser(description="PS4 Custom Garlic-LLM Model Porter & 150 GiB Planner.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("presets", help="List curated PS4-compatible 9B / 27B / 4B model presets")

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
