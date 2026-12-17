#!/usr/bin/env python3
"""Idempotent local hook installer for garlic-queue's opt-in workflow layer.

Wires two strictly opt-in integration points in a local `garlic-queue-release` folder:
  1. `garlic_queue/queue.py`: adds helper wrappers `prepare_workflow_job()` and
     `finalize_workflow_report()` (raw-math and legacy jobs stay 100% passthrough).
  2. `garlic_queue/cli.py`: adds a read-only `print_next_step_hint()` helper for
     `garlic doctor`.

Safety guarantees:
  - Supports `--dry-run` (writes nothing).
  - Idempotent: safe to run more than once (skips already-wired files).
  - Creates `.bak` backups before writing and runs `py_compile` on every edited file.
  - Pure standard library; zero third-party dependencies.

Usage:
    python3 tools/wire_workflow_hooks.py --dry-run
    python3 tools/wire_workflow_hooks.py
"""
from __future__ import annotations

import argparse
import py_compile
import shutil
import sys
from pathlib import Path

QUEUE_MARKER = "# --- garlic-queue opt-in workflow hooks ---"
QUEUE_BLOCK = (
    QUEUE_MARKER + "\n"
    "def prepare_workflow_job(job):\n"
    '    """Apply optional rigor, target defaults, and keep/avoid guardrails.\n\n'
    "    Raw-math and legacy jobs without `rigor`, `keep`, or `avoid` return `(job, inactive_plan)`\n"
    "    immediately with zero mutation.\n"
    '    """\n'
    "    from . import workflow_hooks\n"
    "    return workflow_hooks.prepare_job(job)\n\n\n"
    "def finalize_workflow_report(\n"
    "    report_text,\n"
    "    plan,\n"
    "    *,\n"
    "    console_states=None,\n"
    "    executed_on=None,\n"
    "    verified=None,\n"
    "    broken=None,\n"
    "    not_assessed=None,\n"
    "    notes=None,\n"
    "    human_check_needed=None,\n"
    "):\n"
    '    """Append a Handover Card footer to saved reports when rigor is active."""\n'
    "    from . import workflow_hooks\n"
    "    return workflow_hooks.finalize_report(\n"
    "        report_text,\n"
    "        plan,\n"
    "        console_states=console_states,\n"
    "        executed_on=executed_on,\n"
    "        verified=verified,\n"
    "        broken=broken,\n"
    "        not_assessed=not_assessed,\n"
    "        notes=notes,\n"
    "        human_check_needed=human_check_needed,\n"
    "    )\n"
)

CLI_MARKER = "# --- garlic-queue read-only next-step helper ---"
CLI_BLOCK = (
    CLI_MARKER + "\n"
    'def print_next_step_hint(app_dir=".", console_states=None):\n'
    '    """Print the single highest-priority next action without modifying any files."""\n'
    "    from . import next_step\n"
    "    step = next_step.recommend_next_step(app_dir, console_states=console_states)\n"
    "    print(next_step.format_next_step(step))\n"
    "    return step\n"
)


def _wire_file(path: Path, marker: str, block: str, *, dry_run: bool) -> str:
    if not path.is_file():
        return f"[SKIP] Missing: {path}"
    original = path.read_text(encoding="utf-8")
    if marker in original:
        return f"[OK] Already wired: {path}"
    updated = original.rstrip() + "\n\n\n" + block
    if dry_run:
        return f"[DRY RUN] Would wire opt-in hook into: {path}"
    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copyfile(path, backup)
    path.write_text(updated, encoding="utf-8")
    try:
        py_compile.compile(str(path), doraise=True)
    except Exception:
        shutil.copyfile(backup, path)
        raise
    return f"[WIRED] {path} (backup: {backup.name})"


def wire_repo(repo_root: Path, *, dry_run: bool = False) -> list[str]:
    """Wire opt-in workflow helpers into `queue.py` and `cli.py` inside `repo_root`."""
    return [
        _wire_file(repo_root / "garlic_queue" / "queue.py", QUEUE_MARKER, QUEUE_BLOCK, dry_run=dry_run),
        _wire_file(repo_root / "garlic_queue" / "cli.py", CLI_MARKER, CLI_BLOCK, dry_run=dry_run),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wire opt-in workflow hooks into local garlic_queue/queue.py and garlic_queue/cli.py."
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to the garlic-queue-release root folder (default: auto-detected)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing files")
    args = parser.parse_args(argv)

    repo = args.repo.expanduser().resolve()
    if not (repo / "garlic_queue").is_dir():
        print(f"[ERROR] {repo} does not contain a garlic_queue/ folder.", file=sys.stderr)
        return 1

    for line in wire_repo(repo, dry_run=args.dry_run):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
