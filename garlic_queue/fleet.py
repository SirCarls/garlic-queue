"""Machine profiles, RAM/iGPU/cooling bounds, unified status symbols, and unlimited fleet inspection."""
from __future__ import annotations

import concurrent.futures
import ctypes
import datetime
import json
import os
import platform
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Accessible icon + text badge + color level for every server, console oracle, or workflow state.
STATUS_SYMBOLS: dict[str, tuple[str, str, str]] = {
    "online":      ("● [ON]",   "ok",   "Online / Ready"),
    "ok":          ("● [ON]",   "ok",   "Online / Ready"),
    "ready":       ("● [ON]",   "ok",   "Online / Ready"),
    "busy":        ("▶ [RUN]",  "ok",   "Active / Answering"),
    "working":     ("▶ [RUN]",  "ok",   "Active / Working"),
    "answering":   ("▶ [RUN]",  "ok",   "Active / Answering"),
    "full-speed":  ("● [ON]",   "ok",   "Online (Full Speed)"),
    "fan-grace":   ("◐ [COOL]", "warn", "Fan Spin-Up Grace"),
    "slowing":     ("◐ [COOL]", "warn", "Thermal Slowdown"),
    "cooling":     ("◐ [COOL]", "warn", "Cooling Down"),
    "ram-low":     ("◐ [RAM]",  "warn", "Low Free RAM"),
    "unthrottled": ("▲ [WARN]", "warn", "Thermal Guard Unthrottled"),
    "unpaired":    ("▲ [WARN]", "warn", "Not Paired (No Key)"),
    "wrong-key":   ("▲ [WARN]", "warn", "Key Refused (401)"),
    "locked":      ("▲ [WARN]", "warn", "Locked Out (429)"),
    "no-key":      ("▲ [WARN]", "warn", "Needs Key"),
    "rebuild":     ("▲ [WARN]", "warn", "Rebuild Required"),
    "warn":        ("▲ [WARN]", "warn", "Needs Attention"),
    "stopped":     ("○ [OFF]",  "bad",  "Stopped (Thermal / Safe Stop)"),
    "offline":     ("○ [OFF]",  "bad",  "Offline / Unreachable"),
    "app-closed":  ("○ [OFF]",  "bad",  "Device On, App Closed"),
    "bad":         ("○ [OFF]",  "bad",  "Error / Offline"),
    "kill":        ("■ [KILL]", "bad",  "MASTER KILLSWITCH ON"),
    "unset":       ("· [IDLE]", "idle", "Not Set Up"),
    "unused":      ("· [IDLE]", "idle", "Disabled"),
    "planned":     ("· [IDLE]", "idle", "Planned"),
    "checking":    ("· [IDLE]", "idle", "Checking..."),
    "idle":        ("· [IDLE]", "idle", "Standby"),
}


def symbol_for(state: str | None) -> tuple[str, str, str]:
    """Return (badge_with_icon, color_level, description) for a state."""
    key = str(state or "idle").strip().lower()
    return STATUS_SYMBOLS.get(key, ("▲ [WARN]", "warn", key or "unknown"))


@dataclass(frozen=True)
class MachineProfile:
    """Safe defaults and bounds per compute/console machine class."""

    key: str
    title: str
    default_ctx: int
    max_ram_fraction: float
    min_free_ram_mb: int
    warn_temp_c: int
    stop_temp_c: int
    resume_temp_c: int
    use_kv_q8: bool
    disable_cache_ram: bool
    notes: str


