"""Built-in PS4 custom `.pkg` staging, binary `PARAM.SFO` encoder, `.gp4` generator,
oracle/fleet contention checker, and mutually-authenticated AEAD + 64-bit GoldHEN FTP `:2121` deliverer.

Pure Python standard library — zero external dependencies.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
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
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.parse
import urllib.request
import xml.sax.saxutils as saxutils

try:
    from . import build_work, lan_auth_transport
except ImportError:  # pragma: no cover - allows drop-in use even without sibling modules
    build_work = None  # type: ignore[assignment]
    lan_auth_transport = None  # type: ignore[assignment]

TITLE_ID_RE = re.compile(r"^[A-Z0-9]{9}$")
HEX32_RE = re.compile(r"^[0-9A-Fa-f]{32}$")
DEFAULT_LLM_PORT = 8080
DEFAULT_HELPER_PORT = 8082
DEFAULT_SECURE_TUNNEL_PORT = 8083
DEFAULT_FTP_PORT = 2121
DEFAULT_FTP_TIMEOUT_SECONDS = 600.0
DEFAULT_FPKG_PASSCODE = "00000000000000000000000000000000"
DEFAULT_BUILDER_TIMEOUT_SECONDS = 600.0
KNOWN_PKG_TOOLS = ("orbis-pub-cmd", "orbis-pub-gen", "OrbisPkgTool", "gengp4")

# Blocks ALL 6 upstream stock Garlic-LLM / GarlicDiffusion IDs + legacy reserved placeholders
RESERVED_CONFLICT_IDS = frozenset({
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

PS4_BUILD_PRESETS: dict[str, dict[str, Any]] = {
    "custom_garlic_llm": {
        "title_id": "GRLCCST01",
        "content_id": "IV0000-GRLCCST01_00-GARLICCUSTOM0001",
        "app_title": "Garlic LLM Custom Multi-Model",
        "data_dir": "/data/garlic_custom",
        "llm_port": 8080,
        "helper_port": 8082,
        "include_helper": True,
        "remote_ftp_path": "/data/pkg/Garlic-LLM-Custom.pkg",
        "note": "Isolated custom Garlic-LLM fork (GRLCCST01) coexisting safely beside stock PSAI* installs.",
    },
    "standalone_helper": {
        "title_id": "GRLCHLP01",
        "content_id": "IV0000-GRLCHLP01_00-GARLICHELPER0001",
        "app_title": "Garlic Queue PS4 Helper",
        "data_dir": "/data/garlic_helper",
        "llm_port": 8080,
        "helper_port": 8082,
        "include_helper": True,
        "remote_ftp_path": "/data/pkg/GRLCHLP01.pkg",
        "note": "Standalone PS4 utility app (Orbis OS runs one foreground app at a time).",
    },
    "standalone_oracle": {
        "title_id": "GRLO00001",
        "content_id": "UP0001-GRLO00001_00-GARLICORACLE0001",
        "app_title": "Garlic PS4 Jaguar Oracle",
        "data_dir": "/data/garlic_oracle",
        "llm_port": 8080,
        "helper_port": 8082,
        "include_helper": True,
        "remote_ftp_path": "/data/pkg/GRLO00001.pkg",
        "note": "Standalone AMD Jaguar x86-64 oracle on :8082 (closes :8080 LLM while foregrounded).",
    },
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _killswitch_engaged(extra_roots: Sequence[Path | str] = ()) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = [Path(r) for r in extra_roots if r]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def is_private_or_loopback_host(host: str) -> bool:
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(addr.is_private or addr.is_loopback)


@dataclass(frozen=True)
class PkgStagePlan:
    title_id: str
    app_title: str
    stage_dir: str
    sce_sys_dir: str
    gp4_path: str
    out_pkg_path: str
    llm_port: int
    helper_port: int | None
    include_helper: bool
    filesystem_hint: str
    warnings: tuple[str, ...]
    builder_command: list[str] | None


def validate_title_id(title_id: str, *, blocked_ids: Sequence[str] = (), blocked_title_ids: Sequence[str] = ()) -> str:
    norm = (title_id or "").strip().upper()
    if not TITLE_ID_RE.fullmatch(norm):
        raise ValueError(
            f"Invalid PS4 Title ID {title_id!r}; expected 9 uppercase letters/digits (e.g. GRLCCST01 or GRLCHLP01)."
        )
    blocked = (
        set(RESERVED_CONFLICT_IDS)
        | {(item or "").strip().upper() for item in blocked_ids if (item or "").strip()}
        | {(item or "").strip().upper() for item in blocked_title_ids if (item or "").strip()}
    )
    if norm in blocked:
        raise ValueError(
            f"Title ID {norm!r} conflicts with a reserved/existing Garlic LLM Title ID; "
            "pick a distinct ID (such as GRLCCST01 or GRLCHLP01) so existing installs are not overwritten."
        )
    return norm


def normalize_passcode(passcode: str) -> str:
    cleaned = (passcode or "").strip()
    if not cleaned:
        return DEFAULT_FPKG_PASSCODE
    if not HEX32_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid fake-PKG passcode {passcode!r}; expected 32 hexadecimal characters (0-9, A-F)."
        )
    return cleaned.upper()


def _validate_port(port: int, label: str) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
        raise ValueError(f"{label} must be an integer between 1024 and 65535; got {port!r}.")
    return port


def make_content_id(title_id: str, label: str = "GARLICCUSTOM0001") -> str:
    tid = validate_title_id(title_id)
    clean_lbl = re.sub(r"[^A-Z0-9]", "", (label or "GARLICCUSTOM0001").upper())[:16].ljust(16, "0")
    return f"IV0000-{tid}_00-{clean_lbl}"


def build_binary_param_sfo(
    title_id: str,
    app_title: str,
    *,
    content_id: str = "",
    app_ver: str = "01.00",
    version: str = "01.00",
    category: str = "gd",
    system_ver: int = 0x05050000,
    attribute: int = 0,
    app_type: int = 0,
) -> bytes:
    tid = validate_title_id(title_id)
    title_clean = " ".join(str(app_title or "Garlic Queue PS4 App").split())[:127] or "Garlic Queue PS4 App"
    cid = content_id.strip().upper() if content_id else make_content_id(tid)
    if len(cid) != 36:
        cid = make_content_id(tid)

    raw_entries: list[tuple[str, int, Any, int]] = [
        ("APP_TYPE", 0x0404, int(app_type), 4),
        ("APP_VER", 0x0204, str(app_ver)[:7], 8),
        ("ATTRIBUTE", 0x0404, int(attribute), 4),
        ("CATEGORY", 0x0204, str(category)[:3], 4),
        ("CONTENT_ID", 0x0204, cid, 48),
        ("FORMAT", 0x0204, "obs", 4),
        ("SYSTEM_VER", 0x0404, int(system_ver), 4),
        ("TITLE", 0x0204, title_clean, 128),
        ("TITLE_ID", 0x0204, tid, 12),
        ("VERSION", 0x0204, str(version)[:7], 8),
    ]
    raw_entries.sort(key=lambda item: item[0])

    key_table = bytearray()
    data_table = bytearray()
    index_entries: list[tuple[int, int, int, int, int]] = []

    for key, fmt, val, max_len in raw_entries:
        key_offset = len(key_table)
        key_table.extend(key.encode("ascii") + b"\x00")
        data_offset = len(data_table)

        if fmt == 0x0404:
            encoded = struct.pack("<I", int(val) & 0xFFFFFFFF)
            data_len = 4
            alloc_len = 4
            data_table.extend(encoded)
        else:
            raw_bytes = str(val).encode("utf-8")[: max(1, max_len - 1)] + b"\x00"
            data_len = len(raw_bytes)
            alloc_len = max(max_len, (data_len + 3) & ~3)
            data_table.extend(raw_bytes + b"\x00" * (alloc_len - data_len))

        index_entries.append((key_offset, fmt, data_len, alloc_len, data_offset))

    while len(key_table) % 4 != 0:
        key_table.append(0)

    header_size = 20
    index_size = 16 * len(index_entries)
    key_table_offset = header_size + index_size
    data_table_offset = key_table_offset + len(key_table)

    out = bytearray()
    out.extend(struct.pack("<4sIIII", b"\x00PSF", 0x00000101, key_table_offset, data_table_offset, len(index_entries)))
    for key_off, fmt, dlen, mlen, doff in index_entries:
        out.extend(struct.pack("<HHIII", key_off, fmt, dlen, mlen, doff))
    out.extend(key_table)
    out.extend(data_table)
    return bytes(out)


def parse_binary_param_sfo(data: bytes) -> dict[str, Any]:
    if len(data) < 20 or data[:4] != b"\x00PSF":
        raise ValueError("Not a binary \\x00PSF PARAM.SFO file.")
    _, ver, key_off, data_off, count = struct.unpack_from("<4sIIII", data, 0)
    if count > 256 or key_off < 20 or data_off < key_off or data_off > len(data):
        raise ValueError("Corrupt PARAM.SFO header offsets or entry count.")
    fields: dict[str, Any] = {}
    for i in range(count):
        base = 20 + i * 16
        if base + 16 > key_off:
            raise ValueError("Truncated PARAM.SFO index table.")
        k_rel, fmt, d_len, d_max, d_rel = struct.unpack_from("<HHIII", data, base)
        k_start = key_off + k_rel
        k_end = data.find(b"\x00", k_start, data_off)
        if k_end == -1:
            raise ValueError("Unterminated key in PARAM.SFO.")
        key = data[k_start:k_end].decode("ascii", errors="replace")
        v_start = data_off + d_rel
        v_end = v_start + d_len
        if v_end > len(data) or d_len > d_max:
            raise ValueError(f"Out-of-bounds value for PARAM.SFO key {key!r}.")
        if fmt == 0x0404 and d_len == 4:
            fields[key] = struct.unpack_from("<I", data, v_start)[0]
        else:
            fields[key] = data[v_start:v_end].rstrip(b"\x00").decode("utf-8", errors="replace")
    return {"magic": "PSF", "version_hex": f"0x{ver:08X}", "count": count, "fields": fields}


def probe_pkg_builder_tools(which_fn: Any = shutil.which) -> dict[str, str | None]:
    return {name: which_fn(name) for name in KNOWN_PKG_TOOLS}


def build_builder_command(
    builder_bin: str | Path,
    gp4_path: Path | str,
    stage_dir: Path | str,
    out_pkg_path: Path | str,
) -> list[str]:
    bin_str = str(builder_bin)
    gp4_str = str(Path(gp4_path))
    stage_str = str(Path(stage_dir))
    out_path = Path(out_pkg_path)
    out_dir_str = str(out_path.parent if out_path.suffix.lower() == ".pkg" else out_path)

    if "orbispkgtool" in Path(bin_str).name.lower():
        pkg_target = str(out_path if out_path.suffix.lower() == ".pkg" else (out_path / f"{Path(stage_str).name}.pkg"))
        return [bin_str, "build", gp4_str, stage_str, "--out", pkg_target, "--validate"]
    return [bin_str, "create-fpkg", gp4_str, out_dir_str]


def generate_gp4_xml(
    stage_dir: Path | str,
    *,
    title_id: str,
    passcode: str = DEFAULT_FPKG_PASSCODE,
    require_param_sfo: bool = False,
    content_id: str = "",
) -> str:
    root = Path(stage_dir)
    tid = validate_title_id(title_id)
    norm_pass = normalize_passcode(passcode)
    cid = content_id.strip().upper() if content_id else make_content_id(tid)

    sfo_path = root / "sce_sys" / "param.sfo"
    if require_param_sfo and (sfo_path.is_symlink() or not sfo_path.is_file()):
        raise FileNotFoundError(f"Missing required sce_sys/param.sfo inside staging folder: {root}")

    files: list[str] = []
    for item in sorted(root.rglob("*")):
        if item.is_symlink():
            continue
        if item.is_file() and item.name != "pkg_manifest.json" and item.suffix.lower() not in (".gp4", ".gpkg"):
            rel = item.relative_to(root).as_posix()
            qrel = saxutils.quoteattr(rel)
            files.append(f"    <file orig_path={qrel} targ_path={qrel}/>")

    lines = [
        '<?xml version="1.0" encoding="utf-8" standalone="yes"?>',
        "<psproject>",
        '  <volume type="pkg_ps4_app">',
        f"    <passcode>{norm_pass}</passcode>",
        f"    <title_id>{saxutils.escape(tid)}</title_id>",
        f"    <content_id>{saxutils.escape(cid)}</content_id>",
        "  </volume>",
        "  <files>",
        *files,
        "  </files>",
        "</psproject>",
        "",
    ]
    return "\n".join(lines)


def _safe_stage_child_path(stage_dir: Path, filename: str) -> Path:
    raw_name = Path(filename or "").name
    if not raw_name or raw_name in (".", "..") or raw_name != (filename or "").strip():
        raise ValueError(f"Unsafe staged filename {filename!r}; expected a plain file name.")
    dest = (stage_dir / raw_name).resolve()
    root_resolved = stage_dir.resolve()
    if dest.parent != root_resolved or dest == root_resolved:
        raise ValueError(f"Refusing path outside staging folder: {filename!r}")
    if dest.exists() and dest.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink in staging folder: {dest}")
    return dest


def _safe_resolve_user_file(raw_path: Path | str, label: str) -> Path:
    p = Path(raw_path).expanduser()
    if p.is_symlink():
        raise ValueError(f"Refusing symlink for {label}: {p}")
    resolved = p.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"{label} not found: {resolved}")
    return resolved


def _validate_target_paths(stage_dir: Path, sce_sys_dir: Path, out_pkg_path: Path) -> None:
    for p in (stage_dir.parent, stage_dir, sce_sys_dir, out_pkg_path.parent):
        if p.exists() and not p.is_dir():
            raise NotADirectoryError(f"Expected directory path but found a file: {p}")
    if out_pkg_path.exists() and out_pkg_path.is_dir():
        raise IsADirectoryError(f"Expected .pkg file path but found a directory: {out_pkg_path}")


def find_compiled_pkg(
    *,
    explicit_pkg: Path | str | None = None,
    search_dirs: Sequence[Path | str] = (),
    verify_cnt_magic: bool = True,
) -> Path | None:
    """Locate the newest valid compiled PS4 `.pkg` file (verifying `\x7fCNT` magic when requested)."""
    candidates: list[Path] = []
    if explicit_pkg:
        p = Path(explicit_pkg).expanduser()
        if p.is_file() and not p.is_symlink():
            candidates.append(p.resolve())
    for raw_dir in search_dirs:
        if not raw_dir:
            continue
        d = Path(raw_dir).expanduser()
        if not d.is_dir():
            continue
        found = [item for item in d.glob("*.pkg") if item.is_file() and not item.is_symlink()]
        found.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        candidates.extend(p.resolve() for p in found)

    seen: set[Path] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        try:
            if cand.stat().st_size <= 0:
                continue
            if verify_cnt_magic:
                with cand.open("rb") as fh:
                    if not fh.read(4).startswith(b"\x7fCNT"):
                        continue
            return cand
        except OSError:
            continue
    return None


def _probe_json_lan(url: str, *, timeout: float = 2.0, opener: Callable[..., Any] | None = None) -> dict[str, Any]:
    raw = (url or "").strip()
    parsed = urllib.parse.urlsplit(raw if "://" in raw else f"http://{raw}")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"ok": False, "status": "Not assessed", "reason": f"invalid_url:{url!r}"}
    if not is_private_or_loopback_host(parsed.hostname):
        return {"ok": False, "status": "Not assessed", "reason": f"blocked_non_lan_host:{parsed.hostname}"}
    req = urllib.request.Request(parsed.geturl(), headers={"Accept": "application/json"}, method="GET")
    fn = opener or _LAN_OPENER.open
    try:
        with fn(req, timeout=float(timeout)) as resp:
            data = json.loads(resp.read(32768).decode("utf-8", errors="replace"))
            return {"ok": True, "status": "online", "data": data if isinstance(data, dict) else {}}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "status": "Not assessed", "reason": f"unreachable:{type(exc).__name__}"}


def assess_ps4_and_network_oracles(
    *,
    ps4_host: str = "",
    llm_port: int = DEFAULT_LLM_PORT,
    helper_port: int = DEFAULT_HELPER_PORT,
    network_oracles: Mapping[str, str] | None = None,
    timeout_seconds: float = 1.5,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        return {
            "ok": False,
            "killswitch_engaged": True,
            "safe_to_upload_or_install": False,
            "reason": ks,
            "ps4": {},
            "network_oracles": {},
            "warnings": [ks],
        }

    warnings: list[str] = []
    ps4_info: dict[str, Any] = {
        "host": ps4_host.strip(),
        "llm_status": "Not assessed",
        "llm_busy": False,
        "llm_waiting": 0,
        "custom_fork_detected": False,
        "memory": None,
        "helper_8082_status": "Not assessed",
        "safe_for_ftp_deploy": True,
    }

    host_clean = (ps4_host or "").strip()
    if host_clean:
        if not is_private_or_loopback_host(host_clean):
            warnings.append(f"Blocked non-LAN PS4 host {host_clean!r}; only RFC 1918 private LAN or loopback allowed.")
            ps4_info["safe_for_ftp_deploy"] = False
        else:
            llm_probe = _probe_json_lan(f"http://{host_clean}:{int(llm_port)}/health", timeout=timeout_seconds, opener=opener)
            if llm_probe["ok"]:
                d = llm_probe["data"]
                busy = bool(d.get("busy", False))
                waiting = max(0, int(d.get("waiting", 0) or 0))
                ps4_info["llm_status"] = "busy" if (busy or waiting > 0) else "online"
                ps4_info["llm_busy"] = busy
                ps4_info["llm_waiting"] = waiting
                if busy or waiting > 0:
                    ps4_info["safe_for_ftp_deploy"] = False
                    warnings.append(
                        f"PS4 Garlic-LLM on :{llm_port} is actively busy/queued (waiting={waiting}); "
                        "wait for idle before upload or :8082 checks (helper yields 'Not assessed')."
                    )
                mem_probe = _probe_json_lan(
                    f"http://{host_clean}:{int(llm_port)}/garlic/memory", timeout=timeout_seconds, opener=opener
                )
                if mem_probe["ok"]:
                    ps4_info["custom_fork_detected"] = True
                    ps4_info["memory"] = mem_probe["data"]
            else:
                ps4_info["llm_status"] = "Not assessed"

            hlp_probe = _probe_json_lan(
                f"http://{host_clean}:{int(helper_port)}/health", timeout=timeout_seconds, opener=opener
            )
            if hlp_probe["ok"]:
                ps4_info["helper_8082_status"] = "Not assessed" if ps4_info["llm_busy"] else "online"
            else:
                ps4_info["helper_8082_status"] = "Not assessed"

    net_report: dict[str, Any] = {}
    for name, raw_url in sorted((network_oracles or {}).items()):
        key = name.strip().lower()
        if not raw_url:
            net_report[key] = {"status": "Not assessed", "reason": "unconfigured"}
            continue
        base = raw_url.strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            base = f"http://{base}"
        probe_path = "/health" if key in ("pc", "pc_x86", "ps4", "ps4_helper") else "/api/status"
        res = _probe_json_lan(base + probe_path, timeout=timeout_seconds, opener=opener)
        if res["ok"]:
            net_report[key] = {"status": "online", "url": base, "arch_isolated": True}
        else:
            net_report[key] = {
                "status": "Not assessed",
                "url": base,
                "reason": res.get("reason", "unreachable"),
                "arch_isolated": True,
            }

    warnings.append(
        "Silicon isolation active: PS4 (x86_64) never substitutes for --on x360 (32-bit PPC CR0/carry/VMX128), "
        "--on ps3 (64-bit Cell PPU/SPU), or ps2 (MIPS R5900)."
    )
    safe_flag = bool(ps4_info["safe_for_ftp_deploy"])
    return {
        "ok": True,
        "killswitch_engaged": False,
        "safe_to_upload_or_install": safe_flag,
        "ps4": ps4_info,
        "network_oracles": net_report,
        "warnings": warnings,
    }


def validate_ftp_remote_path(remote_path: str) -> str:
    rp = (remote_path or "").strip().replace("\\", "/")
    if not rp or not rp.startswith("/") or ".." in rp.split("/"):
        raise ValueError(f"Unsafe or non-absolute remote FTP path: {remote_path!r}")
    low = rp.lower()
    for bad in FORBIDDEN_FTP_PREFIXES:
        if low.startswith(bad):
            raise ValueError(f"Refusing forbidden console system/flash path: {rp!r}")
    if not low.startswith("/data/"):
        raise ValueError(f"PS4 GoldHEN FTP uploads must target /data/... (e.g. /data/pkg/app.pkg); got {rp!r}")
    return rp


def _ensure_ftp_parent_dirs(ftp: Any, remote_file_path: str) -> None:
    """Create parent directories under /data/ (such as /data/pkg) if missing on the PS4."""
    if not hasattr(ftp, "mkd"):
        return
    parent = remote_file_path.rsplit("/", 1)[0]
    parts = [p for p in parent.split("/") if p]
    cur = ""
    for part in parts:
        cur += f"/{part}"
        if cur == "/data":
            continue
        try:
            ftp.mkd(cur)
        except ftplib.all_errors:
            pass


def _parse_ftp_list_size(lines: Sequence[str], target_name: str) -> int | None:
    """Extract 64-bit file size from Unix-style FTP LIST lines (GoldHEN SIZE wraps at 4 GiB)."""
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 8)
        if len(parts) >= 9 and parts[8] == target_name:
            try:
                return int(parts[4])
            except ValueError:
                continue
        if len(parts) >= 5 and stripped.endswith(" " + target_name):
            for tok in parts[3:6]:
                if tok.isdigit():
                    return int(tok)
    return None


def _verify_remote_ftp_size(ftp: Any, remote_path: str, expected_bytes: int) -> tuple[int | None, str]:
    """Verify uploaded byte count using 64-bit LIST first (handles >4 GiB GoldHEN PKGs), then SIZE."""
    parent, name = remote_path.rsplit("/", 1)
    list_lines: list[str] = []
    if hasattr(ftp, "retrlines"):
        try:
            ftp.retrlines(f"LIST {parent or '/'}", list_lines.append)
            listed = _parse_ftp_list_size(list_lines, name)
            if listed is not None:
                return listed, "LIST_64BIT"
        except ftplib.all_errors:
            pass

    if hasattr(ftp, "size"):
        try:
            sz = ftp.size(remote_path)
            if isinstance(sz, int):
                # GoldHEN FTP SIZE truncates >= 4 GiB modulo 2^32 on several builds.
                if expected_bytes >= (1 << 32) and sz == (expected_bytes & 0xFFFFFFFF):
                    return expected_bytes, "SIZE_32BIT_WRAP_MATCH"
                return sz, "SIZE"
        except ftplib.all_errors:
            pass
    return None, "UNVERIFIED"


def _require_lan_auth() -> Any:
    if lan_auth_transport is None:
        raise RuntimeError("lan_auth_transport module is not available in this installation.")
    return lan_auth_transport


def seal_pkg_for_safe_storage_or_transfer(
    local_pkg: Path | str,
    *,
    out_gpkg: Path | str | None = None,
    explicit_key: str | bytes | None = None,
    title_id: str = "",
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    lat = _require_lan_auth()
    pkg_path = _safe_resolve_user_file(local_pkg, "local_pkg")
    secret = lat.resolve_app_secret(explicit_key)
    dst = Path(out_gpkg).expanduser().resolve() if out_gpkg else pkg_path.with_suffix(".gpkg")
    res = lat.seal_pkg_bundle(
        pkg_path,
        dst,
        secret=secret,
        metadata={"title_id": title_id, "key_id": lat.key_fingerprint(secret)},
    )
    res["key_id"] = lat.key_fingerprint(secret)
    res["transport_security"] = "GLKPKG01_AEAD_BLAKE2B_HMAC_SHA256"
    return res


def unseal_pkg_from_bundle(
    local_gpkg: Path | str,
    *,
    out_pkg: Path | str | None = None,
    explicit_key: str | bytes | None = None,
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    lat = _require_lan_auth()
    gpkg_path = _safe_resolve_user_file(local_gpkg, "local_gpkg")
    secret = lat.resolve_app_secret(explicit_key)
    dst = Path(out_pkg).expanduser().resolve() if out_pkg else gpkg_path.with_suffix(".pkg")
    return lat.unseal_pkg_bundle(gpkg_path, dst, secret=secret)


def deliver_pkg_authenticated_lan(
    local_pkg: Path | str,
    host: str,
    *,
    port: int = DEFAULT_SECURE_TUNNEL_PORT,
    remote_filename: str = "",
    explicit_key: str | bytes | None = None,
    dry_run: bool = True,
    verify_cnt_magic: bool = True,
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    lat = _require_lan_auth()
    if not is_private_or_loopback_host(host):
        raise ValueError(f"Blocked non-private LAN host {host!r}; only RFC 1918 LAN or loopback allowed.")
    p_port = _validate_port(int(port), "secure_port")
    if hasattr(lat, "assert_glk1_port_safe"):
        lat.assert_glk1_port_safe(p_port)
    pkg_path = _safe_resolve_user_file(local_pkg, "local_pkg")
    if pkg_path.suffix.lower() != ".pkg":
        raise ValueError(f"Expected a .pkg file; got {pkg_path.name!r}")
    size_bytes = pkg_path.stat().st_size
    if size_bytes <= 0:
        raise ValueError(f"Refusing to upload empty .pkg file: {pkg_path}")
    with pkg_path.open("rb") as fh:
        head = fh.read(16)
    if verify_cnt_magic and not head.startswith(b"\x7fCNT"):
        raise ValueError(f"{pkg_path.name} does not start with PS4 \\x7fCNT magic (got {head[:4].hex()}).")

    secret = lat.resolve_app_secret(explicit_key)
    kid = lat.key_fingerprint(secret)
    target_name = Path(remote_filename or pkg_path.name).name

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "transport": "GLK1_MUTUAL_AUTH_AEAD",
            "key_id": kid,
            "endpoint": f"glk1://{host}:{p_port}/{target_name}",
            "size_bytes": size_bytes,
        }

    cli = lat.AuthenticatedLanClient(host=host, port=p_port, secret=secret, timeout=timeout_seconds)
    up = cli.upload_pkg_encrypted(pkg_path, remote_filename=target_name)
    return {
        "ok": bool(up.get("ok")),
        "dry_run": False,
        "transport": "GLK1_MUTUAL_AUTH_AEAD",
        "key_id": kid,
        "endpoint": f"glk1://{host}:{p_port}/{target_name}",
        "size_bytes": up.get("bytes", size_bytes),
        "sha256": up.get("sha256", ""),
        "saved": up.get("saved", ""),
    }


def deliver_pkg_via_ftp(
    local_pkg: Path | str,
    host: str,
    *,
    port: int = DEFAULT_FTP_PORT,
    remote_path: str = "",
    user: str = "anonymous",
    password: str = "",
    dry_run: bool = True,
    verify_cnt_magic: bool = True,
    timeout_seconds: float = DEFAULT_FTP_TIMEOUT_SECONDS,
    use_atomic_part: bool = True,
    compute_sha256: bool = True,
    progress_cb: Callable[[int, int], None] | None = None,
    ftp_factory: Callable[[], Any] | None = None,
    ftp_cls: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    if not is_private_or_loopback_host(host):
        raise ValueError(f"Blocked non-private LAN FTP host {host!r}; only RFC 1918 LAN or loopback allowed.")
    p_port = _validate_port(int(port), "ftp_port")
    pkg_path = _safe_resolve_user_file(local_pkg, "local_pkg")
    if pkg_path.suffix.lower() != ".pkg":
        raise ValueError(f"Expected a .pkg file for PS4 FTP delivery; got {pkg_path.name!r}")
    size_bytes = pkg_path.stat().st_size
    if size_bytes <= 0:
        raise ValueError(f"Refusing to upload empty .pkg file: {pkg_path}")

    with pkg_path.open("rb") as fh:
        head = fh.read(16)
    if verify_cnt_magic and not head.startswith(b"\x7fCNT"):
        raise ValueError(f"{pkg_path.name} does not start with PS4 \\x7fCNT magic (got {head[:4].hex()}).")

    sha256_hex = ""
    if compute_sha256:
        h = hashlib.sha256()
        with pkg_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        sha256_hex = h.hexdigest()

    target_remote = validate_ftp_remote_path(remote_path or f"/data/pkg/{pkg_path.name}")
    hdd_needed_gb = round((size_bytes * 2) / (1024**3), 2)
    security_notice = (
        "GoldHEN FTP (:2121) speaks unencrypted TCP on your local LAN: keep transfers strictly on your private "
        "LAN, delete /data/pkg/*.pkg after install, or use GLK1 Mutual-Auth AEAD (`deliver_pkg_authenticated_lan`) "
        "for PC-to-PC staging hops."
    )
    post_steps = (
        f"1. On PS4 (GoldHEN active), ensure at least ~{max(0.1, hdd_needed_gb):.2f} GB free on internal HDD (2x PKG size).",
        f"2. Open Settings -> GoldHEN -> Package Installer (Package Source: HDD / All) and install {Path(target_remote).name}.",
        f"3. After install finishes, delete {target_remote} immediately to reclaim space & leave zero staging artifacts.",
    )

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "target": f"ftp://{host}:{p_port}{target_remote}",
            "endpoint": f"ftp://{host}:{p_port}{target_remote}",
            "size_bytes": size_bytes,
            "sha256": sha256_hex,
            "max_streams": 1,
            "security_notice": security_notice,
            "post_install_steps": list(post_steps),
        }

    factory = ftp_factory or ftp_cls or ftplib.FTP
    size_check_method = "UNVERIFIED"
    with factory() as ftp:
        ftp.connect(host, p_port, timeout=float(timeout_seconds))
        ftp.login(user or "anonymous", password or "")
        if hasattr(ftp, "set_pasv"):
            ftp.set_pasv(True)
        _ensure_ftp_parent_dirs(ftp, target_remote)

        can_rename = bool(use_atomic_part and hasattr(ftp, "rename"))
        upload_remote = f"{target_remote}.part" if can_rename else target_remote
        sent_bytes = 0
        next_ks_check = 4 * 1024 * 1024

        def _on_chunk(chunk: bytes) -> None:
            nonlocal sent_bytes, next_ks_check
            sent_bytes += len(chunk)
            if sent_bytes >= next_ks_check:
                next_ks_check = sent_bytes + (4 * 1024 * 1024)
                ks_now = _killswitch_engaged()
                if ks_now:
                    raise RuntimeError(ks_now)
            if progress_cb is not None:
                progress_cb(sent_bytes, size_bytes)

        with pkg_path.open("rb") as fh:
            try:
                ftp.storbinary(f"STOR {upload_remote}", fh, blocksize=65536, callback=_on_chunk)
            except TypeError:
                # Compatibility with minimal mock FTP implementations that omit callback=
                fh.seek(0)
                ftp.storbinary(f"STOR {upload_remote}", fh, blocksize=65536)

        remote_sz, size_check_method = _verify_remote_ftp_size(ftp, upload_remote, size_bytes)
        if remote_sz is not None and remote_sz != size_bytes:
            if can_rename and hasattr(ftp, "delete"):
                try:
                    ftp.delete(upload_remote)
                except ftplib.all_errors:
                    pass
            raise RuntimeError(
                f"FTP upload size mismatch for {upload_remote} ({size_check_method}): "
                f"local={size_bytes} bytes, remote={remote_sz} bytes."
            )

        if can_rename:
            if hasattr(ftp, "delete"):
                try:
                    ftp.delete(target_remote)
                except ftplib.all_errors:
                    pass
            ftp.rename(upload_remote, target_remote)

    return {
        "ok": True,
        "dry_run": False,
        "target": f"ftp://{host}:{p_port}{target_remote}",
        "endpoint": f"ftp://{host}:{p_port}{target_remote}",
        "uploaded": f"ftp://{host}:{p_port}{target_remote}",
        "size_bytes": size_bytes,
        "size_verification": size_check_method,
        "sha256": sha256_hex,
        "max_streams": 1,
        "security_notice": security_notice,
        "post_install_steps": list(post_steps),
    }


def sync_oracles_manifest_via_ftp(
    host: str,
    oracles: Mapping[str, str],
    *,
    port: int = DEFAULT_FTP_PORT,
    remote_path: str = "/data/garlic_custom/oracles.json",
    user: str = "anonymous",
    password: str = "",
    dry_run: bool = False,
    timeout_seconds: float = 15.0,
    ftp_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Push suite-configured oracle URLs to PS4 /data/garlic_custom/oracles.json over GoldHEN FTP."""
    import io

    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    if not is_private_or_loopback_host(host):
        raise ValueError(f"Blocked non-private LAN FTP host {host!r}; only RFC 1918 LAN or loopback allowed.")
    p_port = _validate_port(int(port), "ftp_port")
    target_remote = validate_ftp_remote_path(remote_path or "/data/garlic_custom/oracles.json")
    clean_oracles = {str(k).strip().lower(): str(v).strip() for k, v in (oracles or {}).items() if str(v).strip()}
    targets: list[dict[str, Any]] = []
    for kind, raw_url in sorted(clean_oracles.items()):
        url = raw_url if "://" in raw_url else f"http://{raw_url}"
        parsed = urllib.parse.urlparse(url)
        h = (parsed.hostname or "").strip()
        p = int(parsed.port or (443 if parsed.scheme == "https" else 8080))
        if h and is_private_or_loopback_host(h):
            targets.append({"name": kind, "kind": kind, "host": h, "port": p})
    payload = json.dumps(
        {
            "custom_app_dir": "/data/garlic_custom",
            "keys_host_only": True,
            "oracles": clean_oracles,
            "targets": targets,
        },
        indent=2,
        sort_keys=True,
    ).encode("utf-8")
    bridge_remote = "/data/garlic_custom/oracle_bridge.json"
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "target": f"ftp://{host}:{p_port}{target_remote}",
            "bytes": len(payload),
            "oracles": clean_oracles,
            "targets": targets,
        }
    factory = ftp_factory or ftplib.FTP
    with factory() as ftp:
        ftp.connect(host, p_port, timeout=float(timeout_seconds))
        ftp.login(user or "anonymous", password or "")
        if hasattr(ftp, "set_pasv"):
            ftp.set_pasv(True)
        _ensure_ftp_parent_dirs(ftp, target_remote)
        ftp.storbinary(f"STOR {target_remote}", io.BytesIO(payload), blocksize=16384)
        if target_remote == "/data/garlic_custom/oracles.json":
            ftp.storbinary(f"STOR {bridge_remote}", io.BytesIO(payload), blocksize=16384)
    return {
        "ok": True,
        "dry_run": False,
        "target": f"ftp://{host}:{p_port}{target_remote}",
        "bytes": len(payload),
        "oracles": clean_oracles,
        "targets": targets,
    }


