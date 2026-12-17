"""Auto-discovered garlic-queue extended module: PS4 Helper & Custom PKG Tools (PS4PKG)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2]):
    if (_cand / "garlic_queue").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_queue import killswitch, ps4_helper_8082, ps4_pkg_builder
from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call

NAME = "ps4_helper_pkg"
ABOUT = "PS4 x86-64 helper checks and non-overwriting custom .gp4/.pkg staging plan."
REQUEST_WORD = "PS4PKG"
_TOOL_NAME = "ps4_helper_pkg"


class PluginHelper(SuitePluginHelper):
    """Exposes safe PS4 Title ID validation, :8082 math check, and GP4 staging planning."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        action = str((args or {}).get("action") or "").strip().lower()
        if not action and "request" in args:
            raw = str(args["request"]).strip()
            if raw.startswith("{"):
                args = json.loads(raw)
                action = str(args.get("action") or "tools").lower()
            else:
                action = "tools"
        if action in ("", "tools"):
            return ps4_pkg_builder.probe_pkg_builder_tools()
        if action == "validate_title_id":
            return {"title_id": ps4_pkg_builder.validate_title_id(str(args.get("title_id", "")))}
        if action == "x86_check":
            return ps4_helper_8082.eval_x86_check(dict(args.get("payload") or args))
        if action == "plan":
            return {
                "plan": ps4_pkg_builder.build_pkg_stage_plan(
                    args.get("stage_root") or "data/ps4_pkg_stage",
                    title_id=str(args.get("title_id", "GRLCHLP01")),
                    app_title=str(args.get("app_title", "Garlic Queue PS4 Helper")),
                    llm_port=int(args.get("llm_port", 8080)),
                    helper_port=int(args.get("helper_port", 8082)),
                    include_helper=bool(args.get("include_helper", True)),
                ).__dict__
            }
        raise ValueError(f"Unknown PS4PKG action: {action!r}")


def check(settings: Any = None) -> str | None:
    if killswitch.is_engaged(settings):
        return "blocked: Master Killswitch is engaged"
    return None


def helper(settings: Any = None) -> PluginHelper | None:
    if killswitch.is_engaged(settings):
        return None
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "PS4 non-overwriting helper & .gp4/.pkg planner (tools, plan, validate_title_id, x86_check).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