MACHINE_PROFILES: dict[str, MachineProfile] = {
    "ps4": MachineProfile(
        key="ps4",
        title="PS4 (Garlic-LLM)",
        default_ctx=8192,
        max_ram_fraction=0.70,
        min_free_ram_mb=1024,
        warn_temp_c=74,
        stop_temp_c=80,
        resume_temp_c=70,
        use_kv_q8=True,
        disable_cache_ram=True,
        notes="Single foreground slot, offline/LAN brokered wiki & compact context (4K-8K).",
    ),
    "ps3": MachineProfile(
        key="ps3",
        title="PS3 (Cell PPU + SPU + RSX)",
        default_ctx=4096,
        max_ram_fraction=0.65,
        min_free_ram_mb=64,
        warn_temp_c=72,
        stop_temp_c=78,
        resume_temp_c=68,
        use_kv_q8=True,
        disable_cache_ram=True,
        notes="Cell PPU 64-bit / SPU / RSX hardware oracle node; yield on 32-bit X360 CR0/CA.",
    ),
    "laptop_gpu": MachineProfile(
        key="laptop_gpu",
        title="Laptop (Discrete GPU)",
        default_ctx=16384,
        max_ram_fraction=0.70,
        min_free_ram_mb=2048,
        warn_temp_c=76,
        stop_temp_c=82,
        resume_temp_c=74,
        use_kv_q8=True,
        disable_cache_ram=True,
        notes="Respects fan-lag governor, VRAM ceiling (~90%), and system RAM commit limit.",
    ),
    "laptop_igpu": MachineProfile(
        key="laptop_igpu",
        title="Laptop (Integrated GPU / APU)",
        default_ctx=8192,
        max_ram_fraction=0.55,
        min_free_ram_mb=3072,
        warn_temp_c=76,
        stop_temp_c=84,
        resume_temp_c=72,
        use_kv_q8=True,
        disable_cache_ram=True,
        notes="Shared unified RAM: strict 55% ceiling + q8 KV cache so OS & iGPU never thrash swap.",
    ),
    "desktop_gpu": MachineProfile(
        key="desktop_gpu",
        title="Desktop (Discrete GPU)",
        default_ctx=32768,
        max_ram_fraction=0.80,
        min_free_ram_mb=2048,
        warn_temp_c=78,
        stop_temp_c=84,
        resume_temp_c=74,
        use_kv_q8=False,
        disable_cache_ram=True,
        notes="High throughput primary node; enforces RAM/VRAM safety bounds.",
    ),
    "cpu": MachineProfile(
        key="cpu",
        title="CPU-Only PC / Laptop",
        default_ctx=4096,
        max_ram_fraction=0.60,
        min_free_ram_mb=2560,
        warn_temp_c=78,
        stop_temp_c=85,
        resume_temp_c=72,
        use_kv_q8=True,
        disable_cache_ram=True,
        notes="Conservative CPU threads (half cores) and 4B/3B quantized models to keep heat low.",
    ),
}


