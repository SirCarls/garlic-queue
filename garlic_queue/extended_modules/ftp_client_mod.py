"""Auto-discovered garlic-queue extended module: ftp_client (FTPCLIENT)."""
from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.oracles.ftp_client_manager import CONSOLE_FTP_GUIDES

NAME = "ftp_client"
ABOUT = "Private-LAN 1-stream console FTP guides, directories & post-upload install steps."
REQUEST_WORD = "FTPCLIENT"
_TOOL_NAME = "console_ftp_guide"


class PluginHelper(SuitePluginHelper):
    """Exposes 1-stream private-LAN console FTP setup guides across consoles."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        cid = str(args.get("console", "")).strip().lower()
        if cid in CONSOLE_FTP_GUIDES:
            return asdict(CONSOLE_FTP_GUIDES[cid])
        return {k: v.default_port for k, v in CONSOLE_FTP_GUIDES.items()}


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Console FTP guide (default ports, safe remote directories, and post-upload steps).",
        "inputSchema": {"type": "object", "properties": {"console": {"type": "string"}}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
