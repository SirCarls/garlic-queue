"""Deterministic Cross-App SHA-256 Queue Deduplicator & Selective 'Not assessed' Replay Builder.

Pure Python standard library — drop-in module for garlic-queue.

- Computes stable SHA-256 `dedup_key` across normalized target, op/mode, label, inputs, and keep/avoid.
- Prevents repeated overnight .tsv rows, multi-tab submissions, or retries from duplicating finished work.
- Extracts unique `Not assessed` jobs into a clean user-driven replay queue (`hold=False`, `status="queued"`)
  for when Xbox 360 (`--on x360`), PS3 (`--on ps3`), or PS2 hardware comes online.
- Leaves raw-math passthrough jobs untouched.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence


def _norm_str(val: Any) -> str:
    return " ".join(str(val or "").strip().split())


def _norm_list(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        items = [x.strip() for x in val.split(",") if x.strip()]
    elif isinstance(val, (list, tuple, set)):
        items = [str(x).strip() for x in val if str(x).strip()]
    else:
        items = [str(val).strip()]
    return sorted(set(items))


def compute_dedup_key(item: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest representing a queue/oracle item's semantic identity."""
    target = _norm_str(item.get("target") or item.get("console") or "unspecified").lower()
    op = _norm_str(item.get("op") or item.get("mode") or item.get("kind") or "qa").lower()
    label = _norm_str(item.get("label") or item.get("symbol") or item.get("name") or "")
    inputs = item.get("inputs")
    if isinstance(inputs, Mapping):
        norm_inputs: Any = {str(k).strip().lower(): inputs[k] for k in sorted(inputs)}
    elif isinstance(inputs, (list, tuple)):
        norm_inputs = list(inputs)
    else:
        norm_inputs = _norm_str(inputs if inputs is not None else item.get("prompt") or "")

    canonical = {
        "target": target,
        "op": op,
        "label": label,
        "inputs": norm_inputs,
        "keep": _norm_list(item.get("keep")),
        "avoid": _norm_list(item.get("avoid")),
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class DedupSummary:
    total_input: int
    unique_kept: int
    duplicates_dropped: int
    already_completed_skipped: int


def deduplicate_items(
    items: Iterable[Mapping[str, Any]],
    *,
    completed_keys: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], DedupSummary]:
    """Deduplicate queue items in stable order, skipping any key already completed."""
    done = set(str(k) for k in completed_keys if k)
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    total = 0
    dups = 0
    skipped_done = 0

    for raw in items:
        total += 1
        entry = dict(raw)
        key = str(entry.get("dedup_key") or compute_dedup_key(entry))
        entry["dedup_key"] = key
        if key in done:
            skipped_done += 1
            continue
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        unique.append(entry)

    return unique, DedupSummary(
        total_input=total,
        unique_kept=len(unique),
        duplicates_dropped=dups,
        already_completed_skipped=skipped_done,
    )


def _is_not_assessed(item: Mapping[str, Any]) -> bool:
    for field in ("hardware_status", "status", "verdict", "result"):
        val = str(item.get(field) or "").strip().lower()
        if "not assessed" in val or val == "not_assessed":
            return True
    return False


def extract_not_assessed_replay(
    items: Sequence[Mapping[str, Any]],
    *,
    target_filter: str = "",
) -> list[dict[str, Any]]:
    """Build a deduplicated user-triggered replay list of items stamped 'Not assessed'."""
    want_target = str(target_filter or "").strip().lower()
    completed_keys = {
        str(it.get("dedup_key") or compute_dedup_key(it))
        for it in items
        if str(it.get("status") or "").strip().lower() in ("done", "verified", "passed")
        and not _is_not_assessed(it)
    }
    candidates: list[dict[str, Any]] = []
    for it in items:
        if not _is_not_assessed(it):
            continue
        tgt = _norm_str(it.get("target") or it.get("console") or "").lower()
        if want_target and tgt != want_target:
            continue
        replay_item = dict(it)
        replay_item["status"] = "queued"
        replay_item["hold"] = False
        replay_item["replay_reason"] = "Replaying prior 'Not assessed' hardware item"
        candidates.append(replay_item)

    deduped, _ = deduplicate_items(candidates, completed_keys=completed_keys)
    return deduped