def detect_local_memory() -> dict[str, int]:
    """Read host physical RAM (total_mb, available_mb) without spawning external shells when possible."""
    total_mb = 0
    avail_mb = 0
    sysname = platform.system().lower()
    if sysname == "linux":
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    total_mb = int(line.split()[1]) // 1024
                elif line.startswith("MemAvailable:"):
                    avail_mb = int(line.split()[1]) // 1024
        except (OSError, ValueError, IndexError):
            pass
    elif sysname == "windows":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_mb = int(stat.ullTotalPhys // (1024 * 1024))
                avail_mb = int(stat.ullAvailPhys // (1024 * 1024))
        except Exception:  # noqa: BLE001
            pass
    elif sysname == "darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2).strip()
            total_mb = int(out) // (1024 * 1024)
            avail_mb = total_mb // 2
        except Exception:  # noqa: BLE001
            pass
    return {"total_mb": total_mb, "available_mb": avail_mb, "free_mb": avail_mb}


def safe_memory_budget(
    ram_total_mb: int,
    *,
    vram_total_mb: int = 0,
    machine_type: str = "laptop_gpu",
    cpu_cores: int | None = None,
) -> dict[str, Any]:
    """Compute safe RAM/context/thread limits for laptops, iGPUs, desktops, and small boxes."""
    prof = MACHINE_PROFILES.get(machine_type, MACHINE_PROFILES["laptop_gpu"])
    cores = cpu_cores or (os.cpu_count() or 4)
    total_ram = max(0, int(ram_total_mb or 0))
    total_vram = max(0, int(vram_total_mb or 0))

    max_commit_mb = int(total_ram * prof.max_ram_fraction) if total_ram > 0 else 4096
    # Shared/unified iGPU or tight system RAM must clamp context to avoid OOM/swap storms.
    ctx = prof.default_ctx
    warnings: list[str] = []
    if total_ram and total_ram <= 8192:
        ctx = min(ctx, 4096)
        warnings.append("<=8 GB RAM detected: context capped at 4096 tokens with q8 KV cache.")
    elif total_ram and total_ram <= 16384 and machine_type in ("laptop_igpu", "cpu"):
        ctx = min(ctx, 8192)
        warnings.append("<=16 GB shared iGPU/CPU RAM: context capped at 8192 tokens.")
    if total_vram and total_vram < 5000 and machine_type == "laptop_gpu":
        ctx = min(ctx, 8192)
        warnings.append("<5 GB dedicated VRAM: context capped at 8192 tokens.")

    if machine_type in ("laptop_gpu", "laptop_igpu", "cpu"):
        threads = max(2, min(8, cores // 2 or 2))
    else:
        threads = max(2, min(16, cores))

    extra_args = ["--cache-ram", "0"] if prof.disable_cache_ram else []
    if prof.use_kv_q8:
        extra_args += ["-ctk", "q8_0", "-ctv", "q8_0"]

    return {
        "machine_type": prof.key,
        "profile_title": prof.title,
        "ram_total_mb": total_ram,
        "max_commit_mb": max_commit_mb,
        "min_free_ram_mb": prof.min_free_ram_mb,
        "vram_total_mb": total_vram,
        "recommended_ctx": ctx,
        "recommended_threads": threads,
        "warn_temp_c": prof.warn_temp_c,
        "stop_temp_c": prof.stop_temp_c,
        "resume_temp_c": prof.resume_temp_c,
        "llama_extra_args": extra_args,
        "warnings": warnings,
    }


def infer_machine_type(name: str, server_settings: Any = None, thermal: dict[str, Any] | None = None, *, display_title: str = "") -> str:
    """Infer machine type from explicit setting, /thermal.json report, or server name/thermal hints."""
    explicit = ""
    if server_settings is not None:
        explicit = str(getattr(server_settings, "machine_type", "") or "").strip().lower()
    if not explicit and isinstance(thermal, dict):
        explicit = str(thermal.get("machine_type") or "").strip().lower()
    if explicit in MACHINE_PROFILES:
        return explicit
    title_hint = display_title or (getattr(server_settings, "server_name", "") if name == "main" else "")
    low = f"{name} {title_hint}".lower()
    if "ps4" in low:
        return "ps4"
    if "ps3" in low:
        return "ps3"
    if "igpu" in low or "apu" in low or "vulkan" in low:
        return "laptop_igpu"
    has_thermal = bool(getattr(server_settings, "thermal_path", "")) if server_settings is not None else False
    if (
        "laptop" in low
        or "legion" in low
        or "notebook" in low
        or has_thermal
        or (isinstance(thermal, dict) and thermal.get("state") in ("full-speed", "fan-grace", "slowing", "stopped", "unthrottled"))
    ):
        return "laptop_gpu"
    if "cpu" in low:
        return "cpu"
    return "desktop_gpu"


def parse_thermal_payload(data: Any, *, max_age_s: int = 300) -> dict[str, Any]:
    """Normalize old & new /thermal.json payloads (GPU/CPU temp, iGPU, RAM usage, pause %)."""
    if isinstance(data, (bytes, bytearray)):
        try:
            data = json.loads(data.decode("utf-8", "replace"))
        except ValueError:
            return {}
    if not isinstance(data, dict):
        return {}
    updated = data.get("updated") or data.get("updated_at")
    if updated and max_age_s > 0:
        try:
            ts = datetime.datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)
            if (datetime.datetime.now(datetime.timezone.utc) - ts).total_seconds() > max_age_s:
                return {}
        except ValueError:
            pass
    ram_free = _opt_int(data.get("ram_free_mb"))
    ram_total = _opt_int(data.get("ram_total_mb"))
    ram_used = _opt_int(data.get("ram_used_mb"))
    return {
        "state": str(data.get("state") or "").strip().lower(),
        "temp_c": _opt_int(data.get("temp_c")),
        "cpu_temp_c": _opt_int(data.get("cpu_temp_c")),
        "pause_pct": _opt_int(data.get("pause_pct")) or 0,
        "governor": str(data.get("governor") or ""),
        "target_c": _opt_int(data.get("target_c")),
        "stop_c": _opt_int(data.get("stop_c")),
        "gpu_type": str(data.get("gpu_type") or ""),
        "machine_type": str(data.get("machine_type") or ""),
        "vram_used_mb": _opt_int(data.get("vram_used_mb")),
        "vram_total_mb": _opt_int(data.get("vram_total_mb")),
        "ram_used_mb": ram_used,
        "ram_total_mb": ram_total,
        "ram_free_mb": ram_free,
        "ram_low": bool(ram_free is not None and 0 <= ram_free < 1024),
        "updated": str(updated or ""),
    }


def _opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        n = int(round(float(val)))
        return None if n < 0 else n
    except (TypeError, ValueError):
        return None


def format_metrics_line(thermal: dict[str, Any] | None) -> str:
    """One concise human summary of GPU/CPU temp, VRAM, and system RAM from /thermal.json."""
    if not thermal:
        return ""
    parts: list[str] = []
    if thermal.get("temp_c") is not None:
        p = f"{thermal['temp_c']}C"
        if thermal.get("pause_pct", 0) > 0:
            p += f" ({thermal['pause_pct']}% pause)"
        parts.append("GPU " + p)
    elif thermal.get("cpu_temp_c") is not None:
        parts.append(f"CPU {thermal['cpu_temp_c']}C")
    if thermal.get("vram_total_mb"):
        used = thermal.get("vram_used_mb") or 0
        parts.append(f"VRAM {used}/{thermal['vram_total_mb']} MB")
    if thermal.get("ram_total_mb"):
        used = thermal.get("ram_used_mb")
        if used is not None:
            parts.append(f"RAM {used / 1024:.1f}/{thermal['ram_total_mb'] / 1024:.1f} GB")
        else:
            parts.append(f"RAM {thermal['ram_total_mb'] / 1024:.1f} GB")
    if thermal.get("gpu_type"):
        parts.append(str(thermal["gpu_type"]).upper())
    return " · ".join(parts)


def fleet_summary(settings: Any, *, check_live: bool = False) -> dict[str, Any]:
    """Build an unlimited summary across all LLM servers, all console oracles, and the killswitch."""
    from . import config, consoles, killswitch, server_activity, server_use
    from .pool import ServerPool

    ks = killswitch.status(settings)
    if ks["engaged"]:
        check_live = False
    llm_rows: list[dict[str, Any]] = []
    oracle_rows: list[dict[str, Any]] = []

    pool = ServerPool(settings)
    counts = server_use.load(pool.folder)

    def _probe_member(rank_m):
        rank, m = rank_m
        thermal = None
        state = "checking"
        if ks["engaged"]:
            state = "kill"
        elif m.unpaired:
            state = "unpaired"
        elif check_live:
            on = m.is_on()
            thermal = parse_thermal_payload(m.thermal()) if m.s.thermal_path else None
            if not on:
                state = "offline"
            elif m.busy():
                state = "busy"
            elif m.cooling() or (thermal and (thermal.get("state") in ("cooling", "slowing", "fan-grace", "paused-hot", "paused-ram", "paused-cpu", "throttled", "stopped") or (thermal.get("pause_pct") or 0) > 0)):
                tstate = (thermal or {}).get("state", "cooling")
                state = tstate if tstate in STATUS_SYMBOLS else "cooling"
            else:
                state = "online"
        else:
            info = server_activity.load(pool.folder, m.name)
            recent = info.get("recent") or []
            if m.busy() or info.get("working"):
                state = "busy"
            elif recent and "error" not in recent[0]:
                state = "online"
            else:
                state = "idle"
        badge, level, label = symbol_for(state)
        return {
            "id": m.name,
            "title": m.title,
            "rank": rank,
            "machine_type": infer_machine_type(m.name, m.s, thermal, display_title=m.title),
            "url": getattr(m.s, "base_url", ""),
            "model": getattr(m.s, "model", ""),
            "context_tokens": getattr(m.s, "context_tokens", 0) or getattr(m.s, "fallback_context_tokens", 0),
            "state": state,
            "badge": badge,
            "level": level,
            "label": label,
            "used": server_use.short(counts.get(m.name)),
            "thermal": thermal or {},
            "metrics": format_metrics_line(thermal),
        }

    active_oracle_desc: dict[str, str] = {}
    try:
        from . import queue as job_queue
        store = job_queue.JobStore(settings.data_path)
        for j in store.all():
            if j.get("kind") == "cod3_oracle" and j.get("status") in ("answering", "working"):
                st_d = j.get("state") or {}
                mode = str(st_d.get("mode") or "").lower()
                targets = ("ps3", "x360") if mode in ("compare", "both") else ((mode,) if mode in ("ps3", "x360") else ())
                pct = float(st_d.get("progress_pct") or 0.0)
                nm = j.get("name") or "CoD3 Oracle"
                for t in targets:
                    active_oracle_desc[t] = f"Running {nm} ({pct:.0f}%)" if pct > 0 else f"Running {nm}"
        now_ts = time.time()
        if store.reports.is_dir():
            for cid_k in ("ps3", "x360"):
                dirs = sorted(store.reports.glob(f"overnight-cod3-{cid_k}-*"))
                if dirs and (dirs[-1] / "progress.json").is_file():
                    pf = dirs[-1] / "progress.json"
                    # Ignore stale progress.json files (>5 min old) left behind by killed/interrupted runs
                    if (now_ts - pf.stat().st_mtime) <= 300:
                        p = json.loads(pf.read_text(encoding="utf-8"))
                        if p.get("stopped_by") == "running":
                            pct = float(p.get("progress_pct") or 0.0)
                            active_oracle_desc[cid_k] = f"Running Overnight ({pct:.0f}% · c{p.get('cycles_done', 0)} · {p.get('total_cases', 0)})"
        oracle_jobs_root = Path(settings.data_path) / "oracle-jobs"
        if oracle_jobs_root.is_dir():
            for job_dir_name in ("ps3", "x360", "sweeps"):
                st_file = oracle_jobs_root / job_dir_name / "status.json"
                stop_file = oracle_jobs_root / job_dir_name / "STOP"
                if not st_file.is_file() or stop_file.exists():
                    continue
                # Ignore stale status.json files (>30 min without an update)
                if (now_ts - st_file.stat().st_mtime) > 1800:
                    continue
                try:
                    oj = json.loads(st_file.read_text(encoding="utf-8-sig", errors="replace"))
                except (OSError, ValueError):
                    continue
                if str(oj.get("state") or "").strip().lower() != "running":
                    continue
                cur = oj.get("current") if isinstance(oj.get("current"), dict) else {}
                item_lbl = str(cur.get("item") or oj.get("title") or job_dir_name).strip()
                desc = f"Running {item_lbl}"
                if job_dir_name in ("ps3", "x360"):
                    active_oracle_desc.setdefault(job_dir_name, desc)
                else:
                    srv = str(cur.get("server") or "").lower()
                    if "ps3" in srv or "both" in srv:
                        active_oracle_desc.setdefault("ps3", desc)
                    if "360" in srv or "both" in srv:
                        active_oracle_desc.setdefault("x360", desc)
    except Exception:  # noqa: BLE001
        pass

    all_oracles = consoles.all_consoles(settings)
    _state_norm = {"off": "offline", "unreachable": "offline", "wrong_key": "wrong-key", "no_key": "no-key"}

    def _probe_oracle(cid_entry):
        cid, entry = cid_entry
        detail = ""
        try:
            cks = killswitch.console_status(settings, cid)
        except ValueError:
            cks = {"engaged": bool(ks["engaged"]), "individual": False, "reason": ks.get("reason", "")}
        if cks["engaged"]:
            ostate = "kill"
            detail = cks["reason"] or ("Master Killswitch ON" if ks["engaged"] else f"{cid.upper()} Killswitch ON")
        elif check_live and entry.get("enabled", True) and entry.get("url"):
            st = consoles.console_status(settings, cid)
            raw_st = str(st.get("state") or "offline").strip().lower()
            ostate = _state_norm.get(raw_st, raw_st)
            detail = str(st.get("detail") or "").strip()
        elif not entry.get("enabled", True):
            ostate = "unused"
        elif entry.get("url"):
            ostate = "checking"
        else:
            ostate = "unset"

        live_act = active_oracle_desc.get(cid)
        if ostate in ("online", "ready", "ok") and live_act:
            ostate = "working"
        elif ostate == "offline" and live_act:
            # Single-threaded console HTTP servers (e.g. X360 lwIP) can pause /api/status briefly mid-sweep chunk.
            ostate = "busy"
        badge, level, label = symbol_for(ostate)
        if ostate in ("working", "busy") and live_act:
            desc = live_act
        elif detail and ostate not in ("online", "ready", "ok"):
            desc = f"{label} ({detail[:48]})"
        else:
            desc = label
        return {
            "id": cid,
            "type": entry.get("type", cid),
            "label": entry.get("label", cid),
            "url": entry.get("url", ""),
            "state": ostate,
            "badge": badge,
            "level": level,
            "desc": desc,
            "killswitch_engaged": bool(cks["engaged"]),
            "killswitch_individual": bool(cks["individual"]),
        }

    if check_live and (len(pool.members) + len(all_oracles)) > 1:
        max_w = min(8, max(2, len(pool.members) + len(all_oracles)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_w) as ex:
            llm_futs = [ex.submit(_probe_member, item) for item in enumerate(pool.members, 1)]
            ora_futs = [ex.submit(_probe_oracle, item) for item in all_oracles.items()]
            llm_rows = [f.result() for f in llm_futs]
            oracle_rows = [f.result() for f in ora_futs]
    else:
        llm_rows = [_probe_member(item) for item in enumerate(pool.members, 1)]
        oracle_rows = [_probe_oracle(item) for item in all_oracles.items()]

    for name, table in (getattr(settings, "planned_servers", None) or {}).items():
        badge, level, label = symbol_for("planned")
        llm_rows.append({
            "id": name,
            "title": str(table.get("server_name") or name),
            "rank": len(llm_rows) + 1,
            "machine_type": str(table.get("machine_type") or "planned"),
            "url": str(table.get("base_url") or ""),
            "model": str(table.get("model") or "planned"),
            "context_tokens": int(table.get("context_tokens") or 0),
            "state": "planned",
            "badge": badge,
            "level": level,
            "label": label,
            "used": "",
            "thermal": {},
            "metrics": "",
        })

    llm_online = sum(1 for r in llm_rows if r["level"] == "ok" or r["state"] in ("fan-grace", "slowing"))
    llm_busy = sum(1 for r in llm_rows if r["state"] in ("busy", "working", "answering"))
    oracle_online = sum(1 for r in oracle_rows if r["level"] == "ok")
    oracle_busy = sum(1 for r in oracle_rows if r["state"] in ("busy", "working", "answering"))
    return {
        "killswitch": ks,
        "llms": llm_rows,
        "oracles": oracle_rows,
        "counts": {
            "llm_online": llm_online,
            "llm_busy": llm_busy,
            "llm_total": len(llm_rows),
            "oracle_online": oracle_online,
            "oracle_busy": oracle_busy,
            "oracle_total": len(oracle_rows),
        },
    }


class FleetMonitor:
    """OOP fleet monitor encapsulating live/cached LLM & console oracle health, RAM budget, and killswitch views."""

    def __init__(self, settings: Any) -> None:
        self.settings = settings

    def summary(self, *, check_live: bool = False) -> dict[str, Any]:
        return fleet_summary(self.settings, check_live=check_live)

    def local_memory(self) -> dict[str, int]:
        return detect_local_memory()

    def memory_budget(self, *, vram_total_mb: int = 0, machine_type: str = "laptop_gpu") -> dict[str, Any]:
        mem = self.local_memory()
        return safe_memory_budget(mem["total_mb"], vram_total_mb=vram_total_mb, machine_type=machine_type)

    def symbol(self, state: str) -> tuple[str, str, str]:
        return symbol_for(state)
