"""Auto-discovered garlic-queue module plugin: symbol_slicer (SYMSLICE)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.console_expand.symbol_slicer import *  # noqa: F403,F401

NAME = "symbol_slicer"
ABOUT = "Token-budgeted function/xref context slicer (<=1500 tokens) & ReXGlue TOML."
REQUEST_WORD = "SYMSLICE"
_TOOL_NAME = "symbol_slice"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return SymbolSlicerEngine().export_rexglue_toml(args.get('functions', [{'entry':'0x82001000','name':'sub_82001000','size':64}]))


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Token-budgeted function/xref context slicer (<=1500 tokens) & ReXGlue TOML.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
