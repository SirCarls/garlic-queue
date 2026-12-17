"""Auto-discovered garlic-queue extended module: custom_model_porter (PORTMODEL)."""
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
from garlic_suite.oracles.custom_model_porter import (
    OUR_PORTABLE_MODEL_RECIPES,
    audit_ps4_memory_budget,
    generate_port_pipeline_commands,
    validate_garlic_model_folder,
)

NAME = "custom_model_porter"
ABOUT = "Port custom fine-tuned LoRAs/models to PS4 Garlic LLM (PMQ5/PMT5), validate, & audit RAM."
REQUEST_WORD = "PORTMODEL"
_TOOL_NAME = "port_custom_model_to_garlic"


class PluginHelper(SuitePluginHelper):
    """Porting, binary model.idx validation, and PS4 Dual Flex RAM auditing."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        action = str(args.get("action", "recipes")).strip().lower()
        if action == "recipes":
            return {k: asdict(v) for k, v in OUR_PORTABLE_MODEL_RECIPES.items()}
        if action == "plan":
            return generate_port_pipeline_commands(
                str(args.get("slug", "garlic-decomp-lifter-9b")),
                ps4_ip=str(args.get("ps4_ip", "")),
            )
        if action == "validate":
            return validate_garlic_model_folder(str(args.get("dir", "")))
        if action == "memory":
            return audit_ps4_memory_budget(
                dual_mode=True,
                voice_killed=bool(args.get("voice_killed", True)),
                ps4_pro_neo=bool(args.get("pro", False)),
            )
        raise ValueError(f"unknown action {action!r}; use recipes|plan|validate|memory")


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "List/plan/validate custom models ported to PS4 Garlic LLM (PMQ5/PMT5) and audit PS4 RAM.",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string"}, "slug": {"type": "string"}, "dir": {"type": "string"}},
            "additionalProperties": True,
        },
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
