"""Auto-discovered garlic-queue module plugin: xenos_pm4 (XENOSPM4)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.hardware.xenos_gpu import *  # noqa: F403,F401

NAME = "xenos_pm4"
ABOUT = "Console-free Xbox 360 Xenos PM4 command decoder & DX10/11/12/Vulkan planner."
REQUEST_WORD = "XENOSPM4"
_TOOL_NAME = "xenos_pm4_plan"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return XenosCommandConverter().emit_target_plan(args.get('target_api', 'dx12'))


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Console-free Xbox 360 Xenos PM4 command decoder & DX10/11/12/Vulkan planner.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
