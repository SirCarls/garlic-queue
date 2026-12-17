#!/usr/bin/env python3
"""Separate non-overwriting PS4 helper & packaging assistant for `garlic-queue`.

Delegates Title ID overwrite protection (blocking ALL 6 stock `PSAI00001/02/03/09/27/29`
IDs + legacy placeholders) and real binary Orbis `\\x00PSF` `sce_sys/param.sfo` encoding
(`CATEGORY=gd`, `FORMAT=obs`) directly to `garlic_queue.ps4_pkg_builder`.
Uses `shutil.copyfile` (never `shutil.copy2`) so FAT32/exFAT/WSL2 staging never faults.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Sequence

from . import ps4_pkg_builder

TITLE_ID_RE = ps4_pkg_builder.TITLE_ID_RE
DEFAULT_LLM_PORT = ps4_pkg_builder.DEFAULT_LLM_PORT
DEFAULT_HELPER_PORT = ps4_pkg_builder.DEFAULT_HELPER_PORT
RESERVED_CONFLICT_IDS = ps4_pkg_builder.RESERVED_CONFLICT_IDS


@dataclass(frozen=True)
class SeparateHelperConfig:
    """Configuration for a non-overwriting PS4 helper staging tree."""

    title_id: str
    app_title: str
    stage_dir: str
    sce_sys_dir: str
    llm_port: int
    helper_port: int
    overwrite_protected: bool
    notes: tuple[str, ...]


def validate_separate_title_id(
    title_id: str,
    *,
    existing_llm_title_ids: Sequence[str] = (),
) -> str:
    """Validate a 9-char uppercase alphanumeric Title ID and block all stock PSAI* & Garlic collisions."""
    return ps4_pkg_builder.validate_title_id(title_id, blocked_title_ids=existing_llm_title_ids)


def build_separate_helper_config(
    stage_root: Path | str,
    *,
    title_id: str = "GRLCHLP01",
    app_title: str = "Garlic Queue PS4 Helper",
    llm_port: int = DEFAULT_LLM_PORT,
    helper_port: int = DEFAULT_HELPER_PORT,
    existing_llm_title_ids: Sequence[str] = (),
) -> SeparateHelperConfig:
    """Create a validated configuration for a separate, non-overwriting PS4 helper."""
    tid = validate_separate_title_id(title_id, existing_llm_title_ids=existing_llm_title_ids)
    clean_title = " ".join(str(app_title or "Garlic Queue PS4 Helper").split())[:64] or "Garlic Queue PS4 Helper"

    for label, port in (("llm_port", llm_port), ("helper_port", helper_port)):
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            raise ValueError(f"{label} must be an integer between 1024 and 65535; got {port!r}.")
    if int(llm_port) == int(helper_port):
        raise ValueError(f"helper_port ({helper_port}) must differ from llm_port ({llm_port}).")

    root = Path(stage_root).resolve()
    stage_dir = root / f"ps4_separate_helper_{tid.lower()}"
    sce_sys_dir = stage_dir / "sce_sys"

    return SeparateHelperConfig(
        title_id=tid,
        app_title=clean_title,
        stage_dir=str(stage_dir),
        sce_sys_dir=str(sce_sys_dir),
        llm_port=int(llm_port),
        helper_port=int(helper_port),
        overwrite_protected=True,
        notes=(
            f"Uses distinct Title ID {tid} (blocks PSAI00001/02/03/09/27/29) and separate port {helper_port}.",
            "Writes real binary \\x00PSF sce_sys/param.sfo (CATEGORY=gd, FORMAT=obs) for OrbisPkgTool / orbis-pub-cmd.",
            "PS4 runs one foreground app at a time; yields 'Not assessed' when :8080 Garlic-LLM is busy.",
            "PS4 is x86_64; use --on x360 for Xbox 360 32-bit PPC CR0/carry or --on ps3 for 64-bit PPU / Cell SPU.",
        ),
    )


def stage_separate_ps4_helper(
    stage_root: Path | str,
    *,
    title_id: str = "GRLCHLP01",
    app_title: str = "Garlic Queue PS4 Helper",
    llm_port: int = DEFAULT_LLM_PORT,
    helper_port: int = DEFAULT_HELPER_PORT,
    existing_llm_title_ids: Sequence[str] = (),
    include_files: Sequence[Path | str] = (),
    builder_bin: str | None = None,
    gp4_path: Path | str | None = None,
    out_dir: Path | str | None = None,
    run_builder: bool = False,
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    """Stage a separate, non-overwriting PS4 helper folder with real binary PARAM.SFO and manifest."""
    cfg = build_separate_helper_config(
        stage_root,
        title_id=title_id,
        app_title=app_title,
        llm_port=llm_port,
        helper_port=helper_port,
        existing_llm_title_ids=existing_llm_title_ids,
    )
    stage_path = Path(cfg.stage_dir)
    sce_sys_path = Path(cfg.sce_sys_dir)
    stage_path.mkdir(parents=True, exist_ok=True)
    sce_sys_path.mkdir(parents=True, exist_ok=True)

    param_sfo = sce_sys_path / "param.sfo"
    sfo_bytes = ps4_pkg_builder.build_binary_param_sfo(cfg.title_id, cfg.app_title)
    param_sfo.write_bytes(sfo_bytes)

    copied: list[str] = []
    for raw_src in include_files:
        src = Path(raw_src)
        if src.is_file() and not src.is_symlink():
            shutil.copyfile(src, stage_path / src.name)
            copied.append(src.name)

    manifest = {
        "schema": 2,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "title_id": cfg.title_id,
        "app_title": cfg.app_title,
        "overwrite_protected": True,
        "binary_sfo_magic": "00505346",
        "arch": "x86_64",
        "llm_port": cfg.llm_port,
        "helper_port": cfg.helper_port,
        "yield_when_llm_busy": True,
        "fallback_status": "Not assessed",
        "staged_files": copied,
        "notes": list(cfg.notes),
    }
    manifest_path = stage_path / "helper_pkg_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    builder_out: dict[str, Any] | None = None
    if run_builder:
        if not (builder_bin and gp4_path and out_dir):
            raise ValueError("run_builder=True requires builder_bin, gp4_path, and out_dir.")
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        cmd = [str(builder_bin), "img_create", str(Path(gp4_path)), str(Path(out_dir) / f"{cfg.title_id}.pkg")]
        proc = runner(cmd, capture_output=True, text=True, check=False)
        builder_out = {
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
        if proc.returncode != 0:
            raise RuntimeError(f"Builder failed ({proc.returncode}): {builder_out['stderr'] or builder_out['stdout']}")

    return {
        "ok": True,
        "config": asdict(cfg),
        "binary_sfo_present": param_sfo.read_bytes().startswith(b"\x00PSF"),
        "manifest_path": str(manifest_path),
        "copied_files": copied,
        "builder": builder_out,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage a separate, non-overwriting PS4 helper app/package.")
    parser.add_argument("--stage-root", type=Path, default=Path("data/ps4_helper_stage"))
    parser.add_argument("--title-id", default="GRLCHLP01")
    parser.add_argument("--app-title", default="Garlic Queue PS4 Helper")
    parser.add_argument("--llm-port", type=int, default=DEFAULT_LLM_PORT)
    parser.add_argument("--helper-port", type=int, default=DEFAULT_HELPER_PORT)
    parser.add_argument("--exclude-title-id", action="append", default=[])
    parser.add_argument("--include-file", action="append", default=[])
    parser.add_argument("--run-builder", action="store_true")
    parser.add_argument("--builder-bin", default=None)
    parser.add_argument("--gp4-path", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        out = stage_separate_ps4_helper(
            args.stage_root,
            title_id=args.title_id,
            app_title=args.app_title,
            llm_port=args.llm_port,
            helper_port=args.helper_port,
            existing_llm_title_ids=args.exclude_title_id,
            include_files=args.include_file,
            builder_bin=args.builder_bin,
            gp4_path=args.gp4_path,
            out_dir=args.out_dir,
            run_builder=args.run_builder,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
