"""Unified Dark-Mode 2-Pane Consoles & Custom Homebrew Studio tab for garlic-queue.

Fixes direct PS4 .pkg delivery & compilation:
- Supports uploading an existing compiled `.pkg` directly over 1-stream GoldHEN FTP (:2121 -> /data/pkg/).
- Invokes `build_chat.py --custom` when a `garlic-llm` repo path is configured (instead of stopping at
  metadata-only staging), locating the compiled `.pkg` under `build/chat/` before Step 4/4 delivery.
- Defaults direct-to-PS4 delivery to GoldHEN FTP `:2121` (with 64-bit LIST verification + atomic `.part`),
  keeping GLK1 `:8083` opt-in for PC-to-PC staging hops.
- Fixes Clear button line-counter reset and clean `status_loop` teardown on widget `<Destroy>`.
"""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Sequence

from . import (
    build_work,
    cod3_oracle_tests,
    config,
    console_deploy,
    console_pages,
    console_use,
    consoles,
    gpu_mem_oracle_tests,
    gui_dialogs,
    logs,
    og_xbox_oracle,
    port_ps4_model,
    ps4_pkg_builder,
)
from .console_pages import (
    CONSOLE_PAGE_MAP,
    CONSOLE_PAGE_SPECS,
    CONSOLE_TARGETS,
    OG_XBOX_LAYOUT,
    PC_LAYOUT,
    PS2_LAYOUT,
    PS3_LAYOUT,
    PS4_LAYOUT,
    X360_LAYOUT,
    ConsolePageSpec,
    get_page_spec,
    normalize_console_id,
)

XELL_FIRST = ("updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux")

STATUS_TEXT = {
    "online": "online and ready",
    "unset": "no address yet",
    "offline": "not answering (oracle app not running, or wrong address)",
    "busy": "online, busy with another program right now (takes turns)",
    "app-closed": "console is on, but oracle app isn't open: start it from the XMB",
    "wrong-key": "refused the key: build and install again",
    "locked": "locked this PC out after wrong keys: wait",
    "rebuild": "runs an older program: build and install again",
    "no-key": "answers, but no key is known here: build/install from this PC",
    "unused": "not used (unticked)",
}

MAX_TERMINAL_LINES = 1500
TRIM_TERMINAL_LINES = 250


def xell_problem(stick: str | Path) -> str | None:
    """Why XeLL wouldn't start the oracle from this stick (a file it prefers is there), or None."""
    try:
        names = {p.name.lower(): p.name for p in Path(stick).iterdir() if p.is_file()}
    except OSError as e:
        return f"The USB stick folder can't be read ({e})."
    found = [names[n] for n in XELL_FIRST if n in names]
    if not found:
        return None
    danger = (
        " updflash.bin would re-flash the console's memory!"
        if "updflash.bin" in [f.lower() for f in found]
        else ""
    )
    return (
        f"The stick has {', '.join(found)} at its top: XeLL starts that instead of the oracle.{danger} "
        "Move it off the stick (or use another stick), then try again."
    )


