"""Auto-discovered garlic-queue module plugin: asset_inspector (ASSETINFO)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.hardware.asset_inspector import *  # noqa: F403,F401

NAME = "asset_inspector"
ABOUT = "Read-only <=64 KB header parser for XEX2, XBE, ELF, PS3 SELF, PKG, XWB, VAG."
REQUEST_WORD = "ASSETINFO"
_TOOL_NAME = "inspect_console_asset"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return ConsoleAssetInspector().inspect_file(args['path']) if args.get('path') else ConsoleAssetInspector().inspect_bytes(b'XEX2\x00\x00')


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Read-only <=64 KB header parser for XEX2, XBE, ELF, PS3 SELF, PKG, XWB, VAG.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
