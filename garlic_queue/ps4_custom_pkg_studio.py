#!/usr/bin/env python3
"""Unified Dark-Mode PS4 Custom Garlic-LLM (GRLCCST01) Multi-Model PKG Studio & Auto-Model Pipeline.

Pure Python standard library (Tkinter optional; headless `Ps4CustomPkgPipeline` runs
in CI, CLI, or embedded inside `garlic_queue/consoles_tab.py`).

Fixes the missing-model gap:
- When you select preset slugs (or any HuggingFace `owner/repo`) to embed or side-load
  and `auto_build_models=True` (default), Step 3 automatically downloads, merges (if LoRA),
  converts locally to PS4 `PMQ5`/`PMT5` (zero Modal cloud account required), and validates
  `<repo>/models/<slug>/` before patching and running `build_chat.py --custom`.
- Adds 1-click stock v1.22 `.pkg` download (SHA-256 verified) and 1-click "Download & Build
  Selected Models Only" directly inside the dark-mode GUI.
- Zero hardcoded personal LAN IPs (reads `PS4_IP` env var or user entry).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable, Sequence
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
TOOLS_DIR = HERE.parent / "tools"
for _path in (HERE, TOOLS_DIR):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

try:
    import apply_garlic_custom_fork as fork_patcher  # noqa: E402
except ImportError:
    try:
        import apply_garlic_custom_fork_v5_2 as fork_patcher  # noqa: E402
    except ImportError:
        fork_patcher = None  # type: ignore[assignment]

import port_ps4_model as model_porter  # noqa: E402
try:
    from . import build_work as _build_work
except ImportError:  # pragma: no cover - standalone script execution
    try:
        import build_work as _build_work  # type: ignore[no-redef]
    except ImportError:
        _build_work = None  # type: ignore[assignment]

PS4_REVISIONS: dict[str, dict[str, Any]] = {
    "fat_10xx_11xx": {
        "label": "PS4 Fat (CUH-10xx / 11xx — 28nm, 18 CU, SATA II, 2.4GHz Wi-Fi)",
        "recommended_cu_profile": "quiet",
        "soft_prompt_budget_tokens": 4096,
        "require_ethernet": True,
        "note": "High thermal load (~145W); use Gigabit Ethernet and quiet/silent CU profile for overnight queues.",
    },
    "fat_12xx": {
        "label": "PS4 Fat Rev (CUH-12xx — 28nm rev, 8x1GB GDDR5, 18 CU, SATA II)",
        "recommended_cu_profile": "auto",
        "soft_prompt_budget_tokens": 5120,
        "require_ethernet": True,
        "note": "Cooler than 10xx/11xx; still 2.4GHz-only Wi-Fi — wire Gigabit Ethernet for multi-GB transfers.",
    },
    "slim_20xx_22xx": {
        "label": "PS4 Slim (CUH-20xx / 21xx / 22xx — 16nm, 18 CU, 5GHz Wi-Fi, SATA II)",
        "recommended_cu_profile": "auto",
        "soft_prompt_budget_tokens": 6144,
        "require_ethernet": False,
        "note": "Best 24/7 base-tier node (~75-85W load); wired Ethernet still recommended for multi-GB PKGs.",
    },
    "pro_70xx": {
        "label": "PS4 Pro Launch (CUH-70xx — 16nm Neo, 36 CU, +640 MiB, SATA III)",
        "recommended_cu_profile": "quiet",
        "soft_prompt_budget_tokens": 8192,
        "require_ethernet": False,
        "note": "Loud blower at full 36 CU; quiet/base18 CU profile keeps +640 MiB Neo RAM while reducing noise.",
    },
    "pro_71xx_72xx": {
        "label": "PS4 Pro Rev (CUH-71xx / 72xx — 16nm Neo, 36 CU, +640 MiB, SATA III)",
        "recommended_cu_profile": "auto",
        "soft_prompt_budget_tokens": 8192,
        "require_ethernet": False,
        "note": "Fastest node (up to 60 t/s 9B, ~20 t/s 27B, 3 MTP drafts, SATA III conv_disk). FW 9.00: benign CE-34878-0 on 27B exit.",
    },
}

DARK = {
    "bg": "#12151c",
    "panel": "#1b202b",
    "surface": "#242b38",
    "fg": "#eef2f8",
    "muted": "#9aa4b2",
    "accent": "#3b82f6",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "bad": "#ef4444",
    "border": "#2f3848",
}


@dataclass
class CustomPkgBuildConfig:
    repo_dir: str
    title_id: str = "GRLCCST01"
    ps4_revision: str = "slim_20xx_22xx"
    ps4_free_gib: float = 150.0
    thin_shell: bool = False
    include_stock_dual: bool = True
    embed_model_dirs: list[str] = field(default_factory=list)
    sideload_model_dirs: list[str] = field(default_factory=list)
    auto_build_models: bool = True
    download_hf_first: bool = False
    base_27b_weights: str = ""
    cu_profile: str = "auto"
    ps4_host: str = ""
    llm_port: int = 8080
    ftp_port: int = 2121
    bridge_port: int = 8091
    deliver_mode: str = "ftp"  # ftp | exfat_usb | none
    usb_dest: str = ""
    work_dir: str = ""
    clean_temp_after: bool = False
    dry_run: bool = True


class Ps4CustomPkgPipeline:
    """Headless, testable end-to-end orchestrator for GRLCCST01 model download/build, compile & delivery."""

    def __init__(self, *, log_fn: Callable[[str], None] | None = None) -> None:
        self.logs: list[str] = []
        self._log_fn = log_fn

    def _say(self, msg: str) -> None:
        self.logs.append(msg)
        if self._log_fn:
            self._log_fn(msg)

    @staticmethod
    def probe_repo_toolchain(repo_dir: str | Path) -> dict[str, Any]:
        root = Path(repo_dir).expanduser().resolve()
        tc = Path(os.environ.get("GARLIC_TOOLCHAIN") or (root / "toolchain"))
        oo = tc / "OpenOrbis" / "PS4Toolchain"
        zig_exe = tc / "zig" / ("zig.exe" if os.name == "nt" else "zig")
        dotnet_exe = tc / "dotnet" / ("dotnet.exe" if os.name == "nt" else "dotnet")
        pkgtool = oo / ("bin/windows/PkgTool.Core.dll" if os.name == "nt" else "bin/linux/PkgTool.Core")
        return {
            "repo_ok": (root / "build_chat.py").is_file(),
            "toolchain_root": str(tc),
            "openorbis_present": oo.is_dir(),
            "zig_present": zig_exe.is_file() or bool(shutil.which("zig")),
            "pkgtool_present": pkgtool.is_file(),
            "dotnet_present": (dotnet_exe.is_file() or bool(shutil.which("dotnet"))) if os.name == "nt" else True,
            "ready_to_compile": (root / "build_chat.py").is_file() and oo.is_dir() and pkgtool.is_file(),
        }

    @staticmethod
    def probe_ps4_health(host: str, port: int = 8080, *, timeout: float = 1.5) -> dict[str, Any]:
        if not host or not model_porter.is_private_lan_host(host):
            return {"reachable": False, "busy": False, "waiting": 0, "status": "Not assessed"}
        url = f"http://{host.strip()}:{int(port)}/health"
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read(16384).decode("utf-8", errors="replace"))
            busy = bool(data.get("busy", False))
            waiting = int(data.get("waiting", 0) or 0)
            return {
                "reachable": True,
                "busy": busy or waiting > 0,
                "waiting": waiting,
                "status": "busy" if (busy or waiting > 0) else "online",
                "raw": data,
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {"reachable": False, "busy": False, "waiting": 0, "status": "Not assessed"}

    def _resolve_or_build_model(
        self,
        repo: Path,
        item: str,
        label: str,
        cfg: CustomPkgBuildConfig,
        *,
        runner: Callable[..., Any],
        model_builder: Callable[..., dict[str, Any]] | None,
    ) -> tuple[bool, dict[str, Any], Path | None]:
        builtin_9b = repo / "chat" / "assets_9b" / "model.idx"
        builtin_27b = repo / "chat" / "assets_27b" / "model.idx"

        # 1. Check direct path or `<repo>/models/<slug>`
        direct = Path(item).expanduser()
        by_slug = repo / "models" / model_porter.sanitize_slug(item)
        existing_dir = direct.resolve() if direct.is_dir() else (by_slug.resolve() if by_slug.is_dir() else None)

        if existing_dir is not None:
            ref_idx = (
                builtin_27b
                if ((existing_dir / "bonsai-2.5-27b-t1.bin").is_file() and builtin_27b.is_file())
                else (builtin_9b if builtin_9b.is_file() else None)
            )
            val = model_porter.validate_ps4_model_folder(existing_dir, builtin_idx=ref_idx)
            if val.get("ok"):
                return True, val, existing_dir

        # 2. Dry-run preview for presets or HF repos
        is_known_source = item in model_porter.CURATED_PS4_PRESETS or ("/" in item and not item.startswith("/"))
        if cfg.dry_run and is_known_source:
            preset = model_porter.CURATED_PS4_PRESETS.get(item)
            return True, {
                "ok": True,
                "slug": preset.slug if preset else model_porter.sanitize_slug(item),
                "hf_source": preset.hf_source if preset else item,
                "will_auto_build": bool(cfg.auto_build_models),
                "planned_preset": True,
            }, by_slug

        # 3. Auto-download & convert missing model locally!
        if cfg.auto_build_models and is_known_source:
            self._say(f"[STEP 3/6] Auto-downloading & building missing {label} model: {item} ...")
            builder_fn = model_builder or model_porter.build_ps4_model_folder
            built = builder_fn(
                repo,
                item,
                base_27b_weights=cfg.base_27b_weights or None,
                download_hf_first=cfg.download_hf_first,
                work_dir=cfg.work_dir or None,
                clean_cache_after=cfg.clean_temp_after,
                runner=runner,
                log_fn=self._say,
            )
            if not built.get("ok"):
                return False, built, None
            built_dir = Path(built["model_dir"]).resolve()
            return True, built.get("validation") or built, built_dir

        err = (
            f"Selected {label} model folder does not exist: {item}. "
            "Enable auto_build_models=True (or run `python3 port_ps4_model.py build-model --repo <repo> --model <preset>`)."
        )
        return False, {"ok": False, "error": err}, None

    def run_pipeline(
        self,
        cfg: CustomPkgBuildConfig,
        *,
        runner: Callable[..., Any] = subprocess.run,
        ftp_factory: Callable[[], Any] | None = None,
        model_builder: Callable[..., dict[str, Any]] | None = None,
        skip_health_probe: bool = False,
    ) -> dict[str, Any]:
        ks = model_porter.check_dual_killswitch((cfg.repo_dir,))
        if ks:
            self._say(f"[BLOCK] {ks}")
            return {"ok": False, "status": "killswitch_engaged", "error": ks}

        tid = (cfg.title_id or "").strip().upper()
        if tid in model_porter.RESERVED_STOCK_IDS or len(tid) != 9 or not tid.isalnum():
            err = f"Invalid or reserved stock Title ID {tid!r}; must be 9-char alphanumeric outside stock PSAI* IDs."
            self._say(f"[FAIL] {err}")
            return {"ok": False, "status": "invalid_title_id", "error": err}

        # Step 1: 150 GiB (configurable) HDD budget check
        budget = model_porter.plan_ps4_storage_budget(
            cfg.embed_model_dirs,
            cfg.sideload_model_dirs,
            free_gib=cfg.ps4_free_gib,
            thin_shell=cfg.thin_shell,
            include_stock_dual=cfg.include_stock_dual,
        )
        self._say(
            f"[STEP 1/6] Budget ({budget['mode']}): PKG ~{budget['pkg_gib']} GiB | "
            f"2x FTP Peak ~{budget['ftp_install_peak_gib']} GiB | Free after install ~{budget['remaining_free_gib']} GiB"
        )
        if not budget["ok"]:
            self._say(f"[FAIL] {budget['warning']}")
            return {"ok": False, "status": "budget_exceeded", "budget": budget, "error": budget["warning"]}

        # Step 2: PS4 contention pre-flight
        health = {"reachable": False, "busy": False, "waiting": 0, "status": "Not assessed"}
        if not skip_health_probe and cfg.deliver_mode == "ftp" and cfg.ps4_host:
            health = self.probe_ps4_health(cfg.ps4_host, cfg.llm_port)
            if health["busy"]:
                self._say("[WARN] PS4 :8080 is actively busy/queued; deferring build/upload as Not assessed.")
                return {
                    "ok": False,
                    "status": "deferred_ps4_busy",
                    "hardware_status": "Not assessed",
                    "health": health,
                }
        self._say(f"[STEP 2/6] PS4 :8080 status={health['status']} | Revision={cfg.ps4_revision}")

        # Step 3: Resolve, auto-download/convert if missing, and validate every selected model
        repo = Path(cfg.repo_dir).expanduser().resolve()
        validated_embed: list[dict[str, Any]] = []
        validated_sideload: list[dict[str, Any]] = []
        resolved_embed_dirs: list[Path] = []
        resolved_sideload_dirs: list[Path] = []

        for label, src_list, dst_list, dir_list in (
            ("embed", cfg.embed_model_dirs, validated_embed, resolved_embed_dirs),
            ("sideload", cfg.sideload_model_dirs, validated_sideload, resolved_sideload_dirs),
        ):
            for item in src_list:
                ok_m, info_m, mdir = self._resolve_or_build_model(
                    repo,
                    item,
                    label,
                    cfg,
                    runner=runner,
                    model_builder=model_builder,
                )
                if not ok_m:
                    err = info_m.get("error", f"Model preparation failed for {item}")
                    self._say(f"[FAIL] {err}")
                    return {"ok": False, "status": "model_prepare_failed", "model": item, "error": err, "detail": info_m}
                dst_list.append(info_m)
                if mdir is not None:
                    dir_list.append(mdir)

        # Ensure stock 9B base weights exist if building --full (auto-convert Qwen3.5-9B locally if missing)
        if not cfg.dry_run and not cfg.thin_shell and cfg.include_stock_dual:
            stock_9b_bin = repo / "models" / "qwen3.5-9b-q4s.bin"
            if not stock_9b_bin.is_file() and cfg.auto_build_models:
                self._say("[STEP 3/6] Stock models/qwen3.5-9b-q4s.bin missing; auto-building stock Qwen/Qwen3.5-9B locally...")
                b_fn = model_builder or model_porter.build_ps4_model_folder
                st_res = b_fn(
                    repo,
                    "qwen35-9b-stock",
                    out_dir=repo / "models" / "qwen35-9b-stock",
                    download_hf_first=cfg.download_hf_first,
                    runner=runner,
                    log_fn=self._say,
                )
                if st_res.get("ok"):
                    src_dir = Path(st_res["model_dir"])
                    for fn in ("qwen3.5-9b-q4s.bin", "qwen3.5-9b-mtp.bin"):
                        if (src_dir / fn).is_file():
                            shutil.copy2(src_dir / fn, repo / "models" / fn)

        self._say(
            f"[STEP 3/6] Ready: {len(validated_embed)} embedded + {len(validated_sideload)} side-load model(s)."
        )

        # Step 4: Dry-run or apply v5.2 idempotent custom fork patcher
        patch_res: dict[str, Any] = {"ok": True, "skipped": True}
        if fork_patcher is not None:
            patch_res = fork_patcher.patch_garlic_llm_repo(repo, dry_run=cfg.dry_run)
            if not patch_res.get("ok"):
                self._say(f"[FAIL] Fork patcher failed: {patch_res}")
                return {"ok": False, "status": "fork_patch_failed", "patch": patch_res}
            self._say(f"[STEP 4/6] Fork patcher v5.2 ok (dry_run={cfg.dry_run}).")
        else:
            self._say("[STEP 4/6] apply_garlic_custom_fork_v5_2.py not beside studio; assuming repo already patched.")

        # Step 5: Assemble build_chat.py --custom command
        build_cmd = [sys.executable, str(repo / "build_chat.py"), "--custom"]
        if cfg.thin_shell:
            build_cmd.append("--thin-shell")
        elif cfg.include_stock_dual:
            build_cmd.append("--full")
        real_embed_dirs = [str(d) for d in resolved_embed_dirs if d.is_dir()]
        if real_embed_dirs and not cfg.thin_shell:
            build_cmd.append("--embed-models=" + ",".join(real_embed_dirs))

        if cfg.dry_run:
            self._say(f"[STEP 5/6] [DRY-RUN] Would run: {' '.join(build_cmd)}")
            return {
                "ok": True,
                "dry_run": True,
                "status": "dry_run_ready",
                "title_id": tid,
                "revision": PS4_REVISIONS.get(cfg.ps4_revision, {}),
                "budget": budget,
                "patch": patch_res,
                "build_command": build_cmd,
                "validated_embed": validated_embed,
                "validated_sideload": validated_sideload,
                "toolchain": self.probe_repo_toolchain(repo),
            }

        self._say(f"[STEP 5/6] Compiling custom PKG: {' '.join(build_cmd)}")
        run_kwargs: dict[str, Any] = {"cwd": str(repo), "capture_output": True, "text": True, "timeout": 1800}
        if _build_work is not None:
            eff_work = _build_work.resolve_work_dir("ps4", override=cfg.work_dir or None, create=True)
            run_kwargs["env"] = _build_work.build_subprocess_env(eff_work)
        proc = runner(build_cmd, **run_kwargs)
        if getattr(proc, "returncode", 1) != 0:
            err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", ""))[-500:]
            self._say(f"[FAIL] build_chat.py exited with {getattr(proc, 'returncode', 1)}: {err}")
            return {"ok": False, "status": "build_failed", "error": err}

        pkg_path = repo / "build" / "chat" / f"IV0000-{tid}_00-GARLICCUSTOM0001.pkg"
        if not pkg_path.is_file():
            cands = sorted((repo / "build" / "chat").glob(f"*{tid}*.pkg"))
            pkg_path = cands[-1] if cands else pkg_path
        if not pkg_path.is_file():
            err = f"Expected compiled .pkg not found at {pkg_path}"
            self._say(f"[FAIL] {err}")
            return {"ok": False, "status": "pkg_missing_after_build", "error": err}

        with pkg_path.open("rb") as fh:
            head = fh.read(4)
        if head != b"\x7fCNT":
            err = f"Built .pkg does not start with PS4 \\x7fCNT magic (got {head.hex()})"
            self._say(f"[FAIL] {err}")
            return {"ok": False, "status": "invalid_pkg_magic", "error": err}

        # Step 6: Deliver PKG + side-load models
        delivery: dict[str, Any] = {"mode": cfg.deliver_mode, "pkg": str(pkg_path)}
        if cfg.deliver_mode == "exfat_usb":
            if not cfg.usb_dest or not Path(cfg.usb_dest).is_dir():
                return {"ok": False, "status": "usb_dest_missing", "error": "Select an existing exFAT USB mount folder."}
            dst = Path(cfg.usb_dest).resolve() / pkg_path.name
            shutil.copy2(pkg_path, dst)
            delivery["copied_to_usb"] = str(dst)
            self._say(f"[STEP 6/6] Copied {pkg_path.name} -> {dst} (never formatted drive).")
        elif cfg.deliver_mode == "ftp":
            if not cfg.ps4_host or not model_porter.is_private_lan_host(cfg.ps4_host):
                return {"ok": False, "status": "blocked_non_lan", "error": f"Set a valid private LAN PS4 IP (got {cfg.ps4_host!r})."}
            import ftplib as _ftplib
            factory = ftp_factory or _ftplib.FTP
            remote_pkg = "/data/pkg/Garlic-LLM-Custom.pkg"
            remote_part = remote_pkg + ".part"

            def _ks_cb(_chunk: bytes) -> None:
                hit = model_porter.check_dual_killswitch((repo,))
                if hit:
                    raise RuntimeError(hit)

            with factory() as ftp:
                ftp.connect(cfg.ps4_host, int(cfg.ftp_port), timeout=600.0)
                ftp.login("anonymous", "")
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(True)
                try:
                    ftp.mkd("/data/pkg")
                except _ftplib.all_errors:
                    pass
                with pkg_path.open("rb") as fh:
                    ftp.storbinary(f"STOR {remote_part}", fh, blocksize=1024 * 1024, callback=_ks_cb)
                lines: list[str] = []
                ftp.retrlines(f"LIST {remote_part}", lines.append)
                rsz = model_porter._parse_ftp_list_size(lines)
                lsz = pkg_path.stat().st_size
                if rsz != lsz:
                    raise RuntimeError(f"64-bit LIST size mismatch for PKG: remote={rsz}, local={lsz}")
                try:
                    ftp.delete(remote_pkg)
                except _ftplib.error_perm:
                    pass
                ftp.rename(remote_part, remote_pkg)
            delivery["ftp_pkg"] = f"ftp://{cfg.ps4_host}:{cfg.ftp_port}{remote_pkg}"

            sideload_results = []
            for sdir in resolved_sideload_dirs:
                if sdir.is_dir():
                    sideload_results.append(
                        model_porter.upload_model_folder_ftp(
                            sdir,
                            cfg.ps4_host,
                            port=cfg.ftp_port,
                            custom_fork=True,
                            dry_run=False,
                            ftp_factory=factory,
                        )
                    )
            delivery["sideloaded"] = sideload_results
            self._say(f"[STEP 6/6] Uploaded {pkg_path.name} + {len(sideload_results)} side-loaded model(s) via 1-stream FTP.")
        else:
            self._say(f"[STEP 6/6] Build complete (local only): {pkg_path}")

        return {
            "ok": True,
            "dry_run": False,
            "status": "complete",
            "title_id": tid,
            "pkg_path": str(pkg_path),
            "budget": budget,
            "patch": patch_res,
            "delivery": delivery,
        }


def launch_gui(default_repo: str = "") -> int:
    """Launch the dark-mode multi-model Custom Garlic-LLM Studio GUI with auto-model build."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("garlic-queue — PS4 Custom Garlic-LLM (GRLCCST01) Multi-Model Studio")
    root.geometry("980x820")
    root.minsize(840, 680)
    root.configure(background=DARK["bg"])

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=DARK["bg"], foreground=DARK["fg"], fieldbackground=DARK["surface"])
    style.configure("TFrame", background=DARK["bg"])
    style.configure("Card.TFrame", background=DARK["panel"])
    style.configure("TLabel", background=DARK["bg"], foreground=DARK["fg"])
    style.configure("Card.TLabel", background=DARK["panel"], foreground=DARK["fg"])
    style.configure("Muted.TLabel", background=DARK["panel"], foreground=DARK["muted"])
    style.configure("Accent.TButton", background=DARK["accent"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(12, 6))

    repo_var = tk.StringVar(value=default_repo)
    rev_var = tk.StringVar(value="slim_20xx_22xx")
    free_gib_var = tk.StringVar(value="150")
    thin_var = tk.BooleanVar(value=False)
    dual_var = tk.BooleanVar(value=True)
    auto_build_var = tk.BooleanVar(value=True)
    custom_hf_var = tk.StringVar(value="")
    base_27b_var = tk.StringVar(value="")
    host_var = tk.StringVar(value=os.environ.get("PS4_IP", ""))
    deliver_var = tk.StringVar(value="ftp")
    budget_var = tk.StringVar(value="Budget preview ready.")

    embed_vars: dict[str, tk.BooleanVar] = {
        slug: tk.BooleanVar(value=slug in ("qwopus-9b-coder-flash-v2", "garlic-decomp-lifter-9b"))
        for slug in model_porter.CURATED_PS4_PRESETS
    }

    main = ttk.Frame(root, padding=14)
    main.pack(fill=tk.BOTH, expand=True)

    ttk.Label(main, text="PS4 Custom Garlic-LLM (GRLCCST01) — Auto-Model & PKG Studio", font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
    ttk.Label(main, text="Auto-downloads & converts models locally (no Modal) · Blocks stock PSAI* IDs · Isolated /data/garlic_custom/", foreground=DARK["muted"]).pack(anchor="w", pady=(0, 8))

    # Row 1: Repo, Hardware Revision & Base 27B
    c1 = ttk.Frame(main, style="Card.TFrame", padding=10)
    c1.pack(fill=tk.X, pady=(0, 8))
    c1.columnconfigure(1, weight=1)
    ttk.Label(c1, text="garlic-llm-main Dir:", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8))
    ttk.Entry(c1, textvariable=repo_var).grid(row=0, column=1, sticky="ew")
    ttk.Button(c1, text="Browse...", command=lambda: repo_var.set(filedialog.askdirectory() or repo_var.get())).grid(row=0, column=2, padx=(6, 0))

    ttk.Label(c1, text="PS4 Model / Revision:", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
    ttk.Combobox(c1, textvariable=rev_var, values=list(PS4_REVISIONS.keys()), state="readonly").grid(row=1, column=1, sticky="ew", pady=(6, 0))

    ttk.Label(c1, text="PS4 Free HDD (GiB):", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
    ttk.Entry(c1, textvariable=free_gib_var, width=12).grid(row=2, column=1, sticky="w", pady=(6, 0))
    ttk.Label(c1, text="PS4 LAN IP:", style="Card.TLabel").grid(row=2, column=1, sticky="e", padx=(0, 150), pady=(6, 0))
    ttk.Entry(c1, textvariable=host_var, width=18).grid(row=2, column=1, sticky="e", pady=(6, 0))

    ttk.Label(c1, text="Custom HF Repo (opt):", style="Card.TLabel").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
    ttk.Entry(c1, textvariable=custom_hf_var).grid(row=3, column=1, sticky="ew", pady=(6, 0))

    ttk.Label(c1, text="Base 27B .bin (opt):", style="Card.TLabel").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
    ttk.Entry(c1, textvariable=base_27b_var).grid(row=4, column=1, sticky="ew", pady=(6, 0))
    ttk.Button(c1, text="Browse...", command=lambda: base_27b_var.set(filedialog.askopenfilename() or base_27b_var.get())).grid(row=4, column=2, padx=(6, 0), pady=(6, 0))

    # Row 2: Multi-Model Selector + Auto-build toggle
    c2 = ttk.Frame(main, style="Card.TFrame", padding=10)
    c2.pack(fill=tk.X, pady=(0, 8))
    ttk.Label(c2, text="Select Models to Auto-Download, Convert & Embed/Side-Load:", style="Card.TLabel", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
    opt_row = ttk.Frame(c2, style="Card.TFrame")
    opt_row.pack(fill=tk.X, pady=(4, 6))

    def _selected_models() -> list[str]:
        sel = [s for s, v in embed_vars.items() if v.get()]
        extra = custom_hf_var.get().strip()
        if extra and extra not in sel:
            sel.append(extra)
        return sel

    def _refresh_budget() -> None:
        try:
            fg = float(free_gib_var.get() or "150")
        except ValueError:
            fg = 150.0
        selected = _selected_models()
        b = model_porter.plan_ps4_storage_budget(
            [] if thin_var.get() else selected,
            selected if thin_var.get() else [],
            free_gib=fg,
            thin_shell=thin_var.get(),
            include_stock_dual=dual_var.get(),
        )
        badge = "✓ FITS" if b["ok"] else "✖ OVER BUDGET"
        budget_var.set(
            f"{badge} [{b['mode']}] · PKG ~{b['pkg_gib']} GiB · 2x FTP Peak ~{b['ftp_install_peak_gib']} GiB · "
            f"Free after install ~{b['remaining_free_gib']} GiB (~{b['extra_9b_models_capacity']} more 9B models)"
        )

    ttk.Checkbutton(opt_row, text="Auto-download & convert missing models (local PC)", variable=auto_build_var).pack(side=tk.LEFT)
    ttk.Checkbutton(opt_row, text="Option B: --thin-shell (~0.65 GiB)", variable=thin_var, command=_refresh_budget).pack(side=tk.LEFT, padx=(14, 0))
    ttk.Checkbutton(opt_row, text="Include Stock 9B+27B Base", variable=dual_var, command=_refresh_budget).pack(side=tk.LEFT, padx=(14, 0))

    for slug, preset in model_porter.CURATED_PS4_PRESETS.items():
        ttk.Checkbutton(
            c2,
            text=f"{slug} [{preset.engine.upper()}, ~{preset.approx_gib} GiB] — {preset.notes}",
            variable=embed_vars[slug],
            command=_refresh_budget,
        ).pack(anchor="w")

    ttk.Label(c2, textvariable=budget_var, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
    _refresh_budget()

    # Row 3: Actions & Output Log
    log_box = tk.Text(main, height=11, bg=DARK["panel"], fg=DARK["fg"], insertbackground=DARK["fg"], font=("TkFixedFont", 9))

    def _log(msg: str) -> None:
        root.after(0, lambda: (log_box.insert(tk.END, msg + "\n"), log_box.see(tk.END)))

    def _build_models_only() -> None:
        repo_str = repo_var.get().strip()
        if not repo_str:
            messagebox.showwarning("Missing Repo", "Select your local garlic-llm-main directory first.")
            return
        selected = _selected_models()
        if not selected:
            messagebox.showwarning("No Models", "Tick at least one preset or enter a HuggingFace repo first.")
            return

        def _worker() -> None:
            for item in selected:
                _log(f"=== Preparing PS4 model: {item} ===")
                res = model_porter.build_ps4_model_folder(
                    repo_str,
                    item,
                    base_27b_weights=base_27b_var.get().strip() or None,
                    log_fn=_log,
                )
                _log(json.dumps(res, indent=2))

        threading.Thread(target=_worker, daemon=True).start()

    def _download_stock_pkg(variant: str) -> None:
        dest = filedialog.askdirectory(title=f"Choose folder to save official Garlic-LLM {variant.upper()} v1.22 .pkg")
        if not dest:
            return

        def _worker() -> None:
            try:
                res = model_porter.download_stock_garlic_pkg(variant, dest, log_fn=_log)
                _log(json.dumps(res, indent=2))
            except Exception as exc:  # noqa: BLE001
                _log(f"[FAIL] {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def _run(dry_run: bool) -> None:
        if not repo_var.get().strip():
            messagebox.showwarning("Missing Repo", "Select your local garlic-llm-main directory first.")
            return
        selected = _selected_models()
        cfg = CustomPkgBuildConfig(
            repo_dir=repo_var.get().strip(),
            ps4_revision=rev_var.get(),
            ps4_free_gib=float(free_gib_var.get() or "150"),
            thin_shell=thin_var.get(),
            include_stock_dual=dual_var.get(),
            embed_model_dirs=[] if thin_var.get() else selected,
            sideload_model_dirs=selected if thin_var.get() else [],
            auto_build_models=auto_build_var.get(),
            base_27b_weights=base_27b_var.get().strip(),
            ps4_host=host_var.get().strip(),
            deliver_mode=deliver_var.get(),
            dry_run=dry_run,
        )

        def _worker() -> None:
            pipe = Ps4CustomPkgPipeline(log_fn=_log)
            res = pipe.run_pipeline(cfg, skip_health_probe=dry_run)
            _log(json.dumps(res, indent=2))

        threading.Thread(target=_worker, daemon=True).start()

    btn_bar = ttk.Frame(main)
    btn_bar.pack(fill=tk.X, pady=(0, 8))
    ttk.Button(btn_bar, text="Download & Build Selected Models", style="Accent.TButton", command=_build_models_only).pack(side=tk.LEFT)
    ttk.Button(btn_bar, text="Dry-Run Preflight", command=lambda: _run(True)).pack(side=tk.LEFT, padx=(8, 0))
    ttk.Button(btn_bar, text="Build Custom GRLCCST01 .pkg", command=lambda: _run(False)).pack(side=tk.LEFT, padx=(8, 0))
    ttk.Button(btn_bar, text="DL Stock Dual v1.22 .pkg", command=lambda: _download_stock_pkg("dual")).pack(side=tk.RIGHT)
    ttk.Button(btn_bar, text="DL Stock 9B v1.22 .pkg", command=lambda: _download_stock_pkg("9b")).pack(side=tk.RIGHT, padx=(0, 6))
    log_box.pack(fill=tk.BOTH, expand=True)

    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS4 Custom Garlic-LLM Auto-Model & Multi-Model PKG Studio.")
    parser.add_argument("--gui", action="store_true", help="Launch Dark-Mode Tkinter Studio")
    parser.add_argument("--repo", default="", help="Path to local garlic-llm-main checkout")
    parser.add_argument("--revision", default="slim_20xx_22xx", choices=sorted(PS4_REVISIONS))
    parser.add_argument("--free-gib", type=float, default=150.0)
    parser.add_argument("--thin-shell", action="store_true")
    parser.add_argument("--no-auto-build-models", action="store_true", help="Fail instead of auto-downloading/converting missing models")
    parser.add_argument("--download-hf-first", action="store_true", help="Download HF shards locally before converting")
    parser.add_argument("--base-27b", default="", help="Path/URL to built-in bonsai-2.5-27b-t1.bin for 27B variants")
    parser.add_argument("--embed", action="append", default=[])
    parser.add_argument("--sideload", action="append", default=[])
    parser.add_argument("--host", default=os.environ.get("PS4_IP", ""))
    parser.add_argument("--deliver", default="none", choices=("none", "ftp", "exfat_usb"))
    parser.add_argument("--usb-dest", default="")
    parser.add_argument("--execute", action="store_true", help="Execute auto-model build, patch, compile, and delivery")
    args = parser.parse_args(argv)

    if args.gui:
        return launch_gui(args.repo)
    if not args.repo:
        print(json.dumps({"revisions": PS4_REVISIONS, "presets": sorted(model_porter.CURATED_PS4_PRESETS)}, indent=2))
        return 0

    cfg = CustomPkgBuildConfig(
        repo_dir=args.repo,
        ps4_revision=args.revision,
        ps4_free_gib=args.free_gib,
        thin_shell=args.thin_shell,
        embed_model_dirs=args.embed,
        sideload_model_dirs=args.sideload,
        auto_build_models=not args.no_auto_build_models,
        download_hf_first=args.download_hf_first,
        base_27b_weights=args.base_27b,
        ps4_host=args.host,
        deliver_mode=args.deliver,
        usb_dest=args.usb_dest,
        dry_run=not args.execute,
    )
    pipe = Ps4CustomPkgPipeline(log_fn=print)
    res = pipe.run_pipeline(cfg, skip_health_probe=not args.execute)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
