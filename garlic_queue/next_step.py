"""One-action-at-a-time `/next-step` advisor for garlic-queue (OOP + read-only, Python 3.10+).

Fixes:
- Ignores planned (`enabled = false`) servers in `settings.toml` (works with Python 3.11+ `tomllib`
  AND has a built-in pure-Python TOML section fallback for Python 3.10 portability).
- Resolves custom `data_dir` from `settings.toml` instead of hardcoding `root / "data"`.
- Accurately distinguishes waiting/retrying jobs vs. explicitly Held jobs.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Mapping

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 portability
    tomllib = None  # type: ignore[assignment]


@dataclass(frozen=True)
class NextStep:
    """Single recommended next action."""

    category: str
    title: str
    reason: str
    action: str


def _parse_minimal_toml(text: str) -> dict[str, Any]:
    """Pure-Python TOML subset parser used when `tomllib` is unavailable (Python 3.10)."""
    root: dict[str, Any] = {}
    section_target: dict[str, Any] = root
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            header = line[1:-1].strip()
            parts = [p.strip().strip('"').strip("'") for p in header.split(".") if p.strip()]
            cur = root
            for part in parts:
                nxt = cur.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    cur[part] = nxt
                cur = nxt
            section_target = cur
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip().strip('"').strip("'")
            val_s = v.strip()
            if val_s.lower() == "true":
                val: Any = True
            elif val_s.lower() == "false":
                val = False
            elif (val_s.startswith('"') and val_s.endswith('"')) or (val_s.startswith("'") and val_s.endswith("'")):
                val = val_s[1:-1]
            else:
                val = val_s
            section_target[key] = val
    return root


def _load_toml_text(text: str) -> dict[str, Any]:
    if tomllib is not None:
        try:
            data = tomllib.loads(text)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return _parse_minimal_toml(text)


class WorkspaceAdvisor:
    """Read-only OOP workspace inspector returning the highest-priority next action."""

    def __init__(self, app_dir: Path | str = ".") -> None:
        self.root = Path(app_dir).resolve()
        self.settings_path = self.root / "settings.toml"

    def _parse_settings(self) -> dict[str, Any]:
        if not self.settings_path.is_file():
            return {}
        try:
            return _load_toml_text(self.settings_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return {}

    def data_dir(self) -> Path:
        cfg = self._parse_settings()
        raw = str(cfg.get("data_dir") or "").strip()
        if not raw:
            return self.root / "data"
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (self.root / p).resolve()

    def has_configured_servers(self) -> bool:
        return _has_configured_servers(self.settings_path)

    def recommend(self, *, console_states: Mapping[str, str] | None = None) -> NextStep:
        return recommend_next_step(self.root, console_states=console_states)


def _has_configured_servers(settings_path: Path) -> bool:
    if not settings_path.is_file():
        return False
    text = settings_path.read_text(encoding="utf-8", errors="replace")
    data = _load_toml_text(text)
    if isinstance(data, dict):
        base = str(data.get("base_url") or "").strip().lower()
        if base.startswith(("http://", "https://")):
            return True
        # Also support [server] base_url = "..."
        server_tbl = data.get("server")
        if isinstance(server_tbl, dict):
            sbase = str(server_tbl.get("base_url") or "").strip().lower()
            if sbase.startswith(("http://", "https://")):
                return True
        servers = data.get("servers")
        if isinstance(servers, dict):
            for srv in servers.values():
                if not isinstance(srv, dict):
                    continue
                if srv.get("enabled") is False:
                    continue
                url = str(srv.get("base_url") or "").strip().lower()
                if url.startswith(("http://", "https://")) or "base_url" not in srv:
                    return True
    return False


def _count_jobs(jobs_dir: Path) -> tuple[int, int]:
    """Return `(pending_count, held_count)` from `jobs_dir`."""
    if not jobs_dir.is_dir():
        return 0, 0
    pending = 0
    held = 0
    for path in jobs_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        status = str(data.get("status", "pending")).strip().lower()
        if data.get("hold") or status == "held":
            held += 1
        elif status in ("pending", "queued", "waiting", "ready", "working"):
            pending += 1
    return pending, held


def _count_pending_jobs(jobs_dir: Path) -> int:
    return _count_jobs(jobs_dir)[0]


def _find_reports_needing_human_check(reports_dir: Path) -> list[Path]:
    if not reports_dir.is_dir():
        return []
    flagged: list[Path] = []
    for path in sorted(reports_dir.glob("*.md")):
        try:
            tail = path.read_text(encoding="utf-8", errors="replace")[-1200:]
        except OSError:
            continue
        if "**Handover Card**" in tail and "**Human check needed:** yes" in tail:
            flagged.append(path)
    return flagged


def recommend_next_step(
    app_dir: Path | str = ".",
    *,
    console_states: Mapping[str, str] | None = None,
) -> NextStep:
    """Inspect `app_dir` read-only and return the single most helpful next step."""
    advisor = WorkspaceAdvisor(app_dir)
    settings_path = advisor.settings_path
    data_dir = advisor.data_dir()
    jobs_dir = data_dir / "jobs"
    reports_dir = data_dir / "reports"

    if not settings_path.is_file():
        return NextStep(
            category="setup",
            title="Connect your first AI server",
            reason="No settings.toml was found in this folder yet.",
            action="Open the app (./garlic-queue.sh or garlic-queue.bat) and click 'Find my AI' on the Connect tab.",
        )

    if not _has_configured_servers(settings_path):
        return NextStep(
            category="setup",
            title="Add an AI server",
            reason="settings.toml exists, but no enabled local or LAN AI server is configured yet.",
            action="Click 'Find my AI' on the Connect tab (or enter your PS4/PC address like 192.168.1.50:8080 and click Connect).",
        )

    pending, held = _count_jobs(jobs_dir)
    if pending > 0:
        noun = "job" if pending == 1 else "jobs"
        return NextStep(
            category="queue",
            title=f"Run {pending} queued {noun}",
            reason=f"You have {pending} waiting {noun} in {jobs_dir.name}/ ready to process.",
            action="Click 'Start answering' on the Queue tab, or run: ./garlic-queue.sh run",
        )

    flagged = _find_reports_needing_human_check(reports_dir)
    if flagged:
        latest = flagged[-1].name
        noun = "report" if len(flagged) == 1 else "reports"
        reason = (
            f"{latest} (and {len(flagged) - 1} other(s)) marked 'Human check needed: yes' (broken check or offline console oracle)."
            if len(flagged) > 1
            else f"{latest} marked 'Human check needed: yes' (broken check or offline console oracle)."
        )
        return NextStep(
            category="review",
            title=f"Review {len(flagged)} {noun} flagged by Handover Card",
            reason=reason,
            action=f"Open {reports_dir.name}/{latest} to inspect the Handover Card and re-run any 'Not assessed' console check once online.",
        )

    if held > 0:
        noun = "job" if held == 1 else "jobs"
        return NextStep(
            category="queue",
            title=f"Review {held} held {noun}",
            reason=f"All active jobs finished, and {held} {noun} remain manually paused (Held).",
            action="Open the Queue tab (filter: Held) and click Release when ready to run them.",
        )

    if console_states:
        for console_name in ("x360", "ps3"):
            state = str(console_states.get(console_name, "")).strip().lower()
            if state in ("offline", "app-closed", "unreachable"):
                label = "Xbox 360" if console_name == "x360" else "PS3"
                return NextStep(
                    category="console",
                    title=f"Bring {label} oracle online (optional)",
                    reason=f"The {label} hardware oracle is currently {state}; queued jobs will degrade to 'Not assessed' until it is running.",
                    action=f"Start the {label} oracle app on the console, or run queued jobs now and verify hardware checks later.",
                )

    return NextStep(
        category="ready",
        title="Ready for your next question or job",
        reason="Your AI server is configured, the queue is clear, and no Handover Card reports are waiting on review.",
        action='Use the Ask tab, queue a job (e.g. examples/workflow-job.json), or run: ./garlic-queue.sh ask "your question"',
    )


def format_next_step(step: NextStep) -> str:
    return f"Next step [{step.category}]: {step.title}\n  Why: {step.reason}\n  Do : {step.action}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect a garlic-queue folder read-only and print the single best next step.")
    parser.add_argument("--app-dir", type=Path, default=Path("."))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    step = recommend_next_step(args.app_dir)
    print(json.dumps(asdict(step), indent=2) if args.json else format_next_step(step))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
