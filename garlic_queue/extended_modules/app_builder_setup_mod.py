"""Auto-discovered garlic-queue extended module: app_builder_setup (SETUPBUILD)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.oracles.console_app_builder import ConsoleAppBuilder

NAME = "app_builder_setup"
ABOUT = "Console/PC app builder recipes & setup guides across 9+ consoles."
REQUEST_WORD = "SETUPBUILD"
_TOOL_NAME = "console_app_builder_guide"


class PluginHelper(SuitePluginHelper):
    """Exposes ConsoleAppBuilder setup guides and toolchain checks to garlic-queue."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        builder = ConsoleAppBuilder()
        target = str(args.get("target", "")).strip().lower()
        return builder.get_full_instructions(target) if target else builder.detect_toolchains()


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Console app builder recipe and setup guide (x360, ps3, ps4, ps5, ps2, xbox, wiiu, switch, pc).",
        "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
