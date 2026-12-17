"""Bridge hooks connecting `garlic_queue.workflow` to `queue.py`, `mcp_server.py`, and `consoles.py`.

Guarantees:
- Raw-math queues, direct `ORACLE_EXEC` loops, and legacy jobs without `rigor`, `keep`,
  `avoid`, or `context_from` stay 100% passthrough (zero mutations).
- Enables real inter-workflow data exchange: downstream jobs specifying `context_from`
  or `depends_on` receive compact, scrubbed upstream results + Handover Card verdicts,
  while `Runner` populates `verified_steps`, `executed_on`, and `hardware_status` so
  `JobStore.replay_not_assessed()` actually replays unverified hardware items.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from . import workflow

MAX_EXCHANGE_CHARS_PER_JOB = 1800
MAX_EXCHANGE_TOTAL_CHARS = 4200


def format_upstream_exchange(upstream_records: Sequence[Mapping[str, Any]]) -> str:
    """Format compact, scrubbed context from completed upstream jobs for downstream workflows."""
    if not upstream_records:
        return ""
    blocks: list[str] = ["Upstream Workflow Context (verified findings from earlier step(s)):"]
    used = len(blocks[0])
    for rec in upstream_records:
        jid = str(rec.get("id") or "unknown")
        name = str(rec.get("name") or rec.get("kind") or "step").strip()
        status = str(rec.get("status") or "done").strip()
        hw = str(rec.get("hardware_status") or "").strip()
        summary = str(rec.get("output") or "").strip()
        if len(summary) > MAX_EXCHANGE_CHARS_PER_JOB:
            summary = summary[: MAX_EXCHANGE_CHARS_PER_JOB - 18].rstrip() + "\n...[truncated]"
        header = f"- [{jid}] {name} (status={status}" + (f", hardware={hw}" if hw else "") + "):"
        entry = f"{header}\n{summary}" if summary else header
        if used + len(entry) + 2 > MAX_EXCHANGE_TOTAL_CHARS:
            break
        blocks.append(entry)
        used += len(entry) + 2
    return "\n\n".join(blocks) if len(blocks) > 1 else ""


def extract_step_outcomes(job: Mapping[str, Any]) -> dict[str, Any]:
    """Derive `verified_steps`, `executed_on`, and `hardware_status` from completed task state."""
    state = job.get("state") if isinstance(job.get("state"), Mapping) else {}
    verified: list[str] = list(job.get("verified_steps") or ())
    executed_on: str | None = job.get("executed_on")

    if job.get("kind") == "qa":
        if state.get("wiki_lookups"):
            verified.append(f"wiki_lookup ({state['wiki_lookups']})")
        if state.get("console_runs"):
            verified.append(f"ORACLE_EXEC ({state['console_runs']})")
            if not executed_on and job.get("target"):
                norm = workflow.normalize_target_name(job.get("target"))
                if norm in ("ps3", "x360"):
                    executed_on = norm
        mod_uses = state.get("module_uses")
        if isinstance(mod_uses, Mapping):
            for word, count in sorted(mod_uses.items()):
                if count:
                    verified.append(f"{word} ({count})")
    elif job.get("kind") == "review":
        passes = int(state.get("passes") or 0)
        if passes > 0 and job.get("status") == "done":
            verified.append(f"review_converged ({passes} pass(es))")
    elif job.get("kind") == "triage":
        verdict = state.get("verdict")
        if verdict:
            verified.append(f"script_triage ({verdict})")

    # Deduplicate preserving order
    dedup_verified: list[str] = []
    for item in verified:
        if item not in dedup_verified:
            dedup_verified.append(item)

    return {
        "verified_steps": dedup_verified,
        "executed_on": executed_on,
    }


def prepare_job(
    job: Mapping[str, Any],
    *,
    targets: Mapping[str, workflow.TargetProfile] | None = None,
    targets_path: Path | str | None = None,
    upstream_records: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | Mapping[str, Any], workflow.RigorPlan]:
    """Prepare a queued job with optional rigor, target defaults, guardrails, and upstream context."""
    has_upstream = bool(upstream_records)
    if workflow.is_passthrough_job(job) and not has_upstream:
        return job, workflow.resolve_rigor(job, targets=targets, targets_path=targets_path)

    plan = workflow.resolve_rigor(job, targets=targets, targets_path=targets_path)
    out: dict[str, Any] = dict(job)

    exchange_block = format_upstream_exchange(upstream_records or ())
    if exchange_block:
        for field in ("prompt", "question"):
            if isinstance(out.get(field), str) and out[field].strip():
                if exchange_block not in out[field]:
                    out[field] = f"{exchange_block}\n\n{out[field]}"
                break

    for field in ("prompt", "question"):
        if isinstance(out.get(field), str) and out[field].strip():
            out[field] = workflow.apply_guardrails(out[field], out)
            break

    if plan.target is not None:
        out.setdefault("tool_profile", plan.target.tool_profile)
        if plan.target.oracle_flag != "none":
            out.setdefault("oracle_flag", plan.target.oracle_flag)

    if plan.active:
        out.setdefault("use_helpers", plan.use_helpers)
        out.setdefault("match_check", plan.use_match_check)
        out.setdefault("cross_check", plan.use_cross_check)
        out.setdefault("use_hardware_oracle", plan.use_hardware_oracle)

    return out, plan


def finalize_report(
    report_text: str,
    plan: workflow.RigorPlan,
    *,
    console_states: Mapping[str, str] | None = None,
    executed_on: str | None = None,
    verified: Sequence[str] | None = None,
    broken: Sequence[str] | None = None,
    not_assessed: Sequence[str] | None = None,
    notes: Sequence[str] | None = None,
    human_check_needed: bool | None = None,
    out_meta: dict[str, Any] | None = None,
) -> str:
    """Append a Handover Card footer to a saved job report when rigor is active."""
    if not plan.active:
        return report_text

    v_list = list(verified or ())
    b_list = list(broken or ())
    na_list = list(not_assessed or ())
    n_list = list(notes or ())

    if plan.use_hardware_oracle or executed_on:
        status, detail = workflow.assess_oracle_availability(
            plan.target,
            console_states=console_states,
            executed_on=executed_on,
        )
        if status == "verified" and detail:
            if detail not in v_list:
                v_list.append(detail)
        elif status == "partial" and detail:
            exec_label = f"{workflow.normalize_target_name(executed_on)} oracle (substitute)"
            if exec_label not in v_list:
                v_list.append(exec_label)
            if plan.target is not None:
                na_item = f"{plan.target.oracle_console} oracle (not run)"
                if na_item not in na_list:
                    na_list.append(na_item)
            if detail not in n_list:
                n_list.append(detail)
        elif status == "not_assessed" and detail:
            if detail not in na_list:
                na_list.append(detail)
    elif plan.effective_rigor == "full" and plan.target is not None and plan.target.oracle_console == "none":
        na_item = f"no hardware oracle for {plan.target.target}"
        if na_item not in na_list:
            na_list.append(na_item)
        if plan.target.fallback_warning and plan.target.fallback_warning not in n_list:
            n_list.append(plan.target.fallback_warning)

    if out_meta is not None:
        out_meta["hardware_status"] = "Not assessed" if na_list else ("verified" if v_list else "none")
        out_meta["not_assessed"] = list(na_list)
        out_meta["verified_steps"] = list(v_list)

    card = workflow.build_handover_card(
        plan,
        verified=v_list,
        broken=b_list,
        not_assessed=na_list,
        notes=n_list,
        human_check_needed=human_check_needed,
    )
    if not card:
        return report_text
    return f"{report_text.rstrip()}\n\n{card}"
