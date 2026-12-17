"""Unified selectable build & temp work directory manager with per-console overrides.

Ensures every build tool (PS4 Garlic-LLM `build_chat.py`, `port_ps4_model.py`,
`ps4_pkg_builder.py`, `OrbisPkgTool`/`orbis-pub-cmd`, `zig`, HuggingFace/PyTorch caches,
and PS3/Xbox 360 `ps3_oracle_core.py`) places temporary and intermediate files in a
user-selected work directory instead of spilling into `/tmp` or `~/.cache`.

Resolution order for any console (`ps4`, `ps3`, `x360`, `ps2`, `og_xbox`, `pc`):
  1. Explicit per-console `override` path (from that console's page or CLI flag)
  2. Per-console environment variable `GARLIC_WORK_DIR_<CONSOLE>` (e.g. `GARLIC_WORK_DIR_PS4`)
  3. Explicit `global_work_dir` (from the Global Build/Temp Dir setting) + `/<console>`
  4. Global environment variable `GARLIC_WORK_DIR` + `/<console>`
  5. Portable default `<app_home>/.runtime/work/<console>` (or `<data_path>/work/<console>`)
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any, Mapping

from . import config

_CONSOLE_ALIASES: dict[str, str] = {
    "xbox": "og_xbox",
    "og-xbox": "og_xbox",
    "ogxbox": "og_xbox",
    "original_xbox": "og_xbox",
}

_VALID_CONSOLES = frozenset({"ps4", "ps3", "x360", "ps2", "og_xbox", "ps5", "wiiu", "switch", "pc", "android"})


def _norm_console(console_id: str) -> str:
    cid = str(console_id or "").strip().lower()
    cid = _CONSOLE_ALIASES.get(cid, cid)
    return cid if cid in _VALID_CONSOLES else ""


def validate_work_dir(path: str | Path, *, allow_system_tmp: bool = False) -> Path:
    """Resolve and validate a build/temp directory, refusing `/tmp` or `/var/tmp` by default."""
    raw = str(path or "").strip()
    if not raw:
        raise ValueError("Work directory path is empty.")
    p = Path(raw).expanduser().resolve()
    posix = p.as_posix()
    if not allow_system_tmp and (
        posix in ("/tmp", "/var/tmp") or posix.startswith("/tmp/") or posix.startswith("/var/tmp/")
    ):
        raise ValueError(
            f"Refused system temp path {p} as build work directory (can fill root/tmpfs); "
            "pick a folder on a drive with ample free space or pass allow_system_tmp=True."
        )
    return p


def default_work_root(settings: Any = None) -> Path:
    """Return the default global build/temp work root inside the project or user data folder."""
    env_global = os.environ.get("GARLIC_WORK_DIR", "").strip()
    if env_global:
        return Path(env_global).expanduser().resolve()
    home = config.app_home()
    if home is not None:
        return (home / ".runtime" / "work").resolve()
    if settings is not None and getattr(settings, "data_path", None):
        return (Path(settings.data_path).expanduser().resolve() / "work")
    return (config.default_data_path() / "work").resolve()


def resolve_work_dir(
    console_id: str = "",
    *,
    override: str | Path | None = None,
    global_work_dir: str | Path | None = None,
    settings: Any = None,
    subdir: str = "",
    allow_system_tmp: bool = False,
    create: bool = False,
) -> Path:
    """Resolve the active build/temp directory for `console_id` with per-console override support."""
    cid = _norm_console(console_id)
    base: Path | None = None

    if override is not None and str(override).strip():
        base = validate_work_dir(override, allow_system_tmp=allow_system_tmp)
    elif cid:
        env_key = f"GARLIC_WORK_DIR_{cid.upper()}"
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            base = validate_work_dir(env_val, allow_system_tmp=allow_system_tmp)

    if base is None:
        if global_work_dir is not None and str(global_work_dir).strip():
            root = validate_work_dir(global_work_dir, allow_system_tmp=allow_system_tmp)
        else:
            root = default_work_root(settings=settings)
        base = (root / cid) if cid else root

    target = (base / subdir.strip("/\\")) if subdir and subdir.strip("/\\") else base
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def build_subprocess_env(
    work_dir: str | Path,
    *,
    base_env: Mapping[str, str] | None = None,
    create: bool = True,
) -> dict[str, str]:
    """Return a subprocess environment dict with TMPDIR/TEMP/TMP/HF_HOME/ZIG caches inside `work_dir`."""
    root = Path(work_dir).expanduser().resolve()
    tmp_dir = root / "tmp"
    hf_dir = root / "hf_cache"
    zig_dir = root / "zig_cache"
    xdg_dir = root / "xdg_cache"
    if create:
        for d in (root, tmp_dir, hf_dir, zig_dir, xdg_dir):
            d.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ if base_env is None else base_env)
    env["GARLIC_WORK_DIR"] = str(root)
    env["TMPDIR"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["HF_HOME"] = str(hf_dir)
    env["HUGGINGFACE_HUB_CACHE"] = str(hf_dir / "hub")
    env["ZIG_LOCAL_CACHE_DIR"] = str(zig_dir / "local")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(zig_dir / "global")
    env["XDG_CACHE_HOME"] = str(xdg_dir)
    return env


def work_dir_free_gib(path: str | Path) -> float | None:
    """Return free GiB on the filesystem holding `path` (walking up to the nearest existing ancestor)."""
    p = Path(path).expanduser().resolve()
    probe = p
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        return round(usage.free / (1024**3), 2)
    except OSError:
        return None


def clean_work_dir(work_dir: str | Path, *, include_caches: bool = False) -> dict[str, Any]:
    """Remove temporary build files under `work_dir/tmp` (and optionally caches/staging)."""
    root = Path(work_dir).expanduser().resolve()
    targets = [root / "tmp"]
    if include_caches:
        targets.extend([root / "model_cache", root / "hf_cache", root / "zig_cache", root / "xdg_cache", root / "stage"])

    removed_files = 0
    freed_bytes = 0
    for sub in targets:
        if not sub.exists() or sub.is_symlink():
            continue
        for item in list(sub.iterdir()):
            if item.is_symlink():
                item.unlink(missing_ok=True)
                removed_files += 1
            elif item.is_file():
                try:
                    freed_bytes += item.stat().st_size
                except OSError:
                    pass
                item.unlink(missing_ok=True)
                removed_files += 1
            elif item.is_dir():
                for child in item.rglob("*"):
                    if child.is_file() and not child.is_symlink():
                        try:
                            freed_bytes += child.stat().st_size
                        except OSError:
                            pass
                        removed_files += 1
                shutil.rmtree(item, ignore_errors=True)
    return {
        "ok": True,
        "work_dir": str(root),
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "freed_mib": round(freed_bytes / (1024 * 1024), 2),
    }


def default_done_root(settings: Any = None) -> Path:
    """Return the permanent 'done' builds root (never touched by clean_work_dir)."""
    env_done = os.environ.get("GARLIC_DONE_DIR", "").strip()
    if env_done:
        return Path(env_done).expanduser().resolve()
    home = config.app_home()
    if home is not None:
        return (home / "done").resolve()
    if settings is not None and getattr(settings, "data_path", None):
        return (Path(settings.data_path).expanduser().resolve() / "done")
    return (config.default_data_path() / "done").resolve()


def resolve_done_dir(
    console_id: str = "",
    *,
    override: str | Path | None = None,
    global_done_dir: str | Path | None = None,
    settings: Any = None,
    allow_system_tmp: bool = False,
    create: bool = False,
) -> Path:
    """Resolve the permanent finished-builds directory (`done/<console>`)."""
    cid = _norm_console(console_id)
    if override is not None and str(override).strip():
        base = validate_work_dir(override, allow_system_tmp=allow_system_tmp)
    elif global_done_dir is not None and str(global_done_dir).strip():
        root = validate_work_dir(global_done_dir, allow_system_tmp=allow_system_tmp)
        base = (root / cid) if cid else root
    else:
        root = default_done_root(settings=settings)
        base = (root / cid) if cid else root
    if create:
        base.mkdir(parents=True, exist_ok=True)
    return base


def promote_to_done(
    src_path: str | Path,
    console_id: str = "",
    *,
    done_dir: str | Path | None = None,
    settings: Any = None,
    allow_system_tmp: bool = False,
) -> Path:
    """Copy a finished artifact (file or directory) from temp work into the permanent done/<console>/ folder."""
    src = Path(src_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Finished build artifact not found: {src}")
    dest_root = resolve_done_dir(
        console_id, override=done_dir, settings=settings, allow_system_tmp=allow_system_tmp, create=True
    )
    dest = dest_root / src.name
    if src.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
    else:
        tmp = dest_root / f".{src.name}.tmp"
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)
    return dest