def cleanup_remote_pkg_via_ftp(
    host: str,
    remote_path: str,
    *,
    port: int = DEFAULT_FTP_PORT,
    user: str = "anonymous",
    password: str = "",
    timeout_seconds: float = 15.0,
    ftp_factory: Callable[[], Any] = ftplib.FTP,
) -> dict[str, Any]:
    ks = _killswitch_engaged()
    if ks:
        raise RuntimeError(ks)
    if not is_private_or_loopback_host(host):
        raise ValueError(f"Blocked non-private LAN FTP host {host!r}.")
    target_remote = validate_ftp_remote_path(remote_path)
    if not target_remote.lower().endswith(".pkg"):
        raise ValueError("cleanup_remote_pkg_via_ftp only deletes .pkg files under /data/.")
    with ftp_factory() as ftp:
        ftp.connect(host, int(port), timeout=float(timeout_seconds))
        ftp.login(user or "anonymous", password or "")
        ftp.delete(target_remote)
    return {"ok": True, "deleted": f"ftp://{host}:{int(port)}{target_remote}"}


def build_pkg_stage_plan(
    stage_root: Path | str,
    *,
    title_id: str = "GRLCHLP01",
    app_title: str = "Garlic Queue PS4 Helper",
    llm_port: int = DEFAULT_LLM_PORT,
    helper_port: int | None = DEFAULT_HELPER_PORT,
    include_helper: bool = True,
    blocked_ids: Sequence[str] = (),
    builder_bin: str | None = None,
    out_dir: Path | str | None = None,
) -> PkgStagePlan:
    tid = validate_title_id(title_id, blocked_ids=blocked_ids)
    clean_title = " ".join(str(app_title or "Garlic Queue PS4 Helper").split())[:64] or "Garlic Queue PS4 Helper"
    lport = _validate_port(llm_port, "llm_port")
    hport = _validate_port(helper_port, "helper_port") if (include_helper and helper_port is not None) else None

    if include_helper and hport is not None and hport == lport:
        raise ValueError(f"helper_port ({hport}) must differ from llm_port ({lport}) to avoid port collision.")

    root_path = Path(stage_root).expanduser().resolve()
    stage_dir = root_path / f"ps4_pkg_{tid.lower()}"
    sce_sys_dir = stage_dir / "sce_sys"
    gp4_path = stage_dir / f"{tid.lower()}.gp4"
    target_out_dir = Path(out_dir).expanduser().resolve() if out_dir else (root_path / "pkg_out")
    out_pkg_path = target_out_dir / f"{tid}.pkg"

    warnings: list[str] = [
        "PS4 runs a single foreground app slot at a time and shares console memory; keep any helper lightweight "
        "and treat a separate helper .pkg as a standalone utility app rather than a background service behind active LLM inference.",
        "PS4 x86-64 packages do not replace Xbox 360 (--on x360) 32-bit PPC CR0/carry or PS3 64-bit PPU / Cell SPU checks.",
        "PS4 FW 9.00-14.02 (including 12.00 Vue-After-Free): keep Sony updates blocked (DNS 62.210.38.117) and never update past 14.02.",
    ]

    cmd = build_builder_command(builder_bin, gp4_path, stage_dir, out_pkg_path) if builder_bin else None

    return PkgStagePlan(
        title_id=tid,
        app_title=clean_title,
        stage_dir=str(stage_dir),
        sce_sys_dir=str(sce_sys_dir),
        gp4_path=str(gp4_path),
        out_pkg_path=str(out_pkg_path),
        llm_port=lport,
        helper_port=hport,
        include_helper=bool(include_helper),
        filesystem_hint="Use 1-stream GoldHEN FTP (:2121 /data/pkg/) or exFAT USB (>4 GB) directly to PS4; reserve GLK1 (:8083) for PC-to-PC relays.",
        warnings=tuple(warnings),
        builder_command=cmd,
    )


