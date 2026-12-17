"""Auto-discovered garlic-queue extended module: native_oracle_net (NETORACLE)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.oracles.native_network_oracle import NativeNetworkOracleHub, OracleEndpoint

NAME = "native_oracle_net"
ABOUT = "Native network oracle probes & execution across X360, PS3, PC, PS4, PS5, PS2 & more."
REQUEST_WORD = "NETORACLE"
_TOOL_NAME = "native_network_oracle"


class PluginHelper(SuitePluginHelper):
    """Routes native oracle requests over private LAN while preserving strict silicon isolation."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        hub = NativeNetworkOracleHub()
        action = str(args.get("action", "health")).strip().lower()
        target = str(args.get("target", "pc_x86")).strip().lower()
        host = str(args.get("host", "127.0.0.1")).strip()
        port = int(args.get("port") or hub.default_port_for(target))
        ep = OracleEndpoint(target=target, host=host, port=port, api_key=str(args.get("api_key", "")))
        if action == "exec":
            return hub.exec_json(ep, dict(args.get("payload") or {}))
        return hub.probe_health(ep)


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Probe or run native instructions on Ethernet consoles & PC (strict silicon isolation).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "target": {"type": "string"},
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "payload": {"type": "object"},
            },
            "required": ["target", "host"],
        },
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
