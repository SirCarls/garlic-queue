"""Android Companion APK Builder & ADB/MTP Installer for Console Oracle."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable

from . import build_work, config, killswitch

_MTP_URI_RE = re.compile(r"mtp://[^\s]+")


def android_project_dir(settings: Any = None) -> Path:
    """Locate the `console-oracle/android` Gradle project directory."""
    candidates: list[Path] = []
    home = config.app_home()
    if home is not None:
        candidates.append(home / "console-oracle" / "android")
    pkg_root = Path(__file__).resolve().parent.parent
    candidates.append(pkg_root / "console-oracle" / "android")
    candidates.append(Path.cwd() / "console-oracle" / "android")
    for cand in candidates:
        if (cand / "build.gradle.kts").is_file() or (cand / "settings.gradle.kts").is_file():
            return cand.resolve()
    return candidates[0].resolve()


def default_apk_path(project_dir: str | Path) -> Path:
    return Path(project_dir) / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"


def _find_android_sdk(work_dir: Path) -> Path | None:
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_dir():
            return Path(val).resolve()
    for cand in (
        work_dir / "android-sdk",
        Path.home() / "Android" / "Sdk",
        Path("/usr/lib/android-sdk"),
        Path("/opt/android-sdk"),
    ):
        if cand.is_dir():
            return cand.resolve()
    return None


def _discover_mtp_uri() -> str:
    gio = shutil.which("gio")
    if not gio:
        return ""
    try:
        proc = subprocess.run([gio, "mount", "-l"], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return ""
    m = _MTP_URI_RE.search(proc.stdout or "")
    return m.group(0) if m else ""


def inspect_android_project(
    settings: Any = None,
    *,
    project_dir: str | Path | None = None,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect Android project files, SDK/Gradle availability, and existing APK output."""
    proj = Path(project_dir).expanduser().resolve() if project_dir else android_project_dir(settings)
    wdir = build_work.resolve_work_dir("android", override=work_dir, settings=settings)
    sdk = _find_android_sdk(wdir)
    apk = default_apk_path(proj)
    gradlew_name = "gradlew.bat" if os.name == "nt" else "gradlew"
    gradlew = proj / gradlew_name
    gradle_bin = str(gradlew) if gradlew.is_file() else (shutil.which("gradle") or "")
    build_script_name = "build-apk.bat" if os.name == "nt" else "build-apk.sh"
    build_script = proj / build_script_name
    return {
        "ok": proj.is_dir() and ((proj / "build.gradle.kts").is_file() or (proj / "settings.gradle.kts").is_file()),
        "project_dir": str(proj),
        "work_dir": str(wdir),
        "build_script": str(build_script) if build_script.is_file() else "",
        "gradle_bin": gradle_bin,
        "java_bin": shutil.which("java") or "",
        "adb_bin": shutil.which("adb") or "",
        "gio_bin": shutil.which("gio") or "",
        "android_sdk": str(sdk) if sdk else "",
        "apk_path": str(apk),
        "apk_exists": apk.is_file(),
        "apk_size_bytes": apk.stat().st_size if apk.is_file() else 0,
        "mtp_uri": _discover_mtp_uri(),
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def install_apk_adb(
    apk_path: str | Path,
    *,
    serial: str = "",
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Install a built APK onto a connected Android device via `adb install -r`."""
    apk = Path(apk_path).expanduser().resolve()
    if not apk.is_file():
        return {"ok": False, "error": f"apk_not_found:{apk}"}
    adb = shutil.which("adb")
    if not adb:
        return {"ok": False, "error": "adb_not_found_in_PATH"}
    cmd = [adb]
    if serial.strip():
        cmd.extend(["-s", serial.strip()])
    cmd.extend(["install", "-r", str(apk)])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "apk_path": str(apk),
        "output": out,
        "error": "" if proc.returncode == 0 else (out or f"adb_exit_{proc.returncode}"),
    }


def copy_apk_mtp(
    apk_path: str | Path,
    *,
    mtp_uri: str = "",
    filename: str = "ConsoleOracle-debug.apk",
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Copy a built APK to an unlocked MTP-connected Android device's Download folder via `gio`."""
    apk = Path(apk_path).expanduser().resolve()
    if not apk.is_file():
        return {"ok": False, "error": f"apk_not_found:{apk}"}
    gio = shutil.which("gio")
    if not gio:
        return {"ok": False, "error": "gio_not_found_in_PATH"}
    uri = (mtp_uri or _discover_mtp_uri()).strip().rstrip("/")
    if not uri:
        return {"ok": False, "error": "no_mtp_device_mounted"}
    listed = subprocess.run([gio, "list", f"{uri}/"], capture_output=True, text=True, timeout=15)
    storage_dir = next((ln.strip() for ln in (listed.stdout or "").splitlines() if ln.strip()), "")
    if not storage_dir:
        return {"ok": False, "error": f"mtp_storage_unavailable:{uri}"}
    dest = f"{uri}/{storage_dir}/Download/{Path(filename).name}"
    proc = subprocess.run([gio, "copy", str(apk), dest], capture_output=True, text=True, timeout=timeout_sec)
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return {
        "ok": proc.returncode == 0,
        "apk_path": str(apk),
        "dest": dest,
        "output": out,
        "error": "" if proc.returncode == 0 else (out or f"gio_copy_exit_{proc.returncode}"),
    }


def build_android_apk(
    settings: Any = None,
    *,
    project_dir: str | Path | None = None,
    work_dir: str | Path | None = None,
    install_adb: bool = False,
    copy_mtp: bool = False,
    mtp_uri: str = "",
    dry_run: bool = False,
    timeout_sec: int = 900,
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build the Console Oracle Android debug APK using the selected build work directory."""
    if hasattr(killswitch, "assert_active"):
        killswitch.assert_active(settings, "Android APK build")

    info = inspect_android_project(settings, project_dir=project_dir, work_dir=work_dir)
    if not info["ok"]:
        return {"ok": False, "error": f"android_project_not_found:{info['project_dir']}", **info}

    proj = Path(info["project_dir"])
    wdir = Path(info["work_dir"])
    env = build_work.build_subprocess_env(wdir, base_env=os.environ, create=True)
    env["GARLIC_WORK_DIR_ANDROID"] = str(wdir)
    env["GRADLE_USER_HOME"] = str(wdir / "gradle_home")
    env["ANDROID_USER_HOME"] = str(wdir / "android_home")
    Path(env["GRADLE_USER_HOME"]).mkdir(parents=True, exist_ok=True)
    Path(env["ANDROID_USER_HOME"]).mkdir(parents=True, exist_ok=True)
    if mtp_uri.strip():
        env["MTP_URI"] = mtp_uri.strip()

    if info["build_script"]:
        cmd = ["cmd", "/c", info["build_script"]] if os.name == "nt" else ["bash", info["build_script"]]
    elif info["gradle_bin"]:
        cmd = [info["gradle_bin"], "assembleDebug"]
    else:
        return {"ok": False, "error": "no_gradle_or_build_script_available", **info}

    if dry_run:
        return {
            "ok": True,
            "mode": "dry-run",
            "cmd": cmd,
            "project_dir": str(proj),
            "work_dir": str(wdir),
            "apk_path": info["apk_path"],
        }

    if log_fn:
        log_fn(f"[APK] Building Console Oracle Android APK in {proj} (work: {wdir})...")

    proc = subprocess.run(cmd, cwd=str(proj), env=env, capture_output=True, text=True, timeout=timeout_sec)
    if log_fn:
        for line in (proc.stdout or "").splitlines()[-20:]:
            if line.strip():
                log_fn(f"[APK] {line}")
        if proc.returncode != 0:
            for line in (proc.stderr or "").splitlines()[-15:]:
                if line.strip():
                    log_fn(f"[APK:ERR] {line}")

    if proc.returncode != 0:
        return {
            "ok": False,
            "returncode": proc.returncode,
            "cmd": cmd,
            "error": (proc.stderr or proc.stdout or f"apk_build_exit_{proc.returncode}").strip(),
        }

    apk = default_apk_path(proj)
    if not apk.is_file():
        return {"ok": False, "error": f"apk_missing_after_build:{apk}"}

    res: dict[str, Any] = {
        "ok": True,
        "mode": "built",
        "apk_path": str(apk),
        "size_bytes": apk.stat().st_size,
        "sha256": _sha256_file(apk),
        "work_dir": str(wdir),
    }
    if install_adb:
        res["adb_install"] = install_apk_adb(apk)
    if copy_mtp:
        res["mtp_copy"] = copy_apk_mtp(apk, mtp_uri=mtp_uri)
    return res
