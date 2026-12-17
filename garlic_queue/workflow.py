"""Opt-in OOP workflow helpers for garlic-queue (rigor presets, target registry, guardrails, handover cards).

Design guarantees:
- Strictly opt-in: jobs without `rigor`, `keep`, or `avoid` keys stay 100% passthrough so
  raw-math queues, direct `ORACLE_EXEC` loops, and legacy MCP calls behave byte-for-byte
  identically to before.
- Small-LLM safe: guardrails are capped to a few short lines, and Handover Cards are
  formatted ONLY for saved reports (`data/reports/*.md`), never injected into model context.
- Pure standard library: zero third-party dependencies.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

RIGOR_LEVELS: tuple[str, ...] = ("minimal", "standard", "full")

TARGET_ALIASES: dict[str, str] = {
    "xbox": "xbox",
    "og_xbox": "xbox",
    "ogxbox": "xbox",
    "original_xbox": "xbox",
    "xbe": "xbox",
    "x360": "x360",
    "360": "x360",
    "xbox360": "x360",
    "xbox_360": "x360",
    "xenon": "x360",
    "xex": "x360",
    "ps3": "ps3",
    "cell": "ps3",
    "ppu": "ps3",
    "ps3_ppu": "ps3",
    "playstation3": "ps3",
    "ps2": "ps2",
    "r5900": "ps2",
    "ee": "ps2",
    "playstation2": "ps2",
    "ps4": "ps4",
    "orbis": "ps4",
    "jaguar": "ps4",
    "playstation4": "ps4",
    "pc": "pc_x86",
    "pc_x86": "pc_x86",
    "x86_64": "pc_x86",
    "host": "pc_x86",
}

# Patterns that signal math-, SIMD-, rounding-, or carry-critical routines where
# small-model guesses must escalate to full verification when rigor is enabled.
# Uses (?<![A-Za-z0-9_]) / (?![A-Za-z0-9_]) so record-form trailing dots (addc., addic.,
# rlwinm., srawi., cntlzw.) match cleanly even when followed by whitespace.
_MATH_CRITICAL_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("vmx128", re.compile(r"\bvmx128\b", re.IGNORECASE)),
    ("vpkd3d/vupkd3d", re.compile(r"\bv(?:u)?pkd3d\b", re.IGNORECASE)),
    ("fmadd/fmsub", re.compile(r"\bfn?m(?:add|sub)s?\b", re.IGNORECASE)),
    ("rlwinm./rlwnm.", re.compile(r"(?<![A-Za-z0-9_])rlw(?:inm|nm|imi)\.(?![A-Za-z0-9_])", re.IGNORECASE)),
    (
        "ppc-carry",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:addc|adde|addic|addme|addze|subfc|subfe|subfic|subfme|subfze)o?\.?(?![A-Za-z0-9_])",
            re.IGNORECASE,
        ),
    ),
    ("ppc-record-shift", re.compile(r"(?<![A-Za-z0-9_])(?:srawi|cntlzw)\.(?![A-Za-z0-9_])", re.IGNORECASE)),
    ("cell-spu", re.compile(r"\b(?:cell_spu|spu_fma|spu_fms|spu_fnms|spu_fa|spu_fs|spu_fm)\b", re.IGNORECASE)),
    ("ps2-vu", re.compile(r"\b(?:vu0|vu1|r5900|xgkick|clipw)\b", re.IGNORECASE)),
    ("x87", re.compile(r"\b(?:x87|fsin|fcos|fpatan|fptan|fyl2x|f2xm1)\b", re.IGNORECASE)),
    ("x87-cw", re.compile(r"\b0x(?:027f|007f|0e7f)\b", re.IGNORECASE)),
    ("ieee-edge", re.compile(r"\b(?:snan|qnan|denormal|subnormal)\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class TargetProfile:
    """Single row from `garlic_queue/data/targets.tsv`."""

    target: str
    display_name: str
    arch: str
    endian: str
    tool_profile: str
    binary_format: str
    oracle_flag: str
    oracle_console: str
    cr0_width: int
    carry_mode: str
    fallback_warning: str


@dataclass(frozen=True)
class RigorPlan:
    """Resolved execution & verification plan for a single queued job."""

    active: bool
    requested_rigor: str | None
    effective_rigor: str | None
    escalated: bool
    escalation_reasons: tuple[str, ...]
    use_helpers: bool
    use_match_check: bool
    use_cross_check: bool
    use_hardware_oracle: bool
    target: TargetProfile | None
    allow_offline_degrade: bool = True


class WorkflowRigorEngine:
    """OOP coordinator for target lookup, rigor escalation, guardrails, and Handover Cards."""

    def __init__(self, targets_path: Path | str | None = None) -> None:
        self.targets_path = Path(targets_path) if targets_path is not None else default_targets_path()
        self._targets_cache: dict[str, TargetProfile] | None = None

    def targets(self) -> dict[str, TargetProfile]:
        if self._targets_cache is None:
            self._targets_cache = load_targets(self.targets_path)
        return self._targets_cache

    def resolve(self, job: Mapping[str, Any]) -> RigorPlan:
        return resolve_rigor(job, targets=self.targets())


def default_targets_path() -> Path:
    """Return the default location of `targets.tsv` inside the package."""
    return Path(__file__).resolve().parent / "data" / "targets.tsv"


def load_targets(path: Path | str | None = None) -> dict[str, TargetProfile]:
    """Load console target profiles from `targets.tsv`."""
    tsv_path = Path(path) if path is not None else default_targets_path()
    profiles: dict[str, TargetProfile] = {}
    with tsv_path.open("r", encoding="utf-8", newline="") as handle:
        filtered = (line for line in handle if line.strip() and not line.lstrip().startswith("#"))
        reader = csv.DictReader(filtered, delimiter="\t")
        for row in reader:
            key = (row.get("target") or "").strip().lower()
            if not key:
                continue
            profiles[key] = TargetProfile(
                target=key,
                display_name=(row.get("display_name") or key).strip(),
                arch=(row.get("arch") or "").strip(),
                endian=(row.get("endian") or "").strip().lower(),
                tool_profile=(row.get("tool_profile") or key).strip().lower(),
                binary_format=(row.get("binary_format") or "").strip().lower(),
                oracle_flag=(row.get("oracle_flag") or "none").strip(),
                oracle_console=(row.get("oracle_console") or "none").strip().lower(),
                cr0_width=int((row.get("cr0_width") or "32").strip()),
                carry_mode=(row.get("carry_mode") or "").strip(),
                fallback_warning=(row.get("fallback_warning") or "").strip(),
            )
    return profiles


def normalize_target_name(name: str | None) -> str | None:
    """Normalize a console target name or alias (e.g. 'xbox360' -> 'x360')."""
    if not name:
        return None
    cleaned = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    return TARGET_ALIASES.get(cleaned, cleaned)


def get_target(
    name: str | None,
    targets: Mapping[str, TargetProfile] | None = None,
    path: Path | str | None = None,
) -> TargetProfile | None:
    """Look up a `TargetProfile` by canonical name or alias."""
    norm = normalize_target_name(name)
    if not norm:
        return None
    table = targets if targets is not None else load_targets(path)
    return table.get(norm)


def detect_math_critical(text: str) -> list[str]:
    """Return sorted unique math/SIMD/carry markers found in `text`."""
    if not text:
        return []
    hits = [label for label, pattern in _MATH_CRITICAL_SPECS if pattern.search(text)]
    return sorted(set(hits))


def is_passthrough_job(job: Mapping[str, Any]) -> bool:
    """Return True when a job does not opt into rigor or keep/avoid guardrails.

    Raw-math queues and legacy jobs always satisfy this so their prompts, routing,
    and reports remain byte-for-byte unchanged.
    """
    rigor = (job.get("rigor") or "").strip() if isinstance(job.get("rigor"), str) else job.get("rigor")
    has_keep = bool(job.get("keep"))
    has_avoid = bool(job.get("avoid"))
    return not rigor and not has_keep and not has_avoid


def _collect_scan_text(job: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for field in ("prompt", "question", "source", "code", "function", "title"):
        val = job.get(field)
        if isinstance(val, str) and val:
            parts.append(val)
    state = job.get("state")
    if isinstance(state, Mapping):
        for field in ("prompt", "question", "original", "goal"):
            val = state.get(field)
            if isinstance(val, str) and val:
                parts.append(val)
    tags = job.get("tags")
    if isinstance(tags, Sequence) and not isinstance(tags, (str, bytes)):
        parts.extend(str(t) for t in tags if t)
    return "\n".join(parts)


def resolve_rigor(
    job: Mapping[str, Any],
    targets: Mapping[str, TargetProfile] | None = None,
    targets_path: Path | str | None = None,
) -> RigorPlan:
    """Resolve one-knob rigor (`minimal` / `standard` / `full`) for a job."""
    raw_rigor = job.get("rigor")
    target = get_target(job.get("target"), targets=targets, path=targets_path) if job.get("target") else None

    if raw_rigor is None or (isinstance(raw_rigor, str) and not raw_rigor.strip()):
        return RigorPlan(
            active=False,
            requested_rigor=None,
            effective_rigor=None,
            escalated=False,
            escalation_reasons=(),
            use_helpers=False,
            use_match_check=False,
            use_cross_check=False,
            use_hardware_oracle=False,
            target=target,
            allow_offline_degrade=not bool(job.get("strict_oracle", False)),
        )

    requested = str(raw_rigor).strip().lower()
    if requested not in RIGOR_LEVELS:
        raise ValueError(f"Unknown rigor level {raw_rigor!r}; expected one of {', '.join(RIGOR_LEVELS)}")

    effective = requested
    reasons: tuple[str, ...] = ()
    escalated = False

    if job.get("auto_escalate", True) and requested != "full":
        hits = detect_math_critical(_collect_scan_text(job))
        if hits:
            effective = "full"
            escalated = True
            reasons = tuple(hits)

    if effective == "minimal":
        use_helpers = False
        use_match_check = False
        use_cross_check = False
        use_hardware_oracle = False
    elif effective == "standard":
        use_helpers = True
        use_match_check = True
        use_cross_check = False
        use_hardware_oracle = False
    else:
        use_helpers = True
        use_match_check = True
        use_cross_check = True
        use_hardware_oracle = True if target is None else (target.oracle_console != "none")

    return RigorPlan(
        active=True,
        requested_rigor=requested,
        effective_rigor=effective,
        escalated=escalated,
        escalation_reasons=reasons,
        use_helpers=use_helpers,
        use_match_check=use_match_check,
        use_cross_check=use_cross_check,
        use_hardware_oracle=use_hardware_oracle,
        target=target,
        allow_offline_degrade=not bool(job.get("strict_oracle", False)),
    )


def format_guardrails(
    keep: Sequence[str] | None = None,
    avoid: Sequence[str] | None = None,
    *,
    max_items: int = 4,
    max_item_chars: int = 120,
) -> str:
    """Format a compact keep/avoid block tuned for 4K-8K local LLM context windows."""
    def _clean(items: Sequence[str] | None) -> list[str]:
        if not items:
            return []
        out: list[str] = []
        for raw in items:
            text = " ".join(str(raw).split())
            if not text:
                continue
            if len(text) > max_item_chars:
                text = text[: max_item_chars - 1].rstrip() + "…"
            out.append(text)
            if len(out) >= max_items:
                break
        return out

    keep_clean = _clean(keep)
    avoid_clean = _clean(avoid)
    if not keep_clean and not avoid_clean:
        return ""

    lines = ["Constraints:"]
    if keep_clean:
        lines.append("- Keep: " + "; ".join(keep_clean))
    if avoid_clean:
        lines.append("- Avoid: " + "; ".join(avoid_clean))
    return "\n".join(lines)


def apply_guardrails(prompt: str, job: Mapping[str, Any]) -> str:
    """Append compact keep/avoid guardrails to `prompt`, or return `prompt` verbatim if unset."""
    block = format_guardrails(job.get("keep"), job.get("avoid"))
    if not block or block in prompt:
        return prompt
    return f"{prompt.rstrip()}\n\n{block}"


def assess_oracle_availability(
    target: TargetProfile | None,
    console_states: Mapping[str, str] | None = None,
    executed_on: str | None = None,
) -> tuple[str, str | None]:
    """Classify hardware oracle verification status without crashing offline batches."""
    states = {k.lower(): str(v).strip().lower() for k, v in (console_states or {}).items()}
    exec_console = normalize_target_name(executed_on) if executed_on else None

    if target is None:
        if exec_console:
            return ("verified", f"{exec_console} oracle")
        if not states:
            return ("not_assessed", "hardware oracle (not run)")
        summary = ", ".join(f"{k} ({v})" for k, v in sorted(states.items()))
        return ("not_assessed", f"hardware oracle ({summary})")

    if target.oracle_console == "none":
        return ("not_assessed", f"no hardware oracle for {target.target}")

    if exec_console == target.oracle_console:
        return ("verified", f"{target.oracle_console} oracle")

    if exec_console and exec_console != target.oracle_console:
        note = target.fallback_warning or (
            f"Ran on {exec_console} instead of {target.oracle_console}; verify on real {target.display_name}."
        )
        return ("partial", note)

    state = states.get(target.oracle_console, "offline")
    return ("not_assessed", f"{target.oracle_console} oracle ({state})")


def build_handover_card(
    plan: RigorPlan,
    *,
    verified: Sequence[str] | None = None,
    broken: Sequence[str] | None = None,
    not_assessed: Sequence[str] | None = None,
    notes: Sequence[str] | None = None,
    human_check_needed: bool | None = None,
) -> str:
    """Build a compact 4-5 line Handover Card footer for saved job reports."""
    if not plan.active:
        return ""

    v_list = [str(x).strip() for x in (verified or ()) if str(x).strip()]
    b_list = [str(x).strip() for x in (broken or ()) if str(x).strip()]
    na_list = [str(x).strip() for x in (not_assessed or ()) if str(x).strip()]
    n_list = [str(x).strip() for x in (notes or ()) if str(x).strip()]

    header_parts = [f"rigor: {plan.effective_rigor}"]
    if plan.target is not None:
        header_parts.append(f"target: {plan.target.target}")
    if plan.escalated and plan.escalation_reasons:
        header_parts.append("auto-escalated: " + ", ".join(plan.escalation_reasons))

    needs_human = human_check_needed if human_check_needed is not None else bool(b_list or na_list or n_list)
    human_str = "yes" if needs_human else "no"
    if n_list:
        human_str = f"{human_str} — {'; '.join(n_list)}"

    lines = [
        "---",
        f"**Handover Card** (`{' | '.join(header_parts)}`)",
        f"- **Verified:** {', '.join(v_list) if v_list else 'none'}",
        f"- **Broken / Missing:** {', '.join(b_list) if b_list else 'none'}",
        f"- **Not assessed:** {', '.join(na_list) if na_list else 'none'}",
        f"- **Human check needed:** {human_str}",
    ]
    return "\n".join(lines) + "\n"