def stage_custom_pkg(
    stage_root: Path | str,
    *,
    title_id: str = "GRLCHLP01",
    app_title: str = "Garlic Queue PS4 Helper",
    llm_port: int = DEFAULT_LLM_PORT,
    helper_port: int | None = DEFAULT_HELPER_PORT,
    include_helper: bool = True,
    blocked_title_ids: Sequence[str] = (),
    extra_files: Sequence[Path | str] = (),
    run_builder: bool = False,
    builder_bin: str | None = None,
    out_dir: Path | str | None = None,
    passcode: str = DEFAULT_FPKG_PASSCODE,
    require_binary_sfo: bool = False,
    generate_binary_sfo: bool | None = None,
    verify_output_pkg: bool = True,
    builder_timeout_seconds: float | None = DEFAULT_BUILDER_TIMEOUT_SECONDS,
    work_dir: Path | str | None = None,
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    ks = _killswitch_engaged((stage_root,))
    if ks:
        raise RuntimeError(ks)
    if builder_timeout_seconds is not None and float(builder_timeout_seconds) <= 0:
        raise ValueError("builder_timeout_seconds must be positive when provided.")

    norm_pass = normalize_passcode(passcode)

    resolved_builder_bin: str | None = None
    if builder_bin:
        raw_bin = str(builder_bin).strip()
        if "/" in raw_bin or "\\" in raw_bin:
            resolved_builder_bin = str(_safe_resolve_user_file(raw_bin, "builder_bin"))
        else:
            located = shutil.which(raw_bin)
            if not located and run_builder and runner is subprocess.run:
                raise FileNotFoundError(f"Builder binary not found on PATH: {raw_bin!r}")
            resolved_builder_bin = located or raw_bin

    plan = build_pkg_stage_plan(
        stage_root,
        title_id=title_id,
        app_title=app_title,
        llm_port=llm_port,
        helper_port=helper_port,
        include_helper=include_helper,
        blocked_ids=blocked_title_ids,
        builder_bin=resolved_builder_bin,
        out_dir=out_dir,
    )
    stage_path = Path(plan.stage_dir)
    sce_sys_path = Path(plan.sce_sys_dir)
    out_pkg = Path(plan.out_pkg_path)

    _validate_target_paths(stage_path, sce_sys_path, out_pkg)
    stage_path.mkdir(parents=True, exist_ok=True)
    sce_sys_path.mkdir(parents=True, exist_ok=True)

    auto_gen_sfo = (not require_binary_sfo) if generate_binary_sfo is None else bool(generate_binary_sfo)

    param_sfo = sce_sys_path / "param.sfo"
    is_binary_sfo = False
    if param_sfo.is_file() and not param_sfo.is_symlink():
        is_binary_sfo = param_sfo.read_bytes()[:4] == b"\x00PSF"
    elif param_sfo.is_symlink():
        raise ValueError(f"Refusing symlink at {param_sfo}")

    if not param_sfo.exists():
        if auto_gen_sfo:
            param_sfo.write_bytes(build_binary_param_sfo(plan.title_id, plan.app_title))
            is_binary_sfo = True
        else:
            param_sfo.write_text(
                f"TITLE_ID={plan.title_id}\nTITLE={plan.app_title}\nCATEGORY=gd\n",
                encoding="utf-8",
            )
            is_binary_sfo = False

    if require_binary_sfo and not is_binary_sfo:
        raise ValueError(
            f"Staging folder {stage_path} does not yet contain a binary \\x00PSF sce_sys/param.sfo; "
            "pass generate_binary_sfo=True or supply a binary PARAM.SFO before packing a console .pkg."
        )

    copied: list[str] = []
    seen_names: set[str] = set()
    for raw_src in extra_files:
        src = _safe_resolve_user_file(raw_src, "extra file")
        dest = _safe_stage_child_path(stage_path, src.name)
        lower_name = dest.name.lower()
        if lower_name in seen_names:
            raise ValueError(f"Duplicate staged filename {dest.name!r} (case-insensitive collision).")
        seen_names.add(lower_name)
        shutil.copyfile(src, dest)
        copied.append(dest.name)

    gp4_file = Path(plan.gp4_path)
    gp4_file.write_text(
        generate_gp4_xml(stage_path, title_id=plan.title_id, passcode=norm_pass, require_param_sfo=True),
        encoding="utf-8",
    )

    manifest = {
        "format": 8,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "title_id": plan.title_id,
        "content_id": make_content_id(plan.title_id),
        "app_title": plan.app_title,
        "arch": "x86_64",
        "single_foreground_app_only": True,
        "binary_sfo_present": is_binary_sfo,
        "llm_endpoint": {"port": plan.llm_port, "mode": "serial_queue"},
        "helper_endpoint": (
            {"enabled": True, "port": plan.helper_port, "yield_to_llm": True, "fallback_status": "Not assessed"}
            if plan.include_helper and plan.helper_port is not None
            else {"enabled": False}
        ),
        "delivery_modes": {
            "goldhen_ftp": {"port": DEFAULT_FTP_PORT, "max_streams": 1, "remote_dir": "/data/pkg/", "list_64bit": True},
            "glk1_aead_tunnel": {"port": DEFAULT_SECURE_TUNNEL_PORT, "role": "pc_to_pc_relay_only"},
            "sealed_gpkg_bundle": {"magic": "GLKPKG01", "chunk_bytes": 1048576},
        },
        "gp4_path": str(gp4_file),
        "out_pkg_path": plan.out_pkg_path,
        "staged_files": copied,
        "warnings": list(plan.warnings),
    }
    manifest_path = stage_path / "pkg_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    builder_result: dict[str, Any] | None = None
    if run_builder:
        if not plan.builder_command:
            raise ValueError("run_builder=True requires builder_bin.")
        out_pkg.parent.mkdir(parents=True, exist_ok=True)
        run_kwargs: dict[str, Any] = {"capture_output": True, "text": True, "check": False}
        if builder_timeout_seconds is not None:
            run_kwargs["timeout"] = float(builder_timeout_seconds)
        if build_work is not None and (work_dir or os.environ.get("GARLIC_WORK_DIR") or os.environ.get("GARLIC_WORK_DIR_PS4")):
            eff_work = build_work.resolve_work_dir("ps4", override=work_dir, create=True)
            run_kwargs["env"] = build_work.build_subprocess_env(eff_work)
        elif build_work is not None:
            run_kwargs["env"] = build_work.build_subprocess_env(stage_path / ".tmp_work")
        try:
            done = runner(plan.builder_command, **run_kwargs)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"PKG builder timed out after {builder_timeout_seconds}s.") from exc

        builder_result = {
            "returncode": done.returncode,
            "stdout": (done.stdout or "").strip(),
            "stderr": (done.stderr or "").strip(),
        }
        if done.returncode != 0:
            raise RuntimeError(
                f"PKG builder exited with code {done.returncode}: {builder_result['stderr'] or builder_result['stdout']}"
            )
        if verify_output_pkg and (not out_pkg.is_file() or out_pkg.stat().st_size <= 0):
            raise RuntimeError(f"PKG builder exited 0 but produced no non-empty .pkg at {out_pkg}.")

    return {
        "ok": True,
        "plan": asdict(plan),
        "gp4_path": str(gp4_file),
        "manifest_path": str(manifest_path),
        "copied_files": copied,
        "binary_sfo_present": is_binary_sfo,
        "builder": builder_result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage, seal, build, check oracles, and deliver PS4 .pkg files.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools", help="Probe local .pkg builder binaries on PATH.")
    sub.add_parser("presets", help="Print safe non-overwrite PS4 Title ID presets.")

    p_assess = sub.add_parser("assess", help="Check PS4 (:8080/:8082) and network oracles before upload.")
    p_assess.add_argument("--host", required=True, help="PS4 private LAN IP")
    p_assess.add_argument("--llm-port", type=int, default=DEFAULT_LLM_PORT)
    p_assess.add_argument("--helper-port", type=int, default=DEFAULT_HELPER_PORT)

    p_deliver = sub.add_parser("deliver", help="Deliver an existing compiled .pkg via 1-stream GoldHEN FTP (:2121).")
    p_deliver.add_argument("pkg", help="Path to compiled PS4 .pkg file")
    p_deliver.add_argument("--host", required=True, help="PS4 private LAN IP")
    p_deliver.add_argument("--port", type=int, default=DEFAULT_FTP_PORT)
    p_deliver.add_argument("--remote", default="", help="Remote path under /data/pkg/ (defaults to /data/pkg/<name>)")
    p_deliver.add_argument("--execute", action="store_true", help="Actually upload (otherwise dry-run only)")
    p_deliver.add_argument("--no-sha256", action="store_true", help="Skip pre-upload SHA-256 pass on huge PKGs")

    p_clean = sub.add_parser("cleanup", help="Delete a staged .pkg from /data/pkg/ after PS4 install.")
    p_clean.add_argument("--host", required=True, help="PS4 private LAN IP")
    p_clean.add_argument("--port", type=int, default=DEFAULT_FTP_PORT)
    p_clean.add_argument("--remote", required=True, help="Remote path under /data/pkg/*.pkg")

    args = parser.parse_args(argv)
    if args.cmd == "tools":
        print(json.dumps(probe_pkg_builder_tools(), indent=2))
    elif args.cmd == "presets":
        print(json.dumps(PS4_BUILD_PRESETS, indent=2))
    elif args.cmd == "assess":
        print(json.dumps(assess_ps4_and_network_oracles(ps4_host=args.host, llm_port=args.llm_port, helper_port=args.helper_port), indent=2))
    elif args.cmd == "deliver":
        res = deliver_pkg_via_ftp(
            args.pkg,
            args.host,
            port=args.port,
            remote_path=args.remote,
            dry_run=not args.execute,
            compute_sha256=not args.no_sha256,
        )
        print(json.dumps(res, indent=2))
    elif args.cmd == "cleanup":
        res = cleanup_remote_pkg_via_ftp(args.host, args.remote, port=args.port)
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
