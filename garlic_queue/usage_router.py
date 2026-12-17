"""Low-usage task & chat router for garlic-queue.

Routes prompts, CoD3/PPC decomp checks, and queue jobs to the cheapest
authoritative tier before consuming Antigravity/Claude or heavy local tokens:

  - tier0_oracle        : Deterministic Python helpers, ZIM grep, or console hardware oracle (0 LLM tokens).
  - tier1_local_fast    : Compact 9B non-thinking worker (`enable_thinking="off"`, cross-check off, <=2 modules).
  - tier2_local_deep    : Larger local context server (`main` 64K / `legion` 32K + optional ZIM relay).
  - tier3_cloud_escalate: Emits a compact Handover Card so cloud chats start with only verified facts.

Also guards Xbox 360 vs PS3 instruction semantics (e.g., 32-bit XER[CA]/CR0 carry ops
route to `x360` with `hold=True` when Xbox 360 hardware isn't online yet, instead of
misrouting to PS3 Cell PPU 64-bit mode).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Mapping

TIER0_ORACLE = "tier0_oracle"
TIER1_LOCAL_FAST = "tier1_local_fast"
TIER2_LOCAL_DEEP = "tier2_local_deep"
TIER3_CLOUD_ESCALATE = "tier3_cloud_escalate"

_PS3_OPS = frozenset({
    "fres", "frsqrte", "fctid", "fctidz", "fctiw", "fctiwz",
    "fmadds", "fmsubs", "fnmadds", "fnmsubs", "fdivs", "fsqrts", "frsp", "fsel",
    "vctsxs", "vctuxs", "vcfsx", "vcfux", "vmaxfp", "vminfp", "vcmpbfp",
    "vexptefp", "vlogefp", "sraw", "srawi", "vsl", "vsr",
})
_X360_CARRY_AND_HW_OPS = frozenset({
    "addc", "adde", "subfc", "subfe", "addic", "subfic", "addme", "addze", "subfme", "subfze",
    "xer[ca]", "xer", "vmx128", "lvlx", "lvrx", "stvlx", "stvrx", "dcbz128",
    "xex", "default.xex", "xenos", "r500", "pm4", "libxenon", "badavatar", "xeunshackle", "iptvhaxx",
})
_TOOL_ONLY_TERMS = frozenset({
    "ieee", "float32", "float64", "f32", "f64", "bitfield", "endian", "struct layout",
    "sizeof", "offsetof", "nid", "ordinal", "hex", "decode", "ftz", "smax", "denormal",
})
_KERNEL_ONLY_TERMS = frozenset({
    "lv2", "syscall", "cell_ok", "cell_einval", "cell_enomem", "cell_enosys",
    "sys_memory_allocate", "sys_fs_open", "sys_spu_initialize", "sys_prx_load_module",
    "xboxkrnl", "xboxkrnl.exe", "xam.xex", "ntstatus", "irql", "nv2a",
    "0x80010002", "0xc0000023", "0xc0000005", "0x700", "0x600", "0xf20",
})
_DEEP_TERMS = frozenset({
    "decomp", "decompile", "abi", "calling convention", "control flow", "stack frame",
    "vtable", "wikipedia", "stackoverflow", "zim", "cross-check", "multi-function",
})
_CLOUD_TERMS = frozenset({
    "architecture", "multi-file refactor", "design doc", "compiler bug", "pull request",
    "patch multiple", "antigravity", "claude",
})


def _tokens_set(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_.\[\]]+", text.lower()))


def compact_prompt_text(prompt: str, *, max_chars: int = 1600) -> str:
    """Collapse repeated blank space and cap prompt length to keep small local contexts fast."""
    cleaned = re.sub(r"[ \t]+", " ", prompt.strip())
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 32].rstrip() + "\n...[trimmed for low usage]"


@dataclass(frozen=True)
class RouteDecision:
    tier: str
    target_server: str
    target_console: str
    enable_thinking: str
    cross_check: bool
    rigor: str
    use_zim: bool
    hold_recommended: bool
    max_modules: int
    matched_helpers: tuple[str, ...]
    deterministic_cmd: str
    reason: str
    estimated_cloud_tokens_saved: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class UsageRouter:
    """OOP task & chat router prioritizing 0-token oracles and compact local models."""

    def __init__(self, settings: Any = None, *, console_ready: Mapping[str, bool] | None = None) -> None:
        self.settings = settings
        self.console_ready: dict[str, bool] = {"ps3": True, "x360": False, "ps4": True, "pc": True}
        if console_ready:
            for k, v in console_ready.items():
                self.console_ready[k.lower()] = bool(v)

    def _pick_servers(self) -> tuple[str, str]:
        """Return (fast_server_name, deep_server_name) from settings or portable defaults."""
        servers = getattr(self.settings, "servers", None) if self.settings is not None else None
        order = list(getattr(self.settings, "server_order", ()) or ()) if self.settings is not None else []
        if not isinstance(servers, Mapping) or not servers:
            return "laptop", "main"

        fast = order[0] if order else next(iter(servers))
        deep = fast
        best_ctx = -1
        for name, cfg in servers.items():
            ctx = int(getattr(cfg, "context_tokens", 0) or getattr(cfg, "context_length", 0) or 0)
            think = str(getattr(cfg, "enable_thinking", "") or "").lower()
            if think == "off":
                fast = name
            if ctx > best_ctx:
                best_ctx = ctx
                deep = name
        return fast, deep

    def route(
        self,
        prompt: str,
        *,
        target_console: str = "",
        prefer_offline: bool = True,
        x360_ready: bool | None = None,
    ) -> RouteDecision:
        low = prompt.lower()
        words = _tokens_set(prompt)
        fast_srv, deep_srv = self._pick_servers()
        x360_up = self.console_ready.get("x360", False) if x360_ready is None else bool(x360_ready)

        explicit = target_console.strip().lower()
        ps3_hit = sorted(words & _PS3_OPS)
        x360_hit = sorted(words & _X360_CARRY_AND_HW_OPS)
        tool_hit = sorted(words & _TOOL_ONLY_TERMS)

        # 1. Exact hardware oracle / carry-semantic separation (0 LLM tokens when deterministic)
        if explicit == "x360" or (x360_hit and explicit != "ps3"):
            helpers = tuple(dict.fromkeys([*x360_hit[:3], "x360_ordinals"]))
            cmd = f"garlic-queue oracle exec --on x360 --op {x360_hit[0]}" if x360_hit else "garlic-queue oracle status --on x360"
            return RouteDecision(
                tier=TIER0_ORACLE,
                target_server=fast_srv,
                target_console="x360",
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=False,
                hold_recommended=not x360_up,
                max_modules=1,
                matched_helpers=helpers,
                deterministic_cmd=cmd,
                reason="Xbox 360 32-bit CR0/XER[CA], VMX128, or XEX hardware rule (PS3 64-bit mode is NOT authoritative); stage held until 360 is online."
                if not x360_up
                else "Direct Xbox 360 hardware oracle check saves full LLM round-trip.",
                estimated_cloud_tokens_saved=1800,
            )

        if explicit == "ps3" and (ps3_hit or "oracle" in words):
            op = ps3_hit[0] if ps3_hit else "fres"
            return RouteDecision(
                tier=TIER0_ORACLE,
                target_server=fast_srv,
                target_console="ps3",
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=False,
                hold_recommended=not self.console_ready.get("ps3", True),
                max_modules=1,
                matched_helpers=tuple(dict.fromkeys([op, "ps3_spu_oracle"])),
                deterministic_cmd=f"garlic-queue oracle exec --on ps3 --op {op}",
                reason="PS3 Cell PPU/SPU scalar FPU & VMX oracle matches CoD3 rules directly (0 LLM tokens).",
                estimated_cloud_tokens_saved=1600,
            )

        if ps3_hit and ("compare" in words or "verify" in words or "exact" in words or len(prompt) < 180):
            op = ps3_hit[0]
            return RouteDecision(
                tier=TIER0_ORACLE,
                target_server=fast_srv,
                target_console="ps3",
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=False,
                hold_recommended=False,
                max_modules=1,
                matched_helpers=(op, "value_decode"),
                deterministic_cmd=f"garlic-queue oracle exec --on ps3 --op {op}",
                reason="Scalar FPU / VMX instruction query handled directly on PS3 oracle (0 LLM tokens).",
                estimated_cloud_tokens_saved=1500,
            )

        if (_tokens_set(prompt) & _KERNEL_ONLY_TERMS) and len(prompt) < 280 and not any(t in low for t in _DEEP_TERMS):
            ktgt = explicit or ("ps3" if any(k in low for k in ("lv2", "cell_", "sys_", "0x8001")) else ("xbox" if any(k in low for k in ("irql", "nv2a", "x86")) else "x360"))
            return RouteDecision(
                tier=TIER0_ORACLE,
                target_server=fast_srv,
                target_console=ktgt,
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=False,
                hold_recommended=False,
                max_modules=1,
                matched_helpers=("kernel_console_mod",),
                deterministic_cmd=f"garlic-queue tool kernel_lookup target={ktgt} query=...",
                reason="Deterministic PS3/Xbox 360/Original Xbox kernel lookup solved locally (0 LLM tokens).",
                estimated_cloud_tokens_saved=1400,
            )

        if tool_hit and len(prompt) < 240 and not any(t in low for t in _DEEP_TERMS):
            return RouteDecision(
                tier=TIER0_ORACLE,
                target_server=fast_srv,
                target_console=explicit or "pc",
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=False,
                hold_recommended=False,
                max_modules=1,
                matched_helpers=tuple(tool_hit[:3]),
                deterministic_cmd="garlic-queue tool value_decode mode=float value=0x3f800000 format=f32",
                reason="Deterministic math/NID/bitfield lookup solved locally by built-in tools (0 LLM tokens).",
                estimated_cloud_tokens_saved=1200,
            )

        # 2. Cloud escalation ONLY for genuine multi-file architecture / compiler blockers
        if not prefer_offline or (len(prompt) > 4000 and any(term in low for term in _CLOUD_TERMS)):
            return RouteDecision(
                tier=TIER3_CLOUD_ESCALATE,
                target_server=deep_srv,
                target_console=explicit or "pc",
                enable_thinking="on",
                cross_check=True,
                rigor="double",
                use_zim=True,
                hold_recommended=False,
                max_modules=4,
                matched_helpers=("compact_handover_card",),
                deterministic_cmd="",
                reason="Cross-file architecture or multi-module compiler issue: emit compact Handover Card before invoking cloud chat.",
                estimated_cloud_tokens_saved=600,
            )

        # 3. Deep local inference (PS4 64K / Legion 32K + ZIM) for complex decomp or long dumps
        if len(prompt) > 900 or any(term in low for term in _DEEP_TERMS):
            return RouteDecision(
                tier=TIER2_LOCAL_DEEP,
                target_server=deep_srv,
                target_console=explicit or "ps4",
                enable_thinking="off",
                cross_check=False,
                rigor="single",
                use_zim=("wikipedia" in low or "zim" in low or "stackoverflow" in low),
                hold_recommended=False,
                max_modules=3,
                matched_helpers=("zim" if "zim" in low else "decomp_ppc",),
                deterministic_cmd="",
                reason="Complex decomp/log task routed to high-context local server with cross-check disabled until final check.",
                estimated_cloud_tokens_saved=2400,
            )

        # 4. Default: fast local non-thinking pass with strict prompt & module budget
        return RouteDecision(
            tier=TIER1_LOCAL_FAST,
            target_server=fast_srv,
            target_console=explicit or ("ps3" if "ps3" in low else "laptop"),
            enable_thinking="off",
            cross_check=False,
            rigor="single",
            use_zim=False,
            hold_recommended=False,
            max_modules=2,
            matched_helpers=(),
            deterministic_cmd="",
            reason="Short focused query routed to fast 9B non-thinking local node with compact prompt/module budget.",
            estimated_cloud_tokens_saved=1400,
        )

    def compact_job_spec(
        self,
        prompt: str,
        decision: RouteDecision | None = None,
        *,
        hold: bool | None = None,
    ) -> dict[str, Any]:
        """Build a lean JobStore spec dictionary pre-tuned for low token & queue overhead."""
        dec = decision or self.route(prompt)
        actual_hold = dec.hold_recommended if hold is None else bool(hold)
        spec: dict[str, Any] = {
            "prompt": compact_prompt_text(prompt),
            "server": dec.target_server,
            "enable_thinking": dec.enable_thinking,
            "cross_check": dec.cross_check,
            "rigor": dec.rigor,
            "target": dec.target_console,
            "hold": actual_hold,
            "route_tier": dec.tier,
            "route_reason": dec.reason,
        }
        if dec.deterministic_cmd:
            spec["deterministic_cmd"] = dec.deterministic_cmd
        return spec

    def compact_handover_card(
        self,
        prompt: str,
        *,
        decision: RouteDecision | None = None,
        findings: list[str] | None = None,
        file_refs: list[str] | None = None,
    ) -> str:
        """Format a compact <=1200-char handover summary to paste into cloud chats without re-reading whole logs."""
        dec = decision or self.route(prompt)
        lines = [
            "=== GARLIC HANDOVER CARD (LOW-USAGE SUMMARY) ===",
            f"Tier: {dec.tier} | Target: {dec.target_console} | Server: {dec.target_server} | Hold: {dec.hold_recommended}",
            f"Reason: {dec.reason}",
            f"Goal: {compact_prompt_text(prompt, max_chars=260)}",
        ]
        if dec.deterministic_cmd:
            lines.append(f"Oracle/Tool cmd: {dec.deterministic_cmd}")
        if file_refs:
            lines.append("Files: " + ", ".join(file_refs[:6]))
        if findings:
            lines.append("Verified facts:")
            for item in findings[:5]:
                lines.append(f"- {compact_prompt_text(item, max_chars=160)}")
        return "\n".join(lines)[:1200]


def route_prompt(prompt: str, settings: Any = None, **kwargs: Any) -> RouteDecision:
    return UsageRouter(settings).route(prompt, **kwargs)


def compact_job_spec(prompt: str, settings: Any = None, **kwargs: Any) -> dict[str, Any]:
    return UsageRouter(settings).compact_job_spec(prompt, **kwargs)
