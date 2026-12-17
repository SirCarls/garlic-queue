"""Auto-discovered garlic-queue module plugin: crypto_math (CRYPTO)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.crypto_math.algorithms import *  # noqa: F403,F401

NAME = "crypto_math"
ABOUT = "Pure-stdlib CRC32, FNV-1a, Murmur3, RC4, XTEA, entropy & magic-div solver."
REQUEST_WORD = "CRYPTO"
_TOOL_NAME = "crypto_magic_div"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        return CryptoMathSuite().solve_magic_unsigned_div32(int(str(args.get('magic', '0xCCCCCCCD')), 0), int(args.get('shift', 3)))


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Pure-stdlib CRC32, FNV-1a, Murmur3, RC4, XTEA, entropy & magic-div solver.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
