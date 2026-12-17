"""Auto-discovered garlic-queue module plugin: console_expand (CONEXPAND)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.console_expand.micro_sequence import *  # noqa: F403,F401

NAME = "console_expand"
ABOUT = "Bounded 1-8 op PPC 32-bit X360 vs 64-bit PS3 carry micro-sequence evaluator."
REQUEST_WORD = "CONEXPAND"
_TOOL_NAME = "console_micro_seq"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return MicroSequenceModule().evaluate(args.get('target', 'x360'), args.get('ops', [{'op':'addc','a':0xFFFFFFFF,'b':1}]))


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Bounded 1-8 op PPC 32-bit X360 vs 64-bit PS3 carry micro-sequence evaluator.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
