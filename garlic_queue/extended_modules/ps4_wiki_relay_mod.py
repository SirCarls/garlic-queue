"""Auto-discovered garlic-queue extended module: ps4_wiki_relay (PS4WIKI)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.paths_27key import PortablePathRegistry
from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.knowledge.ps4_wiki_relay import PS4_WIKI_ONLY_SYSTEM_PROMPT, Ps4GarlicWikiRelay, Ps4RelayConfig

NAME = "ps4_wiki_relay"
ABOUT = "Strict PS4 Garlic-LLM Wikipedia-only clarification relay health & prompt helper."
REQUEST_WORD = "PS4WIKI"
_TOOL_NAME = "ps4_wiki_relay_health"


class PluginHelper(SuitePluginHelper):
    """Checks PS4 Garlic-LLM /health or relays strict Wikipedia-only clarification cleanly."""

    word = REQUEST_WORD
    about = ABOUT

    def prompt(self) -> str:
        return PS4_WIKI_ONLY_SYSTEM_PROMPT[:800]

    def evaluate(self, args: dict[str, Any]) -> Any:
        host = str(args.get("host", "127.0.0.1"))
        port = int(args.get("port", 8080))
        zpaths = args.get("zim_paths")
        if not zpaths:
            zpaths = PortablePathRegistry().load_zim_paths()
        relay = Ps4GarlicWikiRelay(Ps4RelayConfig(host=host, port=port, model=str(args.get("model", ""))), zim_paths=zpaths or [])
        question = str(args.get("question") or args.get("query") or "").strip()
        if question:
            return relay.ask(question)
        return relay.check_health()


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Check PS4 Garlic-LLM /health for the strict Wikipedia-only clarification relay.",
        "inputSchema": {"type": "object", "properties": {"host": {"type": "string"}, "port": {"type": "integer"}}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
