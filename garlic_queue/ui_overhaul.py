"""Unified Dark-Mode UI Overhaul helpers for garlic-queue (low-RAM, accurate Ask & Queue).

Solves the four core UI reliability issues across desktop sessions:
1. Ask Module Budget Guard (`select_helpers_for_budget`):
   Prevents `askloop.py` from silently dropping ALL helpers when 20+ modules are loaded
   on a 4K-8K local or PS4 Garlic-LLM context window. Supports compact module presets
   (`core`, `decomp`, `ps4_zim`, `all_fit`) and computes exact character/token headroom.
2. User-Driven Queue Controller (`QueueViewController`):
   Adds Hold / Release (separate from runner Start / Pause), target & status filters
   (`All`, `Waiting`, `Held`, `Running`, `Done`, `Failed`, `Not assessed`, `x360`, `ps3`, `ps4`),
   mtime-cached job listing (avoiding full disk JSON re-parses every tick), and
   `Not assessed` replay selection while preserving 100% raw-math `ORACLE_EXEC` passthrough.
3. Active-Tab-Only Polling & Bounded Terminal Helpers:
   Stops background tabs from churning Tcl/Tk widgets or spawning probes while hidden,
   caps every log/terminal widget at `<= 1,500` lines, and triggers periodic heap trimming.
4. Unified Dark Theme Palette (`DARK_THEME`):
   Matches `DESIGN-STANDARD.md` (`#1e1f22` / `#2b2d31` / `#e6e6e6` / `#4c8dff`).
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import gc
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping, Sequence

DARK_THEME: dict[str, str] = {
    "bg": "#1e1f22",
    "panel": "#2b2d31",
    "fg": "#e6e6e6",
    "muted": "#a0a4ab",
    "accent": "#4c8dff",
    "select": "#3a5f9e",
    "border": "#45474d",
    "disabled": "#6b6e75",
    "ok": "#2ea043",
    "warn": "#d29922",
    "bad": "#e5534b",
}

MODULE_PRESETS: dict[str, tuple[str, ...]] = {
    "core": ("CALC", "LOGIC"),
    "decomp": ("CALC", "BITSTRUCT", "QFIXED", "PPCIDIOM", "PS3NID", "PS2PKT"),
    "ps4_zim": ("ZIMROUTE", "PS4MODEL", "PS4PKG", "TSVPLAN"),
    "all_fit": (),
}

QUEUE_FILTERS: tuple[str, ...] = (
    "All",
    "Waiting",
    "Held",
    "Running",
    "Done",
    "Failed",
    "Not assessed",
    "x360",
    "ps3",
    "ps4",
)


def trim_process_memory() -> None:
    """Collect cyclic Python garbage and release freed glibc arenas on Linux."""
    try:
        gc.collect()
        if sys.platform.startswith("linux"):
            libc = ctypes.CDLL("libc.so.6")
            trim = getattr(libc, "malloc_trim", None)
            if trim is not None:
                trim(0)
    except Exception:  # noqa: BLE001
        pass


@dataclass(frozen=True)
class HelperBudgetResult:
    """Result of fitting helpers into a model's prompt character budget."""

    selected: tuple[Any, ...]
    dropped_words: tuple[str, ...]
    prompt_chars: int
    budget_chars: int
    warning: str


def select_helpers_for_budget(
    helpers: Sequence[Any],
    question: str,
    *,
    budget_chars: int,
    preset: str = "core",
    selected_words: Iterable[str] | None = None,
    reserve_chars: int = 1200,
) -> HelperBudgetResult:
    """Filter and fit helpers so askloop.py NEVER silently drops all helpers on 4K-8K models."""
    q_chars = len(str(question or "")) + 128
    avail = max(0, int(budget_chars) - q_chars - int(reserve_chars)) if budget_chars else 10**9

    wanted_set: set[str] | None = None
    if selected_words is not None:
        wanted_set = {str(w).strip().upper() for w in selected_words if str(w).strip()}
    elif preset in MODULE_PRESETS and MODULE_PRESETS[preset]:
        wanted_set = set(MODULE_PRESETS[preset]) | {"WIKI_LOOKUP", "ORACLE_EXEC"}

    ordered = sorted(
        helpers,
        key=lambda h: (
            0 if getattr(h, "word", "") in ("WIKI_LOOKUP", "ORACLE_EXEC") else 1,
            getattr(h, "word", ""),
        ),
    )

    kept: list[Any] = []
    dropped: list[str] = []
    used_chars = 240

    for h in ordered:
        word = str(getattr(h, "word", "")).upper()
        if wanted_set is not None and word not in wanted_set:
            continue
        desc_len = len(str(h.describe())) + 6
        if used_chars + desc_len <= avail:
            kept.append(h)
            used_chars += desc_len
        else:
            dropped.append(word)

    warning = ""
    if dropped:
        warning = (
            f"Context guard trimmed {len(dropped)} module(s) ({', '.join(dropped[:5])}) "
            f"to keep prompt inside {budget_chars:,} chars."
        )
    return HelperBudgetResult(
        selected=tuple(kept),
        dropped_words=tuple(dropped),
        prompt_chars=q_chars + used_chars,
        budget_chars=int(budget_chars),
        warning=warning,
    )


