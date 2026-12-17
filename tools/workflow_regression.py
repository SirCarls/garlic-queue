#!/usr/bin/env python3
"""Seeded regression runner for garlic-queue's opt-in workflow layer.

Replays a fixed, deterministic seed bank of console decomp & raw-math cases
through `garlic_queue.workflow` and `garlic_queue.workflow_hooks` to verify:
  1. Raw-math and legacy jobs stay 100% passthrough (zero prompt/report changes).
  2. Auto-escalation triggers reliably on VMX128, FMADD, rlwinm., PPC carry, x87, and IEEE edges.
  3. Offline consoles degrade cleanly to `Not assessed` without crashing.
  4. PS3-for-Xbox-360 substitution always stamps the 32-bit CR0/carry warning.
  5. Keep/Avoid guardrails stay compact for 4K-8K local LLM context windows.

Usage:
    python3 tools/workflow_regression.py
    python3 tools/workflow_regression.py --save-baseline workflow_baseline.json
    python3 tools/workflow_regression.py --diff workflow_baseline.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import workflow, workflow_hooks  # noqa: E402

MAX_GUARDRAIL_CHARS = 550

SEED_CASES: tuple[dict[str, Any], ...] = (
    {
        "name": "raw_math_passthrough",
        "job": {
            "id": "seed-raw-01",
            "prompt": "ORACLE_EXEC: fmadd f1, f2, f3, f4 with vmx128 and 0x027F x87 cw",
        },
        "console_states": {"x360": "offline", "ps3": "online"},
        "executed_on": None,
        "verified": ["ORACLE_EXEC"],
        "expect": {
            "active": False,
            "escalated": False,
            "prompt_unchanged": True,
            "report_unchanged": True,
        },
    },
    {
        "name": "x360_vmx128_offline_degrade",
        "job": {
            "id": "seed-x360-01",
            "target": "x360",
            "rigor": "standard",
            "prompt": "Review vmx128 vpkd3d vector pack in sample_game sub_82001000.",
            "keep": ["original function signature", "big-endian guest loads"],
            "avoid": ["host fast-math", "changing struct offsets"],
        },
        "console_states": {"x360": "offline", "ps3": "online"},
        "executed_on": None,
        "verified": ["match_check"],
        "expect": {
            "active": True,
            "effective_rigor": "full",
            "escalated": True,
            "must_contain_reasons": ["vmx128", "vpkd3d/vupkd3d"],
            "must_contain_report": ["**Handover Card**", "x360 oracle (offline)", "**Human check needed:** yes"],
        },
    },
    {
        "name": "x360_carry_ps3_substitute_warning",
        "job": {
            "id": "seed-x360-02",
            "target": "xbox360",
            "rigor": "minimal",
            "prompt": "Check rlwinm. and addc / subfe carry chain.",
        },
        "console_states": {"x360": "offline", "ps3": "online"},
        "executed_on": "ps3",
        "verified": ["match_check"],
        "expect": {
            "active": True,
            "effective_rigor": "full",
            "escalated": True,
            "must_contain_reasons": ["ppc-carry", "rlwinm./rlwnm."],
            "must_contain_report": ["ps3 oracle (substitute)", "x360 oracle (not run)", "32-bit CR0"],
        },
    },
    {
        "name": "xbox_x87_cw_no_hardware_oracle",
        "job": {
            "id": "seed-xbox-01",
            "target": "og_xbox",
            "rigor": "standard",
            "prompt": "Verify x87 fsin and fpatan with control word 0x027F and 0x0E7F.",
        },
        "console_states": {},
        "executed_on": None,
        "verified": ["x87_eval", "match_check"],
        "expect": {
            "active": True,
            "effective_rigor": "full",
            "escalated": True,
            "must_contain_reasons": ["x87", "x87-cw"],
            "must_contain_report": ["no hardware oracle for xbox", "Pentium III"],
        },
    },
    {
        "name": "ps3_ieee_edge_verified_online",
        "job": {
            "id": "seed-ps3-01",
            "target": "cell",
            "rigor": "minimal",
            "prompt": "Check fmadds sNaN and denormal handling on PPU.",
        },
        "console_states": {"ps3": "online"},
        "executed_on": "ps3",
        "verified": ["match_check", "cross_check"],
        "expect": {
            "active": True,
            "effective_rigor": "full",
            "escalated": True,
            "must_contain_reasons": ["fmadd/fmsub", "ieee-edge"],
            "must_contain_report": ["ps3 oracle", "**Human check needed:** no"],
        },
    },
    {
        "name": "minimal_non_math_stays_minimal",
        "job": {
            "id": "seed-ui-01",
            "target": "x360",
            "rigor": "minimal",
            "prompt": "Rename pause-menu label helper function.",
        },
        "console_states": {"x360": "offline"},
        "executed_on": None,
        "verified": ["syntax_check"],
        "expect": {
            "active": True,
            "effective_rigor": "minimal",
            "escalated": False,
            "must_contain_reasons": [],
            "must_contain_report": ["rigor: minimal | target: x360", "**Human check needed:** no"],
        },
    },
)


def run_seeded_suite(targets_path: Path | str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Execute all fixed seed cases and return `(snapshot_dict, failure_messages)`."""
    targets = workflow.load_targets(targets_path)
    snapshot: dict[str, Any] = {}
    failures: list[str] = []

    for case in SEED_CASES:
        name = case["name"]
        job = case["job"]
        orig_prompt = job["prompt"]
        eff, plan = workflow_hooks.prepare_job(job, targets=targets)
        raw_report = f"# Report: {name}\nBody OK."
        final_report = workflow_hooks.finalize_report(
            raw_report,
            plan,
            console_states=case.get("console_states"),
            executed_on=case.get("executed_on"),
            verified=case.get("verified"),
        )

        added_prompt_chars = len(eff["prompt"]) - len(orig_prompt)
        record = {
            "active": plan.active,
            "requested_rigor": plan.requested_rigor,
            "effective_rigor": plan.effective_rigor,
            "escalated": plan.escalated,
            "escalation_reasons": list(plan.escalation_reasons),
            "target": plan.target.target if plan.target else None,
            "use_hardware_oracle": plan.use_hardware_oracle,
            "prompt_unchanged": eff["prompt"] == orig_prompt,
            "report_unchanged": final_report == raw_report,
            "added_prompt_chars": added_prompt_chars,
            "report": final_report,
        }
        snapshot[name] = record

        exp = case["expect"]
        if record["active"] != exp["active"]:
            failures.append(f"{name}: expected active={exp['active']}, got {record['active']}")
        if "effective_rigor" in exp and record["effective_rigor"] != exp["effective_rigor"]:
            failures.append(f"{name}: expected effective_rigor={exp['effective_rigor']}, got {record['effective_rigor']}")
        if "escalated" in exp and record["escalated"] != exp["escalated"]:
            failures.append(f"{name}: expected escalated={exp['escalated']}, got {record['escalated']}")
        if exp.get("prompt_unchanged") and not record["prompt_unchanged"]:
            failures.append(f"{name}: passthrough prompt was modified")
        if exp.get("report_unchanged") and not record["report_unchanged"]:
            failures.append(f"{name}: passthrough report was modified")
        if added_prompt_chars > MAX_GUARDRAIL_CHARS:
            failures.append(f"{name}: guardrail overhead {added_prompt_chars} chars exceeds {MAX_GUARDRAIL_CHARS}")
        for reason in exp.get("must_contain_reasons", ()):
            if reason not in record["escalation_reasons"]:
                failures.append(f"{name}: missing escalation reason {reason!r} in {record['escalation_reasons']}")
        for snippet in exp.get("must_contain_report", ()):
            if snippet not in final_report:
                failures.append(f"{name}: missing report snippet {snippet!r}")

    return snapshot, failures


