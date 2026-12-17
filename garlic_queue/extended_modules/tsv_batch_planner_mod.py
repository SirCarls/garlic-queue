#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: TSV Batch Validator, Dedup & Target Splitter (TSVPLAN).

100% pure Python standard library — drop directly into garlic-queue's ``modules/``
or ``garlic_queue/extended_modules/``, or run standalone:
    python3 -I tsv_batch_planner_mod.py --self-test

Validates .tsv decomp/oracle batches, computes deterministic SHA-256 deduplication keys,
splits rows by console target (keeping x360/ps3/ps2/pc_x86/ps4 strictly isolated),
extracts 'Not assessed' replay subsets, detects 100% raw-math passthrough rows, and
estimates 4K-8K PS4 Garlic-LLM prompt budgets.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

NAME = "TSV Batch Planner"
ABOUT = "Validate, SHA-256 dedup, target-split & replay-filter .tsv oracle/LLM queues."
REQUEST_WORD = "TSVPLAN"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(
            r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$"
        )

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
            "you get the result back and can then answer or use it again. If you don't need it, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        req = match.group(1).strip().strip('`*"').strip() if match else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return request[:80]

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


@dataclass(frozen=True)
class BatchRow:
    """Normalized TSV batch row with deterministic SHA-256 fingerprint."""

    line_no: int
    target: str
    op_or_task: str
    payload: str
    status: str
    raw_math_passthrough: bool
    dedup_key: str


