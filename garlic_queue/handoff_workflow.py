"""Offline automatic workflows & handoff auto-job coordinator (generic + optional sibling workspace workflows)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config, consoles, killswitch
from .queue import JobStore, lock_age, stale_after

_STATUS_CACHE: dict[str, tuple[float, str]] = {}
killswitch.register_memory_releaser(_STATUS_CACHE.clear)
_STATUS_TTL_SECONDS = 20.0
_WORKFLOW_ACTION_LOCK_TTL = 15.0


@dataclass(frozen=True)
class WorkflowEntry:
    id: str
    title: str
    kind: str  # custom | decomp_pipeline | memport | local_offload | oracle_feed
    state: str  # running | paused | idle | stopped | kill | unavailable
    summary: str
    script_path: str = ""
    status_file: str = ""
    stop_file: str = ""
    can_control: bool = False


def _find_workspace_root(settings: Any) -> Path | None:
    """Walk upward from base_dir / app_home to see if an active agent project tree exists nearby."""
    starts: list[Path] = []
    if getattr(settings, "base_dir", ""):
        starts.append(Path(settings.base_dir))
    home = config.app_home()
    if home:
        starts.append(Path(home))
    starts.append(Path.cwd())
    for st in starts:
        cur = st.resolve()
        for cand in (cur, *cur.parents):
            if (cand / "dev" / "agents").is_dir():
                return cand
    return None


def _read_json_safe(path: Path) -> dict[str, Any]:
    try:
        if path.is_file() and path.stat().st_size <= 2 * 1024 * 1024:
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _probe_script_status(ws: Path, script: Path, ks_on: bool, stop_exists: bool, *, use_cache: bool = True) -> str:
    """Return workflow state without spawning bash subprocesses on every UI poll tick."""
    if ks_on:
        return "kill"
    if stop_exists:
        return "stopped"
    key = str(script)
    now = time.monotonic()
    cached = _STATUS_CACHE.get(key)
    if use_cache and cached is not None and (now - cached[0]) < _STATUS_TTL_SECONDS:
        return cached[1]
    state = "idle"
    try:
        r = subprocess.run(["bash", key, "status"], capture_output=True, text=True, timeout=3, cwd=str(ws),
                           close_fds=True)
        out = (r.stdout + r.stderr).lower()
        if "running" in out or "pid " in out:
            state = "running"
    except (OSError, subprocess.SubprocessError):
        pass
    _STATUS_CACHE[key] = (now, state)
    return state


def list_workflows(settings: Any, *, probe_subprocesses: bool = True) -> list[WorkflowEntry]:
    """Discover configured auto_jobs, status_files, and any optional sibling workspace automation."""
    entries: list[WorkflowEntry] = []
    ks_on = killswitch.is_engaged(settings)

    # 1. Generic user-configured [auto_jobs] entries from settings.toml
    seen_status_files: set[Path] = set()
    for idx, item in enumerate(getattr(settings, "auto_jobs", None) or []):
        if not isinstance(item, dict):
            continue
        jid = str(item.get("id") or f"auto-{idx + 1}")
        title = str(item.get("label") or jid)
        st_path = Path(settings.resolved(str(item.get("status_file") or ""))) if item.get("status_file") else None
        if st_path is not None:
            try:
                seen_status_files.add(st_path.resolve())
            except OSError:
                seen_status_files.add(st_path)
        stop_p = Path(settings.resolved(str(item.get("stop_file") or ""))) if item.get("stop_file") else None
        data = _read_json_safe(st_path) if st_path else {}
        if ks_on:
            state = "kill"
        elif stop_p and stop_p.exists():
            state = "stopped"
        elif data:
            state = str(data.get("state") or data.get("status") or "running").lower()
        else:
            state = "idle"
        entries.append(WorkflowEntry(
            id=jid,
            title=title,
            kind="custom",
            state=state,
            summary=str(data.get("summary") or data.get("current") or "Ready (configured auto_job)"),
            script_path=str(item.get("script") or ""),
            status_file=str(st_path or ""),
            stop_file=str(stop_p or ""),
            can_control=bool(item.get("script") or stop_p),
        ))

    # 2. Watched status_files (e.g. nonstop decomp pipeline); skip paths already represented by auto_jobs
    for idx, raw_st in enumerate(getattr(settings, "status_files", None) or []):
        st_path = Path(settings.resolved(str(raw_st)))
        try:
            resolved_st = st_path.resolve()
        except OSError:
            resolved_st = st_path
        if resolved_st in seen_status_files or st_path in seen_status_files:
            continue
        data = _read_json_safe(st_path)
        stop_p = st_path.parent / "STOP" if st_path.name == "status.json" else None
        title = str(data.get("title") or st_path.parent.name or f"Job {idx + 1}")
        if ks_on:
            state = "kill"
        elif stop_p and stop_p.exists():
            state = "stopped"
        elif data:
            state = str(data.get("state") or "idle").lower()
        else:
            state = "idle"
        done = data.get("done") or data.get("completed")
        total = data.get("total")
        prog = f" ({done}/{total})" if done is not None and total is not None else ""
        entries.append(WorkflowEntry(
            id=f"status-{idx + 1}",
            title=title,
            kind="decomp_pipeline",
            state=state,
            summary=str(data.get("summary") or data.get("phase") or state) + prog,
            status_file=str(st_path),
            stop_file=str(stop_p or ""),
            can_control=stop_p is not None,
        ))

    # 3. Optional workspace-relative autonomous workflows (generic discovery, never hardcoded user/CoD3 strings)
    ws = _find_workspace_root(settings)
    if ws is not None:
        agents_dir = ws / "dev" / "agents"
        candidates = (
            ("memport", "Background Memport & Triage", "memport", agents_dir / "ps4-memport" / "memport.sh",
             agents_dir / "ps4-memport" / "STOP"),
            ("local_offload", "Local Offload (FPS & Doc Drafts)", "local_offload", agents_dir / "local-offload" / "offload.sh",
             agents_dir / "local-offload" / "STOP"),
            ("oracle_relay", "Console Oracle Relay", "oracle_feed", agents_dir / "console-oracle-check" / "ps3feed.sh",
             agents_dir / "console-oracle-check" / "STOP"),
        )
        for jid, title, kind, script, stop_p in candidates:
            if not script.is_file():
                continue
            stop_exists = stop_p.exists()
            if not probe_subprocesses:
                state = "kill" if ks_on else ("stopped" if stop_exists else "idle")
            else:
                state = _probe_script_status(ws, script, ks_on, stop_exists, use_cache=True)
            entries.append(WorkflowEntry(
                id=jid,
                title=title,
                kind=kind,
                state=state,
                summary=f"Script: {script.name} (workspace automation)",
                script_path=str(script),
                stop_file=str(stop_p),
                can_control=True,
            ))

    return entries


def detect_workflow_conflicts(settings: Any) -> list[str]:
    """Detect conflicts across console oracles, queue runner locks, cross-check config, and pushed jobs."""
    conflicts = list(consoles.detect_conflicts(settings))
    try:
        store = JobStore(settings.data_path)
        open_jobs = store.open_jobs()
        if open_jobs and store.stop_file.exists():
            age = lock_age(store)
            if age is None or age >= stale_after(settings):
                conflicts.append("Queue STOP flag is present while queued jobs are waiting; click Start answering to clear.")
        known_servers = {"main"} | set((getattr(settings, "servers", None) or {}).keys())
        missing_targets = sorted({j["server"] for j in open_jobs if j.get("server") and j["server"] not in known_servers})
        if missing_targets:
            conflicts.append("Queued job(s) target unknown AI server(s): " + ", ".join(missing_targets))
        usable_count = 1 + len(getattr(settings, "servers", None) or {})
        if any(j.get("cross_check") for j in open_jobs) and usable_count < 2:
            conflicts.append("Queued job requests Cross-check (2 AIs), but fewer than 2 AI servers are configured.")
    except Exception:  # noqa: BLE001
        pass
    return conflicts


def start_workflow(settings: Any, workflow_id: str) -> str:
    """Start one offline workflow or auto-job after verifying Killswitch is OFF."""
    killswitch.assert_active(settings, f"start workflow {workflow_id}")
    _STATUS_CACHE.clear()
    entries = {e.id: e for e in list_workflows(settings)}
    entry = entries.get(workflow_id)
    if entry is None:
        raise ValueError(f"Unknown workflow {workflow_id!r}")
    if entry.stop_file:
        try:
            Path(entry.stop_file).unlink(missing_ok=True)
        except OSError:
            pass
    if entry.script_path and Path(entry.script_path).is_file():
        script = Path(entry.script_path)
        cmd = ["bash", str(script), "start"] if script.suffix == ".sh" else [sys.executable, "-I", str(script)]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=15, close_fds=True)
        if done.returncode not in (0, 3):  # exit 3 from detach.sh = already running
            raise RuntimeError((done.stderr or done.stdout or f"exit {done.returncode}").strip()[:300])
        _STATUS_CACHE[str(script)] = (time.monotonic(), "running")
        return f"Started {entry.title}."
    return f"Cleared stop flag for {entry.title}."


def rerun_workflow(settings: Any, workflow_id: str) -> str:
    """Clear a completed workflow's done.json (or call `<script> again`) and start it fresh."""
    killswitch.assert_active(settings, f"rerun workflow {workflow_id}")
    _STATUS_CACHE.clear()
    entries = {e.id: e for e in list_workflows(settings, probe_subprocesses=False)}
    entry = entries.get(workflow_id)
    if entry is None:
        raise ValueError(f"Unknown workflow {workflow_id!r}")
    if entry.status_file:
        done_p = Path(entry.status_file).parent / "done.json"
        try:
            done_p.unlink(missing_ok=True)
        except OSError:
            pass
    if entry.script_path and Path(entry.script_path).is_file() and entry.script_path.endswith(".sh"):
        try:
            subprocess.run(["bash", entry.script_path, "again"], capture_output=True, text=True, timeout=10, close_fds=True)
        except (OSError, subprocess.SubprocessError):
            pass
    return start_workflow(settings, workflow_id)