def diff_snapshots(baseline: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """Return human-readable diff lines for any changed case fields between snapshots."""
    diffs: list[str] = []
    all_keys = sorted(set(baseline.keys()) | set(current.keys()))
    for key in all_keys:
        if key not in baseline:
            diffs.append(f"+ NEW CASE: {key}")
            continue
        if key not in current:
            diffs.append(f"- REMOVED CASE: {key}")
            continue
        b_rec, c_rec = baseline[key], current[key]
        for field in sorted(set(b_rec.keys()) | set(c_rec.keys())):
            if b_rec.get(field) != c_rec.get(field):
                diffs.append(f"~ {key}.{field}: {b_rec.get(field)!r} -> {c_rec.get(field)!r}")
    return diffs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run fixed seeded workflow regression checks.")
    parser.add_argument("--save-baseline", type=Path, default=None, help="Write snapshot JSON to this path")
    parser.add_argument("--diff", type=Path, default=None, help="Compare current snapshot against a baseline JSON")
    args = parser.parse_args(argv)

    snapshot, failures = run_seeded_suite()

    if args.save_baseline is not None:
        args.save_baseline.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"[SAVED] Baseline written to {args.save_baseline} ({len(snapshot)} seeded cases)")

    if args.diff is not None:
        baseline = json.loads(args.diff.read_text(encoding="utf-8"))
        diffs = diff_snapshots(baseline, snapshot)
        if diffs:
            print(f"[DRIFT] {len(diffs)} change(s) vs {args.diff}:")
            for line in diffs:
                print(" ", line)
            return 1
        print(f"[MATCH] Zero drift vs {args.diff} ({len(snapshot)} seeded cases)")

    if failures:
        print(f"[FAIL] {len(failures)} regression failure(s):")
        for msg in failures:
            print(" -", msg)
        return 1

    print(f"[PASS] All {len(snapshot)} seeded workflow regression cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