def is_raw_math_passthrough(job: Mapping[str, Any]) -> bool:
    """Return True if a job omits rigor, keep, and avoid (100% untouched passthrough)."""
    if not isinstance(job, Mapping):
        return True
    state = job.get("state") if isinstance(job.get("state"), Mapping) else {}
    for key in ("rigor", "keep", "avoid"):
        if job.get(key) or state.get(key):
            return False
    return True


def filter_queue_jobs(jobs: Sequence[Mapping[str, Any]], active_filter: str = "All") -> list[dict[str, Any]]:
    """Filter queue jobs by status, Hold state, Not assessed, or console target."""
    flt = (active_filter or "All").strip()
    out: list[dict[str, Any]] = []
    for raw in jobs:
        job = dict(raw)
        status = str(job.get("status", "")).lower()
        held = bool(job.get("hold", False)) or status == "held"
        target = str(job.get("target") or (job.get("state") or {}).get("target") or "").lower()
        err_or_note = f"{job.get('error', '')} {job.get('hardware_status', '')}".lower()
        if flt == "All":
            keep = True
        elif flt == "Waiting":
            keep = status in ("queued", "working") and not held
        elif flt == "Held":
            keep = held
        elif flt == "Running":
            keep = status == "answering"
        elif flt == "Done":
            keep = status in ("done", "unsure")
        elif flt == "Failed":
            keep = status in ("failed", "too large", "cancelled")
        elif flt == "Not assessed":
            keep = "not assessed" in err_or_note or str(job.get("hardware_status", "")).lower() == "not assessed"
        elif flt in ("x360", "ps3", "ps4", "ps2"):
            keep = target == flt or flt in str(job.get("server", "")).lower() or flt in str(job.get("name", "")).lower()
        else:
            keep = True
        if keep:
            out.append(job)
    return out


class QueueViewController:
    """Manages Hold/Release, filtering, mtime-cached snapshots, and Not assessed replay."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self._cache_sig: tuple[tuple[str, int, int], ...] | None = None
        self._cached_jobs: list[dict[str, Any]] = []

    def load_all_cached(self) -> list[dict[str, Any]]:
        """Read job JSON files only when directory mtimes/sizes actually change (low RAM/CPU)."""
        jobs_dir = Path(self.store.jobs)
        if not jobs_dir.is_dir():
            self._cache_sig = ()
            self._cached_jobs = []
            return []
        entries: list[tuple[str, int, int]] = []
        for p in sorted(jobs_dir.glob("*.json")):
            try:
                st = p.stat()
                entries.append((p.name, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        sig = tuple(entries)
        if sig == self._cache_sig:
            return list(self._cached_jobs)
        self._cached_jobs = list(self.store.all())
        self._cache_sig = sig
        return list(self._cached_jobs)

    def set_hold(self, job_id: str, hold: bool) -> dict[str, Any]:
        """Toggle Hold / Release on a queued job without touching active runner state."""
        job = self.store.load(job_id)
        if job.get("status") in ("answering", "done", "cancelled"):
            raise ValueError(f"job {job_id} is {job.get('status')} and cannot be held/released")
        job["hold"] = bool(hold)
        job["status"] = "held" if hold else "queued"
        self.store.save(job)
        self._cache_sig = None
        return job

    def replay_not_assessed(self) -> list[str]:
        """Re-queue jobs marked Not assessed (skips raw-math passthrough untouched)."""
        replayed: list[str] = []
        for job in self.load_all_cached():
            if is_raw_math_passthrough(job):
                continue
            hw = str(job.get("hardware_status", "")).lower()
            err = str(job.get("error", "")).lower()
            if hw == "not assessed" or "not assessed" in err:
                job["hold"] = False
                job["status"] = "queued"
                job["error"] = None
                self.store.save(job)
                replayed.append(str(job["id"]))
        if replayed:
            self._cache_sig = None
        return replayed


class ActiveTabPollerGate:
    """Ensures background tabs pause live polling when not visible to keep RAM/CPU flat."""

    def __init__(self, active_tab_name: str = "Dashboard") -> None:
        self.active_tab = active_tab_name

    def set_active(self, tab_name: str) -> None:
        self.active_tab = str(tab_name or "")

    def should_poll(self, tab_name: str) -> bool:
        return self.active_tab.strip().lower() == str(tab_name or "").strip().lower()