class TsvBatchPlanner:
    """Pure-stdlib validator, deduplicator, and target-isolating splitter for .tsv queues."""

    TARGET_ALIASES: dict[str, str] = {
        "x360": "x360",
        "xbox360": "x360",
        "360": "x360",
        "ps3": "ps3",
        "ps2": "ps2",
        "ps4": "ps4",
        "ps5": "ps5",
        "pc": "pc_x86",
        "pc_x86": "pc_x86",
        "host": "pc_x86",
        "xbox": "xbox",
        "ogxbox": "xbox",
        "wiiu": "wiiu",
        "switch": "switch",
    }

    @classmethod
    def normalize_target(cls, raw: str) -> str:
        key = raw.strip().lower()
        if key not in cls.TARGET_ALIASES:
            known = ", ".join(sorted(set(cls.TARGET_ALIASES.values())))
            raise ValueError(f"unknown target {raw!r}; expected one of: {known}")
        return cls.TARGET_ALIASES[key]

    @classmethod
    def _fingerprint(cls, target: str, op_or_task: str, payload: str) -> str:
        norm = f"{target}|{op_or_task.strip().lower()}|{' '.join(payload.split())}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    @classmethod
    def _is_raw_math_passthrough(cls, payload: str) -> bool:
        low = payload.lower()
        has_oracle = "oracle_exec" in low or low.startswith("op=")
        has_workflow = any(k in low for k in ("rigor=", "keep=", "avoid="))
        return has_oracle and not has_workflow

    @classmethod
    def parse_and_validate(cls, tsv_text: str) -> dict[str, Any]:
        if len(tsv_text) > 256_000:
            raise ValueError("TSV input exceeds 256 KB safety limit")
        rows: list[BatchRow] = []
        warnings: list[str] = []
        for idx, raw_line in enumerate(tsv_text.splitlines(), 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            cols = raw_line.split("\t")
            if idx == 1 and cols[0].strip().lower() in ("target", "console"):
                continue
            if len(cols) < 3:
                warnings.append(f"line {idx}: expected at least 3 tab-separated columns (target, task, payload)")
                continue
            try:
                target = cls.normalize_target(cols[0])
            except ValueError as exc:
                warnings.append(f"line {idx}: {exc}")
                continue
            task = cols[1].strip()
            payload = cols[2].strip()
            status = cols[3].strip() if len(cols) >= 4 and cols[3].strip() else "queued"
            if not task or not payload:
                warnings.append(f"line {idx}: empty task or payload")
                continue
            rows.append(
                BatchRow(
                    line_no=idx,
                    target=target,
                    op_or_task=task,
                    payload=payload,
                    status=status,
                    raw_math_passthrough=cls._is_raw_math_passthrough(payload),
                    dedup_key=cls._fingerprint(target, task, payload),
                )
            )
        return {"rows": rows, "warnings": warnings}

    @classmethod
    def dedup_and_split(cls, tsv_text: str, *, only_not_assessed: bool = False) -> dict[str, Any]:
        parsed = cls.parse_and_validate(tsv_text)
        seen: set[str] = set()
        by_target: dict[str, list[dict[str, Any]]] = {}
        duplicates = 0
        passthrough_kept = 0
        for r in parsed["rows"]:
            if only_not_assessed and r.status.lower() != "not assessed":
                continue
            if r.raw_math_passthrough:
                passthrough_kept += 1
            elif r.dedup_key in seen:
                duplicates += 1
                continue
            else:
                seen.add(r.dedup_key)
            by_target.setdefault(r.target, []).append(
                {
                    "line": r.line_no,
                    "task": r.op_or_task,
                    "payload": r.payload,
                    "status": r.status,
                    "passthrough": r.raw_math_passthrough,
                    "dedup_key": r.dedup_key,
                    "est_tokens": max(1, len(r.payload) // 3),
                }
            )
        return {
            "valid_rows": len(parsed["rows"]),
            "unique_scheduled": sum(len(v) for v in by_target.values()),
            "duplicates_dropped": duplicates,
            "raw_math_passthrough_preserved": passthrough_kept,
            "targets": {k: len(v) for k, v in sorted(by_target.items())},
            "warnings": parsed["warnings"],
            "buckets": by_target,
        }


def _solve_line(request: str) -> str:
    text = request.strip()
    if text.startswith("{"):
        d = json.loads(text)
        res = TsvBatchPlanner.dedup_and_split(
            str(d.get("tsv", "")),
            only_not_assessed=bool(d.get("only_not_assessed", False)),
        )
        res.pop("buckets", None)
        return json.dumps(res, separators=(",", ":"))
    res = TsvBatchPlanner.dedup_and_split(text.replace("\\t", "\t").replace("\\n", "\n"))
    res.pop("buckets", None)
    return json.dumps(res, separators=(",", ":"))


HOW = '`TSVPLAN: {"tsv":"x360\\taddc\\tORACLE_EXEC: addc ra=1 rb=2\\tNot assessed"}` validates, deduplicates & splits .tsv batches'


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=3)


TOOLS = [
    {
        "name": "tsv_validate_batch",
        "description": "Validate a .tsv oracle/LLM batch with line-numbered warnings and raw-math passthrough checks.",
        "inputSchema": {
            "type": "object",
            "properties": {"tsv": {"type": "string"}},
            "required": ["tsv"],
        },
    },
    {
        "name": "tsv_dedup_and_split",
        "description": "SHA-256 deduplicate and split a .tsv queue by console target (preserving raw-math passthrough & Not assessed replay).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tsv": {"type": "string"},
                "only_not_assessed": {"type": "boolean"},
            },
            "required": ["tsv"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    tsv = str(args.get("tsv", ""))
    if name == "tsv_validate_batch":
        p = TsvBatchPlanner.parse_and_validate(tsv)
        return {
            "valid_rows": len(p["rows"]),
            "warnings": p["warnings"],
            "targets": sorted({r.target for r in p["rows"]}),
        }
    if name == "tsv_dedup_and_split":
        return TsvBatchPlanner.dedup_and_split(tsv, only_not_assessed=bool(args.get("only_not_assessed", False)))
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        sample = (
            "target\ttask\tpayload\tstatus\n"
            "x360\taddc\tORACLE_EXEC: addc ra=1 rb=2\tNot assessed\n"
            "x360\taddc\tORACLE_EXEC: addc ra=1 rb=2\tNot assessed\n"
            "ps3\tqa\trigors=std check SPU\tqueued\n"
            "ps3\tqa\trigors=std check SPU\tqueued\n"
        )
        res = TsvBatchPlanner.dedup_and_split(sample)
        assert res["raw_math_passthrough_preserved"] == 2
        assert res["duplicates_dropped"] == 1
        assert res["targets"] == {"ps3": 1, "x360": 2}
        print("TSVPLAN_SELFTEST_OK")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