class ConsoleStudioState:
    """Headless testable state & workflow coordinator backing the 2-pane Consoles Studio."""

    def __init__(self, app_root: Path | None = None) -> None:
        self.app_root = Path(app_root).resolve() if app_root else Path(__file__).resolve().parent.parent
        self.active_console: str = "ps4"
        self.terminal_lines: list[str] = []

    def list_pages(self) -> tuple[ConsolePageSpec, ...]:
        """Return all dedicated per-console page specs in sidebar order."""
        return CONSOLE_PAGE_SPECS

    def get_page_spec(self, cid: str | None = None) -> ConsolePageSpec:
        """Return metadata for `cid` (or the currently active console page)."""
        return get_page_spec(self.active_console if cid is None else cid)

    def select_console(self, cid: str) -> ConsolePageSpec:
        """Switch the active console page, validating and normalizing `cid`."""
        spec = get_page_spec(cid)
        self.active_console = spec.cid
        return spec

    def run_og_xbox_math_check(
        self,
        op: str,
        a: float,
        b: float = 0.0,
        *,
        cw_hex: str = "0x027F",
        log_fn: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Run an Original Xbox (x86-32 / x87) math oracle check and log the result."""
        say = log_fn or self.append_terminal_line
        res = og_xbox_oracle.eval_og_xbox_math(op, a, b, cw_hex=cw_hex)
        say(f"[OK] Original Xbox x87 ({res['op']}, cw={cw_hex}) -> {res['result_hex']} ({res['result_f64']})")
        return res

    def append_terminal_line(self, line: str) -> list[str]:
        self.terminal_lines.append(str(line))
        if len(self.terminal_lines) > MAX_TERMINAL_LINES:
            del self.terminal_lines[:TRIM_TERMINAL_LINES]
        return self.terminal_lines

    def _find_fork_patcher(self, repo_path: Path | None = None) -> Path | None:
        candidates: list[Path] = [
            self.app_root / "tools" / "apply_garlic_custom_fork_v5_2.py",
            self.app_root / "tools" / "apply_garlic_custom_fork.py",
        ]
        if repo_path is not None:
            candidates.extend([
                repo_path / "tools" / "apply_garlic_custom_fork_v5_2.py",
                repo_path.parent / "tools" / "apply_garlic_custom_fork_v5_2.py",
                repo_path.parent / "apply_garlic_custom_fork_v5_2.py",
                repo_path.parent / "apply_garlic_custom_fork.py",
            ])
        for cand in candidates:
            if cand.is_file() and not cand.is_symlink():
                return cand
        return None

    def run_ps4_auto_build_and_ftp(
        self,
        *,
        stage_root: str | Path,
        title_id: str = "GRLCCST01",
        app_title: str = "Garlic LLM Custom Multi-Model",
        ps4_host: str = "",
        ftp_port: int = 2121,
        remote_ftp_path: str = "/data/pkg/Garlic-LLM-Custom.pkg",
        llm_port: int = 8080,
        helper_port: int = 8082,
        builder_bin: str | None = None,
        garlic_llm_repo: str | Path | None = None,
        existing_pkg_path: str | Path | None = None,
        build_mode: str = "dual",
        embed_models: Sequence[str | Path] = (),
        ps4_free_gib: float | None = None,
        work_dir: str | Path | None = None,
        out_dir: str | Path | None = None,
        deliver_ftp: bool = True,
        dry_run_ftp: bool = False,
        use_glk1_encrypted: bool = False,
        secure_port: int = 8083,
        explicit_key: str | bytes | None = None,
        network_oracles: dict[str, str] | None = None,
        log_fn: Callable[[str], None] | None = None,
        runner: Any = None,
        ftp_cls: Any = None,
    ) -> dict[str, Any]:
        """PS4 Custom Garlic-LLM (GRLCCST01) build + direct GoldHEN FTP :2121 (or PC-relay GLK1) delivery."""
        say = log_fn or self.append_terminal_line
        tid = ps4_pkg_builder.validate_title_id(title_id)
        host_clean = (ps4_host or "").strip()

        clean_embed_inputs = [str(m).strip() for m in embed_models if str(m).strip()]
        mode_norm = (build_mode or "dual").strip().lower()
        if ps4_free_gib is not None and not existing_pkg_path:
            budget = port_ps4_model.plan_ps4_storage_budget(
                clean_embed_inputs,
                (),
                free_gib=float(ps4_free_gib),
                thin_shell=(mode_norm in ("thin-shell", "thin_shell")),
                include_stock_dual=(mode_norm == "dual"),
            )
            say(
                f"[BUDGET] ({budget.get('mode')}): PKG ~{budget.get('pkg_gib')} GiB | "
                f"2x FTP Peak ~{budget.get('ftp_install_peak_gib')} GiB | Free after install ~{budget.get('remaining_free_gib')} GiB"
            )
            if not budget.get("ok"):
                say(f"[FAIL] {budget.get('warning', 'PS4 HDD 2x peak budget exceeded.')}")
                return {
                    "ok": False,
                    "status": "budget_exceeded",
                    "budget": budget,
                }

        say(f"[STEP 1/4] Checking current PS4 ({host_clean or 'unset'}:{llm_port}/:{helper_port}) & network oracles...")
        oracle_rep = ps4_pkg_builder.assess_ps4_and_network_oracles(
            ps4_host=host_clean,
            llm_port=llm_port,
            helper_port=helper_port,
            network_oracles=network_oracles or {},
            timeout_seconds=1.2,
        )
        safe_deploy = bool(
            oracle_rep.get("safe_to_upload_or_install", oracle_rep.get("ps4", {}).get("safe_for_ftp_deploy", True))
        )
        if not safe_deploy:
            say(f"[WARN] PS4 contention detected: {'; '.join(oracle_rep.get('warnings', []))}")
            return {
                "ok": False,
                "status": "deferred_ps4_busy",
                "hardware_status": "Not assessed",
                "oracle_report": oracle_rep,
            }

        run_fn = runner or subprocess.run
        eff_work = (
            build_work.resolve_work_dir("ps4", override=work_dir, create=True)
            if (work_dir or os.environ.get("GARLIC_WORK_DIR") or os.environ.get("GARLIC_WORK_DIR_PS4"))
            else Path(stage_root).expanduser().resolve()
        )
        sub_env = build_work.build_subprocess_env(eff_work)
        fork_patch_res: dict[str, Any] | None = None
        fork_build_res: dict[str, Any] | None = None
        staged: dict[str, Any] | None = None
        pkg_candidate: Path | None = None

        # Track A: User directly selected an already-compiled .pkg file to deliver
        if existing_pkg_path and str(existing_pkg_path).strip():
            chosen = Path(existing_pkg_path).expanduser().resolve()
            if not chosen.is_file():
                say(f"[FAIL] Selected .pkg file not found: {chosen}")
                return {"ok": False, "status": "missing_existing_pkg", "oracle_report": oracle_rep}
            say(f"[STEP 2/4] Using prebuilt .pkg directly -> {chosen.name} ({chosen.stat().st_size / (1024**3):.2f} GiB)")
            pkg_candidate = chosen

        # Track B: Build GRLCCST01 from a local garlic-llm checkout via build_chat.py --custom
        elif garlic_llm_repo and Path(garlic_llm_repo).expanduser().is_dir():
            repo_path = Path(garlic_llm_repo).expanduser().resolve()
            patcher = self._find_fork_patcher(repo_path)
            if patcher is not None:
                say(f"[STEP 2/4] Applying idempotent GRLCCST01 fork patcher ({patcher.name}) to {repo_path}...")
                proc = run_fn(
                    [sys.executable, str(patcher), "--execute", str(repo_path)],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=sub_env,
                )
                fork_patch_res = {
                    "returncode": getattr(proc, "returncode", 1),
                    "stdout": str(getattr(proc, "stdout", ""))[-400:],
                    "stderr": str(getattr(proc, "stderr", ""))[-400:],
                }
                if fork_patch_res["returncode"] != 0:
                    say(f"[FAIL] Fork patcher exited with code {fork_patch_res['returncode']}: {fork_patch_res['stderr']}")
                    return {"ok": False, "status": "fork_patch_failed", "fork_patch": fork_patch_res}
            else:
                say("[NOTE] apply_garlic_custom_fork*.py not found under tools/; assuming repo is already patched for GRLCCST01.")

            build_script = repo_path / "build_chat.py"
            if build_script.is_file():
                build_cmd = [sys.executable, str(build_script), "--custom"]
                if mode_norm == "27b":
                    build_cmd.append("--27b")
                elif mode_norm in ("thin-shell", "thin_shell"):
                    build_cmd.append("--thin-shell")
                elif mode_norm == "dual":
                    build_cmd.append("--full")
                resolved_embeds: list[str] = []
                for m in clean_embed_inputs:
                    cand_direct = Path(m).expanduser()
                    cand_repo_model = repo_path / "models" / port_ps4_model.sanitize_slug(m)
                    if cand_direct.exists():
                        resolved_embeds.append(str(cand_direct.resolve()))
                    elif cand_repo_model.is_dir():
                        resolved_embeds.append(str(cand_repo_model.resolve()))
                    elif runner is None and (m in port_ps4_model.CURATED_PS4_PRESETS or ("/" in m and not m.startswith("/"))):
                        say(f"[MODEL] Auto-downloading & converting selected model {m!r} locally...")
                        built = port_ps4_model.build_ps4_model_folder(
                            repo_path,
                            m,
                            work_dir=work_dir,
                            log_fn=say,
                        )
                        if not built.get("ok"):
                            err_m = built.get("error", f"Model build failed for {m}")
                            say(f"[FAIL] {err_m}")
                            return {"ok": False, "status": "model_build_failed", "model": m, "error": err_m, "detail": built}
                        resolved_embeds.append(str(Path(built["model_dir"]).resolve()))
                    else:
                        resolved_embeds.append(m)
                if resolved_embeds:
                    build_cmd.append("--embed-models=" + ",".join(resolved_embeds))

                say(f"[STEP 3/4] Compiling custom {tid} .pkg via {' '.join(build_cmd)} ...")
                bproc = run_fn(
                    build_cmd,
                    cwd=str(repo_path),
                    capture_output=True,
                    text=True,
                    timeout=ps4_pkg_builder.DEFAULT_BUILDER_TIMEOUT_SECONDS,
                    env=sub_env,
                )
                fork_build_res = {
                    "returncode": getattr(bproc, "returncode", 1),
                    "stdout": str(getattr(bproc, "stdout", ""))[-600:],
                    "stderr": str(getattr(bproc, "stderr", ""))[-600:],
                }
                if fork_build_res["returncode"] != 0:
                    say(f"[FAIL] build_chat.py exited with code {fork_build_res['returncode']}: {fork_build_res['stderr'] or fork_build_res['stdout']}")
                    return {
                        "ok": False,
                        "status": "fork_build_failed",
                        "fork_patch": fork_patch_res,
                        "fork_build": fork_build_res,
                    }
                pkg_candidate = ps4_pkg_builder.find_compiled_pkg(
                    search_dirs=[repo_path / "build" / "chat", repo_path / "build", repo_path],
                    verify_cnt_magic=(runner is None),
                )
                if pkg_candidate is not None:
                    say(f"[OK] Compiled .pkg located -> {pkg_candidate}")
            else:
                say(f"[WARN] {build_script} not found; falling back to metadata staging.")

        # Track C: Standalone helper/oracle staging + optional OrbisPkgTool / orbis-pub-cmd
        if pkg_candidate is None:
            say(f"[STEP 2/4] Staging isolated {tid} binary PARAM.SFO + .gp4 + manifest...")
            run_builder = bool(builder_bin and str(builder_bin).strip())
            staged = ps4_pkg_builder.stage_custom_pkg(
                stage_root,
                title_id=tid,
                app_title=app_title,
                llm_port=llm_port,
                helper_port=helper_port,
                include_helper=True,
                run_builder=run_builder,
                builder_bin=builder_bin or None,
                out_dir=out_dir,
                verify_output_pkg=False if runner is not None else True,
                work_dir=work_dir,
                runner=run_fn,
            )
            say(
                f"[OK] Step 3/4 staged {tid} (binary \\x00PSF PARAM.SFO={staged['binary_sfo_present']}) "
                f"-> {staged['gp4_path']}"
            )
            out_path = Path(staged["plan"]["out_pkg_path"])
            if out_path.is_file():
                pkg_candidate = out_path

        delivery_res: dict[str, Any] | None = None
        if deliver_ftp:
            if pkg_candidate is None or not pkg_candidate.is_file():
                say(
                    f"[NOTE] Step 4/4 delivery skipped: no compiled .pkg found yet. "
                    "Either (1) pick an existing compiled .pkg in 'Prebuilt .pkg File', "
                    "(2) set 'garlic-llm Repo' to your cloned garlic-llm directory so build_chat.py --custom compiles it, "
                    "or (3) point 'PKG Builder Bin' to OrbisPkgTool / orbis-pub-cmd for standalone helper packages."
                )
                return {
                    "ok": True,
                    "status": "staged_awaiting_pkg_binary",
                    "staged": staged,
                    "oracle_report": oracle_rep,
                    "fork_patch": fork_patch_res,
                    "fork_build": fork_build_res,
                }

            if not host_clean:
                say("[FAIL] Set PS4 LAN IP before delivering a .pkg.")
                return {"ok": False, "status": "missing_ps4_host", "oracle_report": oracle_rep}

            remote_target = remote_ftp_path.strip() if remote_ftp_path else f"/data/pkg/{pkg_candidate.name}"
            if use_glk1_encrypted:
                say(f"[STEP 4/4] Streaming {pkg_candidate.name} over GLK1 Mutual-Auth AEAD ({host_clean}:{secure_port} — PC relay)...")
                delivery_res = ps4_pkg_builder.deliver_pkg_authenticated_lan(
                    pkg_candidate,
                    host_clean,
                    port=int(secure_port),
                    remote_filename=Path(remote_target).name,
                    explicit_key=explicit_key,
                    dry_run=dry_run_ftp,
                )
            else:
                say(f"[STEP 4/4] Pushing {pkg_candidate.name} via 1-stream GoldHEN FTP ({host_clean}:{ftp_port} -> {remote_target})...")
                ftp_kwargs: dict[str, Any] = {
                    "host": host_clean,
                    "port": int(ftp_port),
                    "remote_path": remote_target,
                    "dry_run": dry_run_ftp,
                }
                if ftp_cls is not None:
                    ftp_kwargs["ftp_factory"] = ftp_cls
                delivery_res = ps4_pkg_builder.deliver_pkg_via_ftp(pkg_candidate, **ftp_kwargs)

            if delivery_res.get("ok"):
                say(f"[OK] Delivery complete -> {delivery_res.get('endpoint') or delivery_res.get('target')}.")
            else:
                say(f"[FAIL] Delivery blocked/failed: {delivery_res.get('error')}")

        return {
            "ok": True if (delivery_res is None or delivery_res.get("ok")) else False,
            "status": "complete",
            "pkg_path": str(pkg_candidate) if pkg_candidate else "",
            "staged": staged,
            "oracle_report": oracle_rep,
            "fork_patch": fork_patch_res,
            "fork_build": fork_build_res,
            "ftp": delivery_res,
            "delivery": delivery_res,
        }


class ConsoleStudioController:
    """OOP headless controller for Consoles Studio (settings mtime-reload, multi-unit management, killswitch & deploy)."""

    def __init__(self, base_settings: Callable[[], Any], settings_file: str | Path) -> None:
        self._base_settings = base_settings
        self.settings_file = Path(settings_file)
        self._cfg_mtime: int | None = None
        self._cfg_consoles: dict[str, Any] | None = None

    def current_settings(self, *, oracle_dir: str = "") -> Any:
        s = replace(self._base_settings(), oracle_dir=oracle_dir)
        s.base_dir = str(self.settings_file.parent)
        try:
            if self.settings_file.is_file():
                mt = self.settings_file.stat().st_mtime_ns
                if mt != self._cfg_mtime:
                    fresh = config.load(str(self.settings_file), environ={})
                    self._cfg_mtime = mt
                    self._cfg_consoles = dict(getattr(fresh, "consoles", None) or {})
                if self._cfg_consoles:
                    merged = dict(getattr(s, "consoles", None) or {})
                    merged.update(self._cfg_consoles)
                    s = replace(s, consoles=merged)
        except Exception:  # noqa: BLE001
            pass
        return s

    def fleet(self, *, oracle_dir: str = "") -> consoles.ConsoleFleet:
        return consoles.ConsoleFleet(self.current_settings(oracle_dir=oracle_dir))

    def add_unit(self, family: str, lan_ip: str, *, port: int = 8080, oracle_dir: str = "") -> tuple[str, str]:
        fam = str(family or "").strip().lower()
        clean_ip = console_deploy.validate_lan_host(lan_ip.strip(), fam)
        existing = {u.id for u in self.fleet(oracle_dir=oracle_dir).units()}
        idx = 2
        while f"{fam}_{idx}" in existing:
            idx += 1
        new_id = f"{fam}_{idx}"
        new_url = f"http://{clean_ip}:{int(port)}"
        block = (
            f"\n[consoles.{new_id}]\n"
            f'type = "{fam}"\n'
            f'label = "{fam.upper()} (#{idx})"\n'
            f'url = "{new_url}"\n'
            f"enabled = true\n"
        )
        with self.settings_file.open("a", encoding="utf-8") as fh:
            fh.write(block)
        self._cfg_mtime = None
        return new_id, new_url

    def toggle_unit_killswitch(self, unit_id: str, *, oracle_dir: str = "") -> tuple[bool, dict[str, Any]]:
        from . import killswitch
        cur = str(unit_id or "ps3").strip().lower()
        s_now = self.current_settings(oracle_dir=oracle_dir)
        st_before = killswitch.console_status(s_now, cur)
        turning_on = not bool(st_before.get("individual"))
        res = killswitch.toggle_console(
            s_now,
            cur,
            enabled=turning_on,
            why=f"Consoles tab per-console toggle ({cur.upper()})",
        )
        return turning_on, res

    def deploy_fleet(
        self,
        family: str,
        local_path: str | Path,
        *,
        username: str | None = None,
        password: str | None = None,
        ftp_profile: str = "",
        dry_run: bool = False,
        trigger_ps3_install: bool = False,
        oracle_dir: str = "",
    ) -> dict[str, Any]:
        s_now = self.current_settings(oracle_dir=oracle_dir)
        return console_deploy.FleetDeployer(
            s_now,
            family,
            username=username,
            password=password,
            ftp_profile=ftp_profile,
        ).deploy(local_path, dry_run=dry_run, trigger_ps3_install=trigger_ps3_install)


def build(
    parent,
    base_settings,
    settings_file,
    colors,
    on_status=None,
    on_servers_moved=None,
    *,
    initial_console: str = "ps4",
    ps4_panels: list[Any] | None = None,
):
    """Build the unified Dark-Mode 2-Pane Consoles & Custom Homebrew Studio tab with dedicated per-console pages."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from types import SimpleNamespace
    from .gui import LIGHT_COLORS, build_panel_tab, open_file, scroll_area, scrolled, status_light

    outer = ttk.Frame(parent, padding=10)
    outer.columnconfigure(1, weight=1)
    outer.rowconfigure(0, weight=1)

    studio = ConsoleStudioState()
    state: dict[str, Any] = {
        "backend": None,
        "log_index": 0,
        "paused": {},
        "secrets": [],
        "watch": {"ps3": True, "x360": True},
        "busy": False,
        "snapshot": None,
        "active_tab_visible": True,
        "log_lines": 0,
    }
    wake = threading.Event()
    stop_event = threading.Event()
    lines: queue.Queue[str] = queue.Queue(maxsize=400)
    statuses: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=32)
    step_buttons: list[Any] = []
    page_lights: dict[str, Any] = {}
    last_statuses: dict[str, dict[str, Any]] = {}
    last_reports: dict[str, str] = {"ps3": "", "x360": ""}
    console_log = logs.console_logger()

    def push_line(msg: str) -> None:
        while lines.full():
            try:
                lines.get_nowait()
            except queue.Empty:
                break
        try:
            lines.put_nowait(str(msg))
        except queue.Full:
            pass

    sidebar = tk.Frame(
        outer,
        background=colors["panel"],
        width=220,
        highlightthickness=1,
        highlightbackground=colors["border"],
        padx=8,
        pady=8,
    )
    sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 10))
    sidebar.grid_propagate(False)
    tk.Label(
        sidebar,
        text="CONSOLES & HOMEBREW",
        background=colors["panel"],
        foreground=colors["muted"],
        font=("TkDefaultFont", 8, "bold"),
    ).pack(anchor="w", padx=4, pady=(2, 8))

    init_cid = normalize_console_id(initial_console)
    active_cid = tk.StringVar(master=outer, value=init_cid)
    sidebar_btns: dict[str, tk.Button] = {}

    right_panes = ttk.PanedWindow(outer, orient="vertical")
    right_panes.grid(row=0, column=1, sticky="nsew")

    top_scroll, workspace = scroll_area(right_panes, colors, padding=8)
    workspace.columnconfigure(0, weight=1)
    right_panes.add(top_scroll, weight=3)

    hdr_row = ttk.Frame(workspace)
    hdr_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    hdr_row.columnconfigure(0, weight=1)
    hdr_var = tk.StringVar(master=outer, value=get_page_spec(init_cid).header)
    ttk.Label(hdr_row, textvariable=hdr_var, style="Title.TLabel").grid(row=0, column=0, sticky="w")
    console_ks_btn = tk.Button(
        hdr_row,
        text="■ Console Killswitch: OFF",
        background="#b91c1c",
        foreground="#ffffff",
        activebackground="#dc2626",
        activeforeground="#ffffff",
        font=("TkDefaultFont", 9, "bold"),
        padx=10,
        pady=3,
        relief="flat",
        cursor="hand2",
    )
    console_ks_btn.grid(row=0, column=1, sticky="e", padx=(8, 0))

    # Multi-unit Fleet Card (pretty bordered control strip for 1+ units of the same console family)
    unit_card = tk.Frame(workspace, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])
    unit_card.grid(row=1, column=0, sticky="ew", pady=(0, 8))
    unit_bar = ttk.Frame(unit_card, padding=(10, 6))
    unit_bar.pack(fill="x")
    ttk.Label(unit_bar, text="Target Unit:", style="Heading.TLabel").pack(side="left")
    active_unit_id = tk.StringVar(master=outer, value=init_cid)
    unit_choice_var = tk.StringVar(master=outer, value=init_cid)
    unit_box = ttk.Combobox(unit_bar, textvariable=unit_choice_var, state="readonly", width=34)
    unit_box.pack(side="left", padx=(6, 8))
    unit_pill_lbl = tk.Label(
        unit_bar,
        text="● [READY]",
        background=colors["bg"],
        foreground=colors["muted"],
        font=("TkFixedFont", 9, "bold"),
        padx=8,
        pady=2,
    )
    unit_pill_lbl.pack(side="left", padx=(0, 8))
    unit_info_var = tk.StringVar(master=outer, value="1 unit")
    ttk.Label(unit_bar, textvariable=unit_info_var, style="Muted.TLabel").pack(side="left", padx=(0, 8))
    add_unit_btn = ttk.Button(unit_bar, text="+ Add Another Unit...")
    add_unit_btn.pack(side="right")
    fleet_deploy_btn = ttk.Button(unit_bar, text="Deploy to All Units...")
    fleet_deploy_btn.pack(side="right", padx=(0, 6))
    unit_choice_map: dict[str, str] = {}

    default_pack_label = next(iter(gpu_mem_oracle_tests.PACK_LABELS.values()))
    default_cod3_label = next(iter(cod3_oracle_tests.PACK_LABELS.values()))
    folder_var = tk.StringVar(master=outer, value=getattr(base_settings(), "oracle_dir", ""))
    use_ps3 = tk.BooleanVar(master=outer, value=True)
    use_360 = tk.BooleanVar(master=outer, value=True)
    # Direct-to-PS4 MUST default to GoldHEN FTP :2121 (PS4 does not run GLK1 :8083 natively)
    use_glk1 = tk.BooleanVar(master=outer, value=False)
    default_global_work = str(build_work.default_work_root(base_settings()))
    fields: dict[str, tk.StringVar] = {}
    for fname, default in (
        ("global_work_dir", default_global_work),
        ("ps4_work_dir", ""),
        ("ps3_work_dir", ""),
        ("x360_work_dir", ""),
        ("ps2_work_dir", ""),
        ("og_xbox_work_dir", ""),
        ("ps3_ip", ""),
        ("port", "8080"),
        ("ftp_user", "anonymous"),
        ("ftp_pass", ""),
        ("x360_ip", ""),
        ("x360_port", "8080"),
        ("x360_usb", ""),
        ("x360_is_e", ""),
        ("x360_ftp_profile", "aurora"),
        ("x360_ftp_user", "xboxftp"),
        ("x360_ftp_pass", "xboxftp"),
        ("ps4_ip", os.environ.get("PS4_IP", "")),
        ("ps4_ftp_port", "2121"),
        ("ps4_glk1_port", "8083"),
        ("ps4_title_id", "GRLCCST01"),
        ("ps4_build_mode", "dual"),
        ("ps4_revision", "slim_20xx_22xx"),
        ("ps4_free_gib", "150"),
        ("ps4_embed_models", ""),
        ("ps4_existing_pkg", ""),
        ("ps4_repo", ""),
        ("ps4_builder_bin", ""),
        ("ps2_usb", ""),
        ("ps2_ip", ""),
        ("og_xbox_ip", ""),
        ("og_xbox_ftp_user", "xbox"),
        ("og_xbox_ftp_pass", "xbox"),
        ("og_xbox_op", "add"),
        ("og_xbox_a", "1.5"),
        ("og_xbox_b", "2.25"),
        ("og_xbox_cw", "0x027F"),
        ("ps3_gpu_pack", default_pack_label),
        ("x360_gpu_pack", default_pack_label),
        ("ps3_cod3_pack", default_cod3_label),
        ("x360_cod3_pack", default_cod3_label),
    ):
        fields[fname] = tk.StringVar(master=outer, value=default)

    studio_ctrl = ConsoleStudioController(base_settings, settings_file)

    def current_settings():
        return studio_ctrl.current_settings(oracle_dir=folder_var.get().strip())

    def cfg_dict() -> dict[str, str]:
        data = {k: v.get().strip() for k, v in fields.items()}
        data["ftp_pass"] = fields["ftp_pass"].get()
        data["ftp_user"] = data["ftp_user"] or "anonymous"
        data["use_ps3"] = "1" if use_ps3.get() else "0"
        data["use_360"] = "1" if use_360.get() else "0"
        return data

    def get_backend():
        if state["backend"] is None:
            try:
                state["backend"] = consoles.builder(current_settings())
            except Exception as exc:  # noqa: BLE001
                push_line(f"[WARN] Console oracle engine unavailable: {exc}")
                return None
            c = state["backend"].cfg
            saved = consoles.builder_saved(current_settings())
            for name in ("ps3_ip", "port", "ftp_user", "ftp_pass", "x360_ip", "x360_port", "x360_usb", "x360_is_e"):
                fields[name].set(c.get(name, "") if saved or name not in ("ps3_ip", "x360_ip") else "")
            use_ps3.set(c.get("use_ps3", "1") != "0")
            use_360.set(c.get("use_360", "1") != "0")
            state["secrets"] = consoles.secrets_in(c)
            state["log_index"] = 0
        return state["backend"]

    def save_backend_cfg():
        b = get_backend()
        if b is not None:
            b.save_cfg(cfg_dict())
            state["secrets"] = consoles.secrets_in(b.cfg)
            wake.set()
        return b

    def run_bg(title: str, fn: Callable[[], None], *, confirm: str | None = None) -> None:
        if confirm and not messagebox.askyesno(title, confirm, parent=outer):
            return
        if state["busy"]:
            push_line("[WARN] Another step is already running; wait for it to finish.")
            return
        push_line(f"--- {title} ---")

        def _worker() -> None:
            state["busy"] = True
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                push_line(f"[FAIL] {type(exc).__name__}: {logs.mask(exc)}")
            finally:
                state["busy"] = False

        threading.Thread(target=_worker, daemon=True, name="garlic-console-worker").start()

    deck_holder = ttk.Frame(workspace)
    deck_holder.grid(row=2, column=0, sticky="ew")
    deck_holder.columnconfigure(0, weight=1)

    def make_card(parent_w, title: str) -> ttk.Frame:
        box = tk.Frame(
            parent_w,
            background=colors["panel"],
            highlightthickness=1,
            highlightbackground=colors["border"],
            padx=12,
            pady=10,
        )
        box.pack(fill="x", pady=(0, 8))
        tk.Label(
            box,
            text=title,
            background=colors["panel"],
            foreground=colors["fg"],
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))
        inner = ttk.Frame(box)
        inner.pack(fill="x")
        inner.columnconfigure(1, weight=1)
        return inner

    def _add_row(parent_f, r: int, label: str, var: tk.StringVar, *, secret: bool = False, browse: str | None = None):
        ttk.Label(parent_f, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=3)
        entry = ttk.Entry(parent_f, textvariable=var, show="•" if secret else "")
        entry.grid(row=r, column=1, sticky="ew", pady=3)
        if browse == "dir":
            ttk.Button(
                parent_f,
                text="Browse...",
                command=lambda v=var: v.set(filedialog.askdirectory(parent=outer) or v.get()),
            ).grid(row=r, column=2, padx=(6, 0), pady=3)
        elif browse == "file":
            ttk.Button(
                parent_f,
                text="Browse...",
                command=lambda v=var: v.set(filedialog.askopenfilename(parent=outer) or v.get()),
            ).grid(row=r, column=2, padx=(6, 0), pady=3)
        elif browse == "pkg":
            ttk.Button(
                parent_f,
                text="Browse...",
                command=lambda v=var: v.set(
                    filedialog.askopenfilename(
                        parent=outer,
                        filetypes=[("PS4 Package", "*.pkg"), ("All files", "*.*")],
                    )
                    or v.get()
                ),
            ).grid(row=r, column=2, padx=(6, 0), pady=3)
        return entry

    def _resolve_console_work_dir(cid: str, *, subdir: str = "") -> Path:
        key = f"{cid}_work_dir"
        override_val = fields[key].get().strip() if key in fields else ""
        global_val = fields["global_work_dir"].get().strip()
        return build_work.resolve_work_dir(
            cid,
            override=override_val or None,
            global_work_dir=global_val or None,
            settings=current_settings(),
            subdir=subdir,
            create=True,
        )

    def _run_ps4_one_click(deliver_ftp: bool) -> None:
        ps4_ip = fields["ps4_ip"].get().strip()
        tid = fields["ps4_title_id"].get().strip() or "GRLCCST01"
        ftp_port = int(fields["ps4_ftp_port"].get().strip() or "2121")
        glk1_port = int(fields["ps4_glk1_port"].get().strip() or "8083")
        enc = bool(use_glk1.get())
        existing_pkg = fields["ps4_existing_pkg"].get().strip() or None
        build_mode = fields["ps4_build_mode"].get().strip() or "dual"
        embed_models = [s.strip() for s in fields["ps4_embed_models"].get().split(",") if s.strip()]
        try:
            ps4_free_gib = float(fields["ps4_free_gib"].get().strip() or "150")
        except ValueError:
            ps4_free_gib = 150.0
        remote_name = Path(existing_pkg).name if existing_pkg else "Garlic-LLM-Custom.pkg"
        remote_ftp = f"/data/pkg/{remote_name}"
        try:
            ps4_work = _resolve_console_work_dir("ps4")
        except ValueError as exc:
            push_line(f"[FAIL] Invalid PS4 work/temp directory: {exc}")
            return
        stage_root = ps4_work / "stage"
        suite_oracles = _collect_network_oracles()
        target_str = (
            f"glk1://{ps4_ip}:{glk1_port}/{remote_name} (PC-to-PC GLK1 AEAD Relay)"
            if enc
            else f"ftp://{ps4_ip}:{ftp_port}{remote_ftp} (1-stream GoldHEN FTP)"
        )
        confirm_msg = (
            f"Deliver PS4 package ({tid}, mode={build_mode}) via:\n{target_str}\n\n"
            "Make sure GoldHEN FTP Server (:2121) is enabled, PS4 has >= 2x free HDD space, "
            "and is NOT actively running an LLM prompt."
            if deliver_ftp
            else None
        )
        def _ps4_work() -> None:
            res = studio.run_ps4_auto_build_and_ftp(
                stage_root=stage_root,
                title_id=tid,
                ps4_host=ps4_ip,
                ftp_port=ftp_port,
                remote_ftp_path=remote_ftp,
                secure_port=glk1_port,
                use_glk1_encrypted=enc,
                existing_pkg_path=existing_pkg,
                build_mode=build_mode,
                embed_models=embed_models,
                ps4_free_gib=ps4_free_gib,
                work_dir=ps4_work,
                builder_bin=fields["ps4_builder_bin"].get().strip() or None,
                garlic_llm_repo=fields["ps4_repo"].get().strip() or None,
                deliver_ftp=deliver_ftp,
                network_oracles=suite_oracles,
                log_fn=push_line,
            )
            pkg_out = (res or {}).get("pkg_path")
            if pkg_out and Path(pkg_out).exists():
                try:
                    done_p = build_work.promote_to_done(pkg_out, "ps4", settings=current_settings())
                    push_line(f"[DONE] Saved permanent PS4 build -> {done_p}")
                except OSError as exc:
                    push_line(f"[WARN] Could not copy finished .pkg to done/ps4: {exc}")

        run_bg(
            "PS4 Custom Garlic-LLM Build & Delivery" if deliver_ftp else "PS4 Custom Garlic-LLM Stage / Build",
            _ps4_work,
            confirm=confirm_msg,
        )

    def _cleanup_ps4_remote_pkg() -> None:
        ps4_ip = fields["ps4_ip"].get().strip()
        ftp_port = int(fields["ps4_ftp_port"].get().strip() or "2121")
        existing_pkg = fields["ps4_existing_pkg"].get().strip()
        remote_name = Path(existing_pkg).name if existing_pkg else "Garlic-LLM-Custom.pkg"
        remote_ftp = f"/data/pkg/{remote_name}"
        if not ps4_ip:
            push_line("[FAIL] Enter PS4 LAN IP first.")
            return
        run_bg(
            "Cleanup Staged PS4 .pkg",
            lambda: push_line(
                f"[OK] Deleted staged PKG: {ps4_pkg_builder.cleanup_remote_pkg_via_ftp(ps4_ip, remote_ftp, port=ftp_port)}"
            ),
            confirm=f"Delete {remote_ftp} from {ps4_ip}:{ftp_port} to reclaim HDD space?",
        )

    def _open_ps4_pkg_window() -> None:
        from . import ps4_pkg_creator_gui
        win = tk.Toplevel(outer)
        try:
            stage_dir = _resolve_console_work_dir("ps4", subdir="stage")
        except ValueError:
            stage_dir = None
        ps4_pkg_creator_gui.Ps4PkgCreatorGui(win, default_stage_root=stage_dir)

    def _open_ps4_custom_studio() -> None:
        studio_script = Path(__file__).resolve().parent / "ps4_custom_pkg_studio.py"
        if not studio_script.is_file():
            push_line(f"[WARN] Custom Multi-Model Studio script not found: {studio_script}")
            return
        try:
            ps4_work = _resolve_console_work_dir("ps4")
            subprocess.Popen([sys.executable, str(studio_script)], env=build_work.build_subprocess_env(ps4_work))
            push_line(f"[OK] Launched PS4 Custom Multi-Model Studio (work dir: {ps4_work}).")
        except (OSError, ValueError) as exc:
            push_line(f"[FAIL] Could not launch PS4 Custom Multi-Model Studio: {exc}")

    def _ps3_one_click(install: bool) -> None:
        def _work() -> None:
            ps3_tmp = _resolve_console_work_dir("ps3", subdir="tmp")
            prev_tmp = os.environ.get("GARLIC_ORACLE_TMPDIR")
            os.environ["GARLIC_ORACLE_TMPDIR"] = str(ps3_tmp)
            try:
                b = save_backend_cfg()
                if not b:
                    return
                data = cfg_dict()
                if not consoles.prepare_runtime(current_settings(), push_line):
                    return
                if not b.get_state()["toolchain"].startswith("Ready"):
                    push_line(f"Step 1/3: downloading PS3 tools (temp: {ps3_tmp})...")
                    b.action_setup(data)
                    while b.busy:
                        time.sleep(0.4)
                push_line(f"Step 2/3: building PS3 oracle .pkg (temp: {ps3_tmp})...")
                b.action_build(data)
                while b.busy:
                    time.sleep(0.4)
                if install:
                    push_line("Step 3/3: uploading & installing on PS3 via webMAN MOD...")
                    b.action_deploy(data)
                    while b.busy:
                        time.sleep(0.4)
                push_line("[OK] PS3 step finished.")
            finally:
                if prev_tmp is None:
                    os.environ.pop("GARLIC_ORACLE_TMPDIR", None)
                else:
                    os.environ["GARLIC_ORACLE_TMPDIR"] = prev_tmp

        run_bg(
            "Make PS3 Oracle & Install" if install else "Only Build PS3 .pkg",
            _work,
            confirm=(f"Build and send PS3 oracle to {fields['ps3_ip'].get().strip() or '(no IP)'}?" if install else None),
        )

    def _x360_one_click(*, stage_only: bool = False) -> None:
        stick = fields["x360_usb"].get().strip()
        if stick and not stage_only:
            prob = xell_problem(stick)
            if prob:
                push_line(f"[FAIL] {prob}")
                return

        def _work() -> None:
            x360_tmp = _resolve_console_work_dir("x360", subdir="tmp")
            prev_tmp = os.environ.get("GARLIC_ORACLE_TMPDIR")
            os.environ["GARLIC_ORACLE_TMPDIR"] = str(x360_tmp)
            try:
                b = save_backend_cfg()
                if not b:
                    return
                data = cfg_dict()
                if not consoles.prepare_runtime(current_settings(), push_line):
                    return
                if b.get_state()["x360_toolchain"] != "Ready":
                    push_line(f"Step 1/3: building Xbox 360 libxenon toolchain (temp: {x360_tmp})...")
                    b.action_x360_toolchain(data)
                    while b.busy:
                        time.sleep(0.4)
                push_line(f"Step 2/3: building xenon_oracle.elf32 (temp: {x360_tmp})...")
                b.action_x360_build(data)
                while b.busy:
                    time.sleep(0.4)
                staged_dir = None
                if hasattr(b, "x360_stick_folder"):
                    staged_dir = b.x360_stick_folder(data)
                    push_line(f"[OK] Xbox 360 files built in temp & staged: {staged_dir}")
                    if staged_dir and Path(staged_dir).exists():
                        try:
                            done_dir = build_work.promote_to_done(staged_dir, "x360", settings=current_settings())
                            push_line(f"[DONE] Permanent Xbox 360 build saved -> {done_dir}")
                        except OSError as exc:
                            push_line(f"[WARN] Could not copy finished 360 build to done/x360: {exc}")
                if not stage_only and stick:
                    push_line(f"Step 3/3: copying xenon.elf to {stick}...")
                    try:
                        b.action_x360_deploy(data)
                        push_line("[OK] Xbox 360 xenon.elf ready on USB.")
                    except RuntimeError as exc:
                        if "switched off" in str(exc).lower():
                            push_line(
                                f"[NOTE] Direct USB write is switched off in this version ({exc}). "
                                + (f"Copy {staged_dir} contents to {stick} with your file manager." if staged_dir else "")
                            )
                        else:
                            raise
                elif not stick and not stage_only:
                    push_line("[NOTE] No USB folder selected; built & staged locally on this PC.")
            finally:
                if prev_tmp is None:
                    os.environ.pop("GARLIC_ORACLE_TMPDIR", None)
                else:
                    os.environ["GARLIC_ORACLE_TMPDIR"] = prev_tmp

        confirm_msg = (
            f"Build Xbox 360 oracle and copy/stage for {stick}?"
            if (stick and not stage_only)
            else None
        )
        run_bg(
            "Build Xbox 360 Oracle (Local Stage)" if (stage_only or not stick) else "Build Xbox 360 Oracle & Stage USB",
            _work,
            confirm=confirm_msg,
        )

    def _collect_network_oracles() -> dict[str, str]:
        out = {
            str(k): str(v.get("url") or "").strip()
            for k, v in (consoles.consoles(current_settings()) or {}).items()
            if str((v or {}).get("url") or "").strip()
        }
        for k, pk in (("ps3", "port"), ("x360", "x360_port")):
            if fields[f"{k}_ip"].get().strip():
                out[k] = f"http://{fields[f'{k}_ip'].get().strip()}:{fields[pk].get().strip() or '8080'}"
        return out

    def _register_page_light(which: str, widget: Any) -> None:
        page_lights[which] = widget
        cached = last_statuses.get(which)
        if cached is not None:
            text = STATUS_TEXT.get(cached.get("state"), consoles.light(cached.get("state"))[1])
            widget.show(cached.get("state"), text)

    page_ctx = SimpleNamespace(
        tk=tk,
        ttk=ttk,
        filedialog=filedialog,
        messagebox=messagebox,
        colors=colors,
        outer=outer,
        deck_holder=deck_holder,
        fields=fields,
        folder_var=folder_var,
        use_ps3=use_ps3,
        use_360=use_360,
        use_glk1=use_glk1,
        step_buttons=step_buttons,
        last_reports=last_reports,
        status_light=status_light,
        register_page_light=_register_page_light,
        make_card=make_card,
        add_row=_add_row,
        push_line=push_line,
        run_bg=run_bg,
        current_settings=current_settings,
        cfg_dict=cfg_dict,
        get_backend=get_backend,
        save_backend_cfg=save_backend_cfg,
        collect_network_oracles=_collect_network_oracles,
        run_ps4_one_click=_run_ps4_one_click,
        cleanup_ps4_remote_pkg=_cleanup_ps4_remote_pkg,
        open_ps4_pkg_window=_open_ps4_pkg_window,
        open_ps4_custom_studio=_open_ps4_custom_studio,
        resolve_work_dir=_resolve_console_work_dir,
        resolve_done_dir=lambda cid: build_work.resolve_done_dir(cid, settings=current_settings(), create=True),
        open_done_dir=lambda cid: open_file(build_work.resolve_done_dir(cid, settings=current_settings(), create=True)),
        ps4_panels=list(ps4_panels or ()),
        build_panel_tab=build_panel_tab,
        ps3_one_click=_ps3_one_click,
        x360_one_click=_x360_one_click,
        active_unit_id=lambda: active_unit_id.get().strip().lower(),
    )

    last_ks_btn_sig: list[Any] = [None]

    def _refresh_console_ks_btn(cid: str | None = None, *, force: bool = False) -> None:
        from . import killswitch
        cur = str(cid or active_unit_id.get() or active_cid.get() or "ps3").strip().lower()
        try:
            st = killswitch.console_status(current_settings(), cur)
        except Exception:  # noqa: BLE001
            st = {"engaged": False, "individual": False, "global_engaged": False}
        cached_st = (last_statuses.get(cur) or {}).get("state") or "checking"
        sig = (cur, bool(st.get("individual")), bool(st.get("global_engaged")), cached_st)
        if not force and sig == last_ks_btn_sig[0]:
            return
        last_ks_btn_sig[0] = sig
        if st.get("individual"):
            console_ks_btn.configure(
                text=f"▶ {cur.upper()} Killswitch: ON (Resume)",
                background="#15803d",
                activebackground="#16a34a",
            )
            unit_pill_lbl.configure(text="■ [KILL] Halted", foreground="#ef4444")
            unit_card.configure(highlightbackground="#ef4444")
        elif st.get("global_engaged"):
            console_ks_btn.configure(
                text=f"■ {cur.upper()} (Global Killswitch ON)",
                background="#7f1d1d",
                activebackground="#991b1b",
            )
            unit_pill_lbl.configure(text="■ [GLOBAL KILL]", foreground="#ef4444")
            unit_card.configure(highlightbackground="#ef4444")
        else:
            console_ks_btn.configure(
                text=f"■ {cur.upper()} Killswitch: OFF",
                background="#b91c1c",
                activebackground="#dc2626",
            )
            cached_st = (last_statuses.get(cur) or {}).get("state") or "checking"
            if cached_st in ("online", "busy"):
                unit_pill_lbl.configure(text="● [ON] Online", foreground="#22c55e")
                unit_card.configure(highlightbackground="#22c55e")
            elif cached_st in ("offline", "app-closed"):
                unit_pill_lbl.configure(text="✕ [OFF] Offline", foreground="#f59e0b")
                unit_card.configure(highlightbackground=colors["border"])
            else:
                unit_pill_lbl.configure(text="● [ARMED]", foreground=colors["muted"])
                unit_card.configure(highlightbackground=colors["border"])

    def _toggle_active_console_ks() -> None:
        cur = str(active_unit_id.get() or active_cid.get() or "ps3").strip().lower()
        try:
            turning_on, res = studio_ctrl.toggle_unit_killswitch(cur, oracle_dir=folder_var.get().strip())
            if turning_on:
                ab = int(res.get("aborted_transfers") or 0)
                push_line(
                    f"[WARN] {cur.upper()} Killswitch ON (persistent) — aborted {ab} transfer(s), RAM released."
                )
            else:
                push_line(f"[OK] {cur.upper()} Killswitch OFF — console resumed.")
        except Exception as exc:  # noqa: BLE001
            push_line(f"[FAIL] Could not toggle {cur.upper()} killswitch: {exc}")
        _refresh_console_ks_btn(cur, force=True)
        wake.set()

    console_ks_btn.configure(command=_toggle_active_console_ks)

    _FAMILY_IP_FIELD = {"ps3": "ps3_ip", "x360": "x360_ip", "ps4": "ps4_ip", "ps2": "ps2_ip", "xbox": "og_xbox_ip"}
    _FAMILY_PORT_FIELD = {"ps3": "port", "x360": "x360_port"}

    def _populate_unit_selector(family: str) -> None:
        s_now = current_settings()
        fl = consoles.ConsoleFleet(s_now)
        units = fl.by_family(family)
        unit_choice_map.clear()
        labels: list[str] = []
        if not units:
            lbl = f"{family} (default)"
            unit_choice_map[lbl] = family
            labels.append(lbl)
        else:
            for u in units:
                ep = f"{u.host}:{u.port}" if u.host else "no IP yet"
                lbl = f"{u.id} — {u.label} ({ep})"
                unit_choice_map[lbl] = u.id
                labels.append(lbl)
        unit_box.configure(values=labels)
        cur_uid = active_unit_id.get().strip().lower()
        picked_lbl = next((l for l, uid in unit_choice_map.items() if uid == cur_uid), labels[0])
        unit_choice_var.set(picked_lbl)
        active_unit_id.set(unit_choice_map[picked_lbl])
        unit_info_var.set(f"{len(labels)} unit(s) in {family.upper()} fleet")
        fleet_deploy_btn.configure(text=f"Deploy to All {family.upper()}s ({len(labels)})...")
        fleet_deploy_btn.state(["!disabled"] if len(labels) >= 2 else ["disabled"])

    def _on_fleet_deploy() -> None:
        from . import killswitch
        fam = active_cid.get().strip().lower()
        s_now = current_settings()
        if killswitch.is_engaged(s_now):
            messagebox.showwarning("Killswitch ON", "Global Master Killswitch is ON — resume it before fleet deploy.", parent=outer)
            return
        picked = filedialog.askopenfilename(
            title=f"Pick artifact to deploy to all armed {fam.upper()} units",
            filetypes=[("Console Homebrew / Oracle", "*.pkg *.xex *.elf *.elf32 *.xbe *.nro *.wuhb *.bin"), ("All files", "*.*")],
            parent=outer,
        )
        if not picked:
            return
        fl = consoles.ConsoleFleet(s_now)
        units = fl.by_family(fam, enabled_only=True)
        armed = [u.id for u in units if u.host and not killswitch.is_console_engaged(s_now, u.id)]
        halted = [u.id for u in units if killswitch.is_console_engaged(s_now, u.id)]
        if not armed:
            messagebox.showwarning("No Armed Units", f"No armed {fam.upper()} units with a LAN IP to deploy to (halted: {', '.join(halted) or 'none'}).", parent=outer)
            return
        note = f"Deploy {Path(picked).name} to {len(armed)} armed {fam.upper()} unit(s): {', '.join(armed)}?"
        if halted:
            note += f"\n(Halted units skipped automatically: {', '.join(halted)})"
        if not messagebox.askyesno(f"Deploy to All {fam.upper()} Units", note, parent=outer):
            return
        ftp_prof = fields["x360_ftp_profile"].get().strip() if fam == "x360" else ""
        ftp_user = fields["x360_ftp_user"].get().strip() if fam == "x360" else (fields["ftp_user"].get().strip() if fam == "ps3" else "")
        ftp_pass = fields["x360_ftp_pass"].get() if fam == "x360" else (fields["ftp_pass"].get() if fam == "ps3" else "")

        def _work() -> None:
            res = studio_ctrl.deploy_fleet(
                fam,
                picked,
                username=ftp_user or None,
                password=ftp_pass or None,
                ftp_profile=ftp_prof,
                dry_run=False,
                trigger_ps3_install=(fam == "ps3" and picked.lower().endswith(".pkg")),
                oracle_dir=folder_var.get().strip(),
            )
            push_line(f"[OK] Fleet deploy ({fam.upper()}): {res['deployed']}/{res['total']} deployed, {res['skipped']} skipped.")
            for uid, r in res["results"].items():
                if r.get("ok"):
                    push_line(f"  [OK] {uid}: {r.get('message', 'deployed')}")
                elif r.get("skipped"):
                    push_line(f"  [WARN] {uid}: skipped ({r.get('reason')})")
                else:
                    push_line(f"  [FAIL] {uid}: {r.get('error')}")

        run_bg(f"Fleet Deploy ({fam.upper()})", _work)

    fleet_deploy_btn.configure(command=_on_fleet_deploy)

    def _on_unit_selected(_event: Any = None) -> None:
        uid = unit_choice_map.get(unit_choice_var.get(), active_cid.get())
        active_unit_id.set(uid)
        s_now = current_settings()
        u = consoles.ConsoleFleet(s_now).get(uid)
        fam = active_cid.get().strip().lower()
        if u is not None:
            ip_key = _FAMILY_IP_FIELD.get(fam)
            if ip_key and ip_key in fields and u.host:
                fields[ip_key].set(u.host)
            port_key = _FAMILY_PORT_FIELD.get(fam)
            if port_key and port_key in fields and u.port:
                fields[port_key].set(str(u.port))
            push_line(f"[OK] Switched target unit to {u.id} ({u.label} @ {u.url or 'unset'}).")
        _refresh_console_ks_btn(uid, force=True)
        wake.set()

    def _on_add_another_unit() -> None:
        from tkinter import simpledialog
        fam = active_cid.get().strip().lower()
        s_now = current_settings()
        existing = {u.id for u in consoles.ConsoleFleet(s_now).units()}
        idx = 2
        while f"{fam}_{idx}" in existing:
            idx += 1
        new_id = f"{fam}_{idx}"
        ip_in = simpledialog.askstring(
            f"Add Another {fam.upper()} Unit",
            f"Enter LAN IPv4 for {new_id} (e.g. 192.168.1.51):",
            parent=outer,
        )
        if not ip_in or not ip_in.strip():
            return
        try:
            new_id, new_url = studio_ctrl.add_unit(fam, ip_in.strip(), oracle_dir=folder_var.get().strip())
            push_line(f"[OK] Added {new_id} ({new_url}) to {Path(settings_file).name}.")
        except ValueError as exc:
            messagebox.showerror("Invalid LAN IP", str(exc), parent=outer)
            return
        except OSError as exc:
            push_line(f"[FAIL] Could not save {fam} unit: {exc}")
            return
        active_unit_id.set(new_id)
        _populate_unit_selector(fam)
        _on_unit_selected()

    unit_box.bind("<<ComboboxSelected>>", _on_unit_selected)
    add_unit_btn.configure(command=_on_add_another_unit)

    def render_console_page(cid: str) -> None:
        spec = studio.select_console(cid)
        active_cid.set(spec.cid)
        active_unit_id.set(spec.cid)
        hdr_var.set(spec.header)
        _populate_unit_selector(spec.cid)
        _refresh_console_ks_btn(active_unit_id.get(), force=True)
        for k, btn in sidebar_btns.items():
            btn.configure(
                background=colors["accent"] if k == spec.cid else colors["panel"],
                foreground="#ffffff" if k == spec.cid else colors["fg"],
            )
        for child in deck_holder.winfo_children():
            child.destroy()
        step_buttons.clear()
        page_lights.clear()
        console_pages.build_console_page(spec.cid, page_ctx)

    for cid, label, sub in CONSOLE_TARGETS:
        btn = tk.Button(
            sidebar,
            text=f"{label}\n{sub}",
            anchor="w",
            justify="left",
            background=colors["panel"],
            foreground=colors["fg"],
            activebackground=colors["select"],
            activeforeground="#ffffff",
            relief="flat",
            padx=8,
            pady=6,
            font=("TkDefaultFont", 9),
            command=lambda c=cid: render_console_page(c),
        )
        btn.pack(fill="x", pady=2)
        sidebar_btns[cid] = btn

    term_frame = ttk.Frame(right_panes)
    term_hdr = ttk.Frame(term_frame)
    term_hdr.pack(fill="x", pady=(4, 2))
    ttk.Label(term_hdr, text="Console Studio Terminal (bounded log)", style="Heading.TLabel").pack(side="left")
    term_box, log = scrolled(
        term_frame,
        lambda p: tk.Text(
            p,
            height=3,
            wrap="word",
            relief="flat",
            background=colors["panel"],
            foreground=colors["fg"],
            insertbackground=colors["fg"],
            font=("TkFixedFont", 9),
            padx=8,
            pady=6,
        ),
    )
    term_box.pack(fill="both", expand=True)
    right_panes.add(term_frame, weight=1)

    # Keep the log compact: about 18% of the pane (clamped 80-170 px) and rescale with the window,
    # until the user drags the divider themselves, after which their choice is kept.
    sash_state = {"user": False, "auto": False}

    def _fit_log_pane(_event: Any = None) -> None:
        if sash_state["user"]:
            return
        try:
            total = right_panes.winfo_height()
            if total < 200:
                return
            log_px = max(80, min(170, int(total * 0.18)))
            sash_state["auto"] = True
            right_panes.sashpos(0, total - log_px)
        except Exception:  # noqa: BLE001
            pass
        finally:
            sash_state["auto"] = False

    def _sash_dragged(_event: Any = None) -> None:
        sash_state["user"] = True

    right_panes.bind("<Configure>", _fit_log_pane, add="+")
    right_panes.bind("<B1-Motion>", _sash_dragged, add="+")
    for tag, col in (("pass", LIGHT_COLORS["ok"]), ("fail", LIGHT_COLORS["bad"]), ("warn", LIGHT_COLORS["warn"])):
        log.tag_configure(tag, foreground=col)

    def _clear_log() -> None:
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.configure(state="disabled")
        state["log_lines"] = 0

    ttk.Button(term_hdr, text="Clear", command=_clear_log).pack(side="right")

    def show(line: str) -> None:
        clean = str(line)
        for sec in state["secrets"]:
            if sec:
                clean = clean.replace(sec, "***")
        clean = logs.mask(clean)
        console_log.info(clean)
        upper = clean.upper()
        tag = (
            "fail" if any(w in upper for w in ("[FAIL", "[ERROR", "FAILED")) else
            "warn" if any(w in upper for w in ("[WARN", "NOTE:")) else
            "pass" if any(w in upper for w in ("[OK", "[PASS", "[DONE")) else ""
        )
        log.configure(state="normal")
        log.insert("end", clean + "\n", tag)
        state["log_lines"] += 1
        if state["log_lines"] > MAX_TERMINAL_LINES:
            log.delete("1.0", f"{TRIM_TERMINAL_LINES + 1}.0")
            state["log_lines"] = max(0, state["log_lines"] - TRIM_TERMINAL_LINES)
        log.see("end")
        log.configure(state="disabled")

    def status_loop() -> None:
        from . import killswitch
        first_pass = True
        was_killed = False
        while not stop_event.is_set():
            snap = state["snapshot"]
            if snap is not None:
                s_now, watch = snap
                if killswitch.is_engaged(s_now):
                    if not was_killed or first_pass:
                        was_killed = True
                        first_pass = False
                        for which in ("ps3", "x360"):
                            try:
                                statuses.put_nowait((which, {"state": "kill"}))
                            except queue.Full:
                                pass
                    wake.wait(10.0)
                    wake.clear()
                    continue
                was_killed = False
            if snap is not None and (first_pass or state["active_tab_visible"]):
                first_pass = False
                s_now, watch = snap
                probe_ids = list(dict.fromkeys(
                    ["ps3", "x360", *[u.id for u in consoles.ConsoleFleet(s_now).units(enabled_only=True) if u.url]]
                ))
                for which in probe_ids:
                    if stop_event.is_set():
                        break
                    if killswitch.is_console_engaged(s_now, which):
                        st = {"state": "kill"}
                    elif which in watch and not watch.get(which):
                        st = {"state": "unused"}
                    else:
                        try:
                            st = consoles.console_status(s_now, which)
                        except Exception:  # noqa: BLE001
                            st = {"state": "offline"}
                    while statuses.full():
                        try:
                            statuses.get_nowait()
                        except queue.Empty:
                            break
                    try:
                        statuses.put_nowait((which, st))
                    except queue.Full:
                        pass
            wake.wait(10.0)
            wake.clear()

    def _on_destroy(_event: Any = None) -> None:
        stop_event.set()
        wake.set()

    outer.bind("<Destroy>", _on_destroy, add="+")

    def poll() -> None:
        try:
            if stop_event.is_set() or not outer.winfo_exists():
                return
            state["active_tab_visible"] = bool(outer.winfo_ismapped())
            state["snapshot"] = (current_settings(), {"ps3": use_ps3.get(), "x360": use_360.get()})
            if state["active_tab_visible"]:
                _refresh_console_ks_btn()
        except Exception:  # noqa: BLE001
            return
        while True:
            try:
                show(lines.get_nowait())
            except queue.Empty:
                break
        while True:
            try:
                which, st = statuses.get_nowait()
            except queue.Empty:
                break
            last_statuses[which] = st
            text = STATUS_TEXT.get(st.get("state"), consoles.light(st.get("state"))[1])
            if which in page_lights:
                try:
                    page_lights[which].show(st.get("state"), text)
                except Exception:  # noqa: BLE001
                    pass
            if on_status:
                try:
                    on_status(which, st)
                except Exception:  # noqa: BLE001
                    pass
        for b in step_buttons:
            try:
                b.state(["disabled"] if state["busy"] else ["!disabled"])
            except Exception:  # noqa: BLE001
                pass
        outer.after(350, poll)

    outer.select_console = render_console_page  # type: ignore[attr-defined]
    outer.active_console = lambda: active_cid.get()  # type: ignore[attr-defined]
    render_console_page(init_cid)
    threading.Thread(target=status_loop, daemon=True, name="garlic-console-status").start()
    poll()
    return outer