def start_all_pending(settings: Any) -> str:
    """Start every configured auto_job that is pending/waiting (not already running, completed, or stopped)."""
    killswitch.assert_active(settings, "start all pending workflows")
    from . import dashboard_tab
    wfs = list_workflows(settings, probe_subprocesses=True)
    started: list[str] = []
    errors: list[str] = []
    for e in wfs:
        if e.kind != "custom" or not e.script_path:
            continue
        bkt, _, _ = dashboard_tab.classify_workflow(e.__dict__, ks_engaged=False)
        if bkt != "pending":
            continue
        try:
            start_workflow(settings, e.id)
            started.append(e.title)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{e.id}: {exc}")
    if started and not errors:
        return f"Started {len(started)} pending workflow(s): {', '.join(started[:3])}" + ("..." if len(started) > 3 else "")
    if started and errors:
        return f"Started {len(started)}; {len(errors)} failed ({errors[0]})"
    if errors:
        return f"Could not start pending workflows: {errors[0]}"
    return "No pending workflows to start."


def stop_workflow(settings: Any, workflow_id: str) -> str:
    """Stop one workflow safely via its script or STOP file."""
    _STATUS_CACHE.clear()
    entries = {e.id: e for e in list_workflows(settings)}
    entry = entries.get(workflow_id)
    if entry is None:
        raise ValueError(f"Unknown workflow {workflow_id!r}")
    if entry.stop_file:
        p = Path(entry.stop_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"stop {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n", encoding="utf-8")
    if entry.script_path and Path(entry.script_path).is_file() and entry.script_path.endswith(".sh"):
        subprocess.run(["bash", entry.script_path, "stop"], capture_output=True, text=True, timeout=15, close_fds=True)
        _STATUS_CACHE[str(entry.script_path)] = (time.monotonic(), "stopped")
    return f"Stopped {entry.title}."


