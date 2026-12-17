"""Resumable multi-test oracle batch task for garlic-queue."""
from __future__ import annotations

from typing import Any

from .. import oracle_runner
from ..client import ServerUnavailable


def start(spec: dict[str, Any]) -> dict[str, Any]:
    raw_tests = spec.get("tests") or spec.get("cases") or []
    if not isinstance(raw_tests, list) or not raw_tests:
        raise ValueError("oracle_batch requires a non-empty 'tests' list")
    normalized = [
        {
            "test_id": c.test_id,
            "op": c.op,
            "operands": c.operands,
            "imm": c.imm,
            "on": c.on,
            "expected": c.expected,
            "tags": list(c.tags),
        }
        for c in (oracle_runner.OracleTestCase.from_dict(item, i) for i, item in enumerate(raw_tests))
    ]
    return {
        "tests": normalized,
        "results": {},
        "chunk_size": max(1, int(spec.get("chunk_size", 4))),
        "status": "open",
    }


def step(state: dict[str, Any], llm: Any) -> None:
    settings = getattr(llm, "settings", None)
    cases = [oracle_runner.OracleTestCase.from_dict(c, i) for i, c in enumerate(state["tests"])]
    results: dict[str, dict[str, Any]] = state.setdefault("results", {})
    pending = [c for c in cases if c.test_id not in results]

    if not pending:
        _finalize_state(state)
        return

    chunk = pending[: max(1, int(state.get("chunk_size", 4)))]
    runner = oracle_runner.MultiOracleRunner(settings)
    outcomes = runner.run_suite(chunk, max_workers=2)

    all_retryable = bool(outcomes) and all(o.retryable for o in outcomes)
    for out in outcomes:
        if not out.retryable:
            results[out.test_id] = out.to_dict()

    if all_retryable:
        raise ServerUnavailable(outcomes[0].error or "console oracle temporarily unavailable")

    if len(results) >= len(cases):
        _finalize_state(state)


def _finalize_state(state: dict[str, Any]) -> None:
    vals = list(state.get("results", {}).values())
    if any(v.get("status") == "error" for v in vals):
        state["status"] = "unsure"
    else:
        state["status"] = "done"


def on_retry(state: dict[str, Any]) -> None:
    results = state.get("results") or {}
    state["results"] = {tid: r for tid, r in results.items() if r.get("status") == "passed"}
    state["status"] = "open"


def report(state: dict[str, Any]) -> str:
    tests = state.get("tests") or []
    results = state.get("results") or {}
    passed = sum(1 for r in results.values() if r.get("status") == "passed")
    failed = sum(1 for r in results.values() if r.get("status") in ("failed", "diverged"))
    errors = sum(1 for r in results.values() if r.get("status") in ("error", "not_assessed"))
    lines = [
        f"## Oracle Test Suite Summary ({len(results)}/{len(tests)} completed)",
        f"- **Passed:** {passed} | **Failed/Diverged:** {failed} | **Errors/Not assessed:** {errors}",
        "",
        "| Test ID | Op | Consoles | Status | Details |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in tests:
        tid = item["test_id"]
        res = results.get(tid)
        if not res:
            lines.append(f"| `{tid}` | `{item['op']}` | - | pending | not yet run |")
            continue
        cons = ", ".join(res.get("consoles_used") or ()) or "-"
        detail = "; ".join(res.get("mismatches") or ()) or (res.get("error") or "ok")
        lines.append(f"| `{tid}` | `{item['op']}` | {cons} | **{res['status']}** | {detail} |")
    return "\n".join(lines) + "\n"
