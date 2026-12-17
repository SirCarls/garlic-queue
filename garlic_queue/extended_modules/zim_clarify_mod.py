"""Auto-discovered garlic-queue module plugin: zim_clarify (ZIMCLARIFY)."""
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
from garlic_suite.knowledge.zim_broker import *  # noqa: F403,F401

NAME = "zim_clarify"
ABOUT = "Offline multi-language Wikipedia/StackOverflow .zim broker & PS4 clarify prompt."
REQUEST_WORD = "ZIMCLARIFY"
_TOOL_NAME = "zim_scan"


class PluginHelper(SuitePluginHelper):
    """Implements both garlic_queue/modules.py and garlic_suite helper contracts."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        raw_paths = args.get("paths")
        if not raw_paths:
            raw_paths = PortablePathRegistry().load_zim_paths()
        broker = ZimKnowledgeBroker(raw_paths or [])
        catalog = broker.scan_zims()
        query = str(args.get("query") or "").strip()
        if not query:
            return catalog
        corpus = str(args.get("corpus") or "wikipedia").strip()
        lang = str(args.get("lang") or "en").strip()
        entry = broker.pick_best_zim(corpus, lang)
        if entry is None:
            return {"ok": False, "error": f"No ZIM found for corpus={corpus!r} lang={lang!r}", "catalog": catalog}
        hit = broker.lookup_cached(entry, query)
        if not hit:
            return {"ok": False, "error": f"Topic {query!r} not found in {corpus} ({lang})"}
        excerpt = broker.compact_html(str(hit.get("html") or hit.get("content") or ""), query=query)
        return {"ok": True, "corpus": entry.corpus, "lang": entry.lang, "title": hit.get("title", query), "excerpt": excerpt}


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Offline multi-language Wikipedia/StackOverflow .zim broker & PS4 clarify prompt.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