def engage_killswitch_and_stop_all(
    settings: Any,
    why: str = "User triggered Dashboard Master OFF",
    *,
    async_stop_scripts: bool = False,
) -> dict[str, Any]:
    """Engages Master Killswitch AND stops every discovered workflow/job.

    When `async_stop_scripts=True` (used by the GUI thread), persistent sentinels, active HTTP/FTP/socket
    aborts, and initial RAM release happen immediately (<5 ms), while external `bash <script> stop`
    subprocesses run in a daemon thread so the UI never freezes.
    """
    _STATUS_CACHE.clear()
    workflows = list_workflows(settings, probe_subprocesses=False)
    extra_stops = [e.stop_file for e in workflows if e.stop_file]
    res = killswitch.engage(settings, why=why, extra_stop_files=extra_stops)
    scripts = [
        e.script_path for e in workflows
        if e.script_path and Path(e.script_path).is_file() and e.script_path.endswith(".sh")
    ]

    def _stop_scripts() -> None:
        for sp in scripts:
            try:
                subprocess.run(["bash", sp, "stop"], capture_output=True, text=True, timeout=8, close_fds=True)
            except (OSError, subprocess.SubprocessError):
                pass
        killswitch.release_memory()

    if async_stop_scripts and scripts:
        import threading
        threading.Thread(target=_stop_scripts, daemon=True, name="garlic-ks-stop-scripts").start()
    else:
        _stop_scripts()
    return res


