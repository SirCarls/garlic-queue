"""Auto-discovered garlic-queue module plugin: diff_guard (DIFFGUARD)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.console_expand.diff_guard import *  # noqa: F403,F401

NAME = "diff_guard"
ABOUT = "No-regress diff guard catching dropped volatile/MMIO/hex offsets/keep/avoid."
REQUEST_WORD = "DIFFGUARD"
_TOOL_NAME = "diff_cpp_guard"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return LiftedCppDiffGuard().check_rewrite(args.get('before', ''), args.get('after', ''), keep=args.get('keep', []), avoid=args.get('avoid', []))


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "No-regress diff guard catching dropped volatile/MMIO/hex offsets/keep/avoid.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
