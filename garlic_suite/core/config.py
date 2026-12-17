r"""Portable, zero-PATH configuration & severe path edge-case resolver (Windows 11/10/lower + Linux)."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import platform
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC_RE = re.compile(r"^(?:\\\\|//)([^\\/]+)[\\/]([^\\/]+)")
_FORBIDDEN_ROOT_FILES = frozenset({
    "updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux",
})


def _probe_path_exists_readable(norm: str) -> tuple[bool, bool, str]:
    try:
        p_check = Path(norm)
        ex = p_check.exists()
        rd = os.access(norm, os.R_OK) if ex else False
        return ex, rd, ""
    except OSError as exc:
        return False, False, f"mount_or_io_error: {exc}"


class PathSafetyResolver:
    r"""Normalizes and validates local, USB, and network-drive paths across Windows/Linux/WSL.

    Handles severe edge cases:
    - UNC shares (\\server\share\zims and //server/share/zims)
    - Windows long paths (>260 chars via \\?\ prefix detection)
    - Spaces, quotes, and non-ASCII Unicode names
    - Disconnected / timed-out network mounts (3-second bounded probe, never freezes GUI)
    - Symlink traversal loops & dangerous console USB root flash files
    """

    def __init__(self, suite_root: str | Path | None = None, *, network_probe_timeout_sec: float = 3.0) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.system = platform.system().lower()
        self.network_probe_timeout_sec = max(0.2, float(network_probe_timeout_sec))

    def normalize(self, raw_path: str | Path, *, probe_timeout_sec: float | None = None) -> dict[str, Any]:
        text = str(raw_path or "").strip().strip('"').strip("'")
        if not text:
            return {"ok": False, "reason": "empty_path", "normalized": "", "kind": "invalid", "exists": False, "readable": False, "is_network_share": False, "error": "empty_path"}

        if chr(0) in text:
            return {"ok": False, "reason": "null_byte_rejected", "normalized": "", "kind": "invalid", "exists": False, "readable": False, "is_network_share": False, "error": "null_byte_rejected"}

        is_unc = bool(_UNC_RE.match(text))
        is_win_drive = bool(_DRIVE_LETTER_RE.match(text))
        expanded = os.path.expandvars(os.path.expanduser(text))

        if is_unc:
            kind = "unc_network"
            norm = expanded.replace("/", "\\") if self.system == "windows" else expanded.replace("\\", "/")
        elif is_win_drive and self.system != "windows":
            drive = expanded[0].lower()
            rest = expanded[2:].replace("\\", "/").lstrip("/")
            wsl_candidate = f"/mnt/{drive}/{rest}"
            kind = "windows_drive_on_posix"
            norm = wsl_candidate if Path(f"/mnt/{drive}").exists() else expanded
        else:
            kind = "local_or_mount"
            p = Path(expanded)
            if not p.is_absolute():
                p = self.suite_root / p
            try:
                norm = str(p.resolve(strict=False))
            except OSError:
                norm = str(p)

        is_network_share = is_unc or norm.startswith(("/mnt/", "/media/", "/run/user/", "/Volumes/"))
        long_path_risk = len(norm) >= 248 and self.system == "windows" and not norm.startswith("\\\\?\\")
        exists = False
        readable = False
        err = ""

        if is_network_share:
            t_lim = self.network_probe_timeout_sec if probe_timeout_sec is None else max(0.1, float(probe_timeout_sec))
            ex_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            fut = ex_pool.submit(_probe_path_exists_readable, norm)
            try:
                exists, readable, err = fut.result(timeout=t_lim)
            except concurrent.futures.TimeoutError:
                exists, readable, err = False, False, f"unreachable_network_share: probe timed out after {t_lim:.1f}s"
            finally:
                ex_pool.shutdown(wait=False, cancel_futures=True)
        else:
            exists, readable, err = _probe_path_exists_readable(norm)

        return {
            "ok": not bool(err),
            "raw": text,
            "normalized": norm,
            "kind": kind,
            "is_network_share": is_network_share,
            "long_path_risk": long_path_risk,
            "exists": exists,
            "readable": readable,
            "error": err,
        }

    def check_usb_root_safety(self, root_dir: str | Path) -> dict[str, Any]:
        """Fail-closed check blocking dangerous console NAND/boot flash files on USB roots."""
        info = self.normalize(root_dir)
        if not info["exists"]:
            return {"safe": False, "reason": info.get("error") or "path_not_found", "hazards": [], "path": info["normalized"]}
        p = Path(info["normalized"])
        hazards: list[str] = []
        try:
            for item in p.iterdir():
                if item.name.lower() in _FORBIDDEN_ROOT_FILES:
                    hazards.append(item.name)
        except OSError as exc:
            return {"safe": False, "reason": f"io_error: {exc}", "hazards": [], "path": info["normalized"]}
        return {"safe": len(hazards) == 0, "reason": "ok" if not hazards else "forbidden_root_flash_files", "hazards": hazards, "path": info["normalized"]}


@dataclass
class SuiteConfig:
    """Self-contained portable configuration; never mutates system PATH or Registry."""
    suite_root: str = ""
    data_dir: str = "data"
    cache_dir: str = "cache"
    logs_dir: str = "logs"
    secrets_dir: str = "secrets"
    zim_search_paths: list[str] = field(default_factory=lambda: ["data/zims"])
    ghidra_install_dir: str = ""
    rea_install_dir: str = ""
    rexglue_dir: str = ""
    oracle_bind_host: str = "127.0.0.1"
    oracle_port: int = 8083
    allow_private_lan: bool = False
    max_ram_mb_budget: int = 1024
    cool_temp_c: float = 72.0
    hot_temp_c: float = 82.0
    master_off_file: str = "GARLIC_MASTER_OFF"
    raw_math_passthrough: bool = True

    @classmethod
    def load(cls, config_path: str | Path | None = None, suite_root: str | Path | None = None) -> "SuiteConfig":
        root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        cfg = cls(suite_root=str(root))
        path = Path(config_path) if config_path else root / "suite_config.json"
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        return cfg

    def save(self, config_path: str | Path | None = None) -> Path:
        root = Path(self.suite_root).resolve() if self.suite_root else Path(__file__).resolve().parents[2]
        path = Path(config_path) if config_path else root / "suite_config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect portable Garlic Suite config & validate paths.")
    parser.add_argument("--check-path", default="", help="Validate a local, USB, or UNC network path")
    parser.add_argument("--check-usb", default="", help="Check a USB root for forbidden flash files")
    args = parser.parse_args(argv)
    resolver = PathSafetyResolver()
    if args.check_path:
        print(json.dumps(resolver.normalize(args.check_path), indent=2))
        return 0
    if args.check_usb:
        print(json.dumps(resolver.check_usb_root_safety(args.check_usb), indent=2))
        return 0
    print(json.dumps(asdict(SuiteConfig.load()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
