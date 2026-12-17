"""Auto-discovered garlic-queue extended module: ps4_model_switch (PS4MODEL)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_multi_tool, module_check
from garlic_suite.knowledge.ps4_model_switcher import FRIENDLY_MODEL_ALIASES, Ps4ModelSwitcher

NAME = "ps4_model_switch"
ABOUT = "Safe PS4 Garlic LLM Custom Fork (GRLCCST01) model switcher, RAM check, & voice killswitch."
REQUEST_WORD = "PS4MODEL"

_TOOL_ACTIONS = {
    "ps4_list_models": {"action": "list"},
    "ps4_switch_model": {"action": "switch"},
    "ps4_voice_killswitch": {"action": "voice"},
    "ps4_oracle_eval": {"action": "oracle"},
    "ps4_consoles_probe": {"action": "consoles"},
}


class PluginHelper(SuitePluginHelper):
    """Lists/switches models, queries /garlic/memory, built-in PS4 oracles, LAN console radar & voice killswitch."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        action = str(args.get("action", "aliases")).strip().lower()
        sw = Ps4ModelSwitcher()
        if action == "aliases":
            return {k: list(v) for k, v in FRIENDLY_MODEL_ALIASES.items()}
        host = str(args.get("host", "127.0.0.1"))
        port = int(args.get("port", 8080))
        if action == "list":
            return sw.list_custom_models(host, port)
        if action == "switch":
            return sw.switch_model(
                host,
                str(args.get("model", "")),
                port=port,
                wait_ready=bool(args.get("wait_ready", True)),
                force_if_busy=bool(args.get("force", False)),
            )
        if action == "voice":
            if args.get("toggle"):
                return sw.set_voice_killswitch(host, toggle=True, port=port)
            if "killed" in args:
                return sw.set_voice_killswitch(host, killed=bool(args["killed"]), port=port)
            return sw.get_voice_killswitch(host, port=port)
        if action == "memory":
            return sw.get_memory_stats(host, port=port)
        if action == "oracle":
            return sw.eval_builtin_oracle(
                host,
                str(args.get("op", "mem_budget")),
                fn=str(args.get("fn", "add")),
                a=args.get("a", 0),
                b=args.get("b", 0),
                c=args.get("c", 0),
                text=str(args.get("text", "")),
                port=port,
            )
        if action == "consoles":
            return sw.probe_lan_consoles(host, targets=args.get("targets"), port=port)
        raise ValueError(f"unknown action {action!r}; use aliases|list|switch|voice|memory|oracle|consoles")


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": "ps4_list_models",
        "description": "List installed embedded & FTP models on PS4 Garlic LLM and show active model.",
        "inputSchema": {
            "type": "object",
            "properties": {"host": {"type": "string"}, "port": {"type": "integer"}},
            "required": ["host"],
        },
    },
    {
        "name": "ps4_switch_model",
        "description": "Switch active model on PS4 Garlic LLM (aliases fast/coder/math/decomp/27b or slug).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "model": {"type": "string"},
                "wait_ready": {"type": "boolean"},
                "force": {"type": "boolean"},
            },
            "required": ["host", "model"],
        },
    },
    {
        "name": "ps4_voice_killswitch",
        "description": "Check or toggle the PS4 Voice & Hardware Mic Killswitch (sceAudioInClose).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "killed": {"type": "boolean"},
                "toggle": {"type": "boolean"},
            },
            "required": ["host"],
        },
    },
    {
        "name": "ps4_oracle_eval",
        "description": "Run built-in PS4 x86-64 IEEE754/ALU/CRC32/mem oracle on custom Garlic LLM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "op": {"type": "string"},
                "fn": {"type": "string"},
                "a": {"type": "number"},
                "b": {"type": "number"},
                "text": {"type": "string"},
            },
            "required": ["host", "op"],
        },
    },
    {
        "name": "ps4_consoles_probe",
        "description": "Probe RFC1918 LAN consoles (PS3/X360/PC/PS4) via PS4 Custom Garlic LLM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "targets": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["host"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_multi_tool(helper, _TOOL_ACTIONS, name, args)