def queue_handoff_jobs(
    settings: Any,
    items: list[dict[str, Any]],
    *,
    default_kind: str = "qa",
    wiki: bool = True,
    consoles: bool = False,
    modules: bool = True,
    server: str | None = None,
    cross_check: bool | None = None,
    priority: int = 0,
    track: str = "handoff",
) -> list[str]:
    """Queue a structured batch of offline handoff tasks into garlic-queue's JobStore cleanly."""
    killswitch.assert_active(settings, "queue handoff jobs")
    store = JobStore(settings.data_path)
    created: list[str] = []
    default_srv = str(server or "").strip()
    if default_srv.lower() in ("", "auto", "auto (priority order)"):
        default_srv = ""
    for idx, item in enumerate(items, 1):
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            continue
        kind = str(item.get("kind") or default_kind)
        name = str(item.get("name") or f"Handoff #{idx}: {prompt.splitlines()[0][:45]}")
        spec: dict[str, Any] = {
            "prompt": prompt,
            "name": name,
            "wiki": bool(item.get("wiki", wiki)),
            "consoles": bool(item.get("consoles", consoles)),
            "modules": bool(item.get("modules", modules)),
        }
        if item.get("system"):
            spec["system"] = str(item["system"])
        item_srv = str(item.get("server") if item.get("server") is not None else default_srv).strip()
        if item_srv and item_srv.lower() not in ("auto", "auto (priority order)"):
            spec["server"] = item_srv
        item_cc = item.get("cross_check", cross_check)
        if item_cc is not None:
            spec["cross_check"] = bool(item_cc)
        item_prio = int(item["priority"]) if item.get("priority") is not None else int(priority)
        item_track = str(item.get("track") or track or "handoff")
        job = store.add(kind, spec, track=item_track, priority=item_prio)
        created.append(job["id"])
    return created


class WorkflowManager:
    """OOP facade encapsulating workflow discovery, conflict detection, lifecycle, and handoff queueing."""

    def __init__(self, settings: Any) -> None:
        self.settings = settings

    def list(self, *, probe_subprocesses: bool = True) -> list[WorkflowEntry]:
        return list_workflows(self.settings, probe_subprocesses=probe_subprocesses)

    def detect_conflicts(self) -> list[str]:
        return detect_workflow_conflicts(self.settings)

    def start(self, workflow_id: str) -> str:
        return start_workflow(self.settings, workflow_id)

    def rerun(self, workflow_id: str) -> str:
        return rerun_workflow(self.settings, workflow_id)

    def stop(self, workflow_id: str) -> str:
        return stop_workflow(self.settings, workflow_id)

    def start_all_pending(self) -> str:
        return start_all_pending(self.settings)

    def engage_killswitch_and_stop_all(
        self,
        why: str = "User triggered Dashboard Master OFF",
        *,
        async_stop_scripts: bool = False,
    ) -> dict[str, Any]:
        return engage_killswitch_and_stop_all(self.settings, why=why, async_stop_scripts=async_stop_scripts)

    def queue_jobs(self, items: list[dict[str, Any]], **kwargs: Any) -> list[str]:
        return queue_handoff_jobs(self.settings, items, **kwargs)
