"""Auto-discovered garlic-queue extended module: badavatar_usb (BADAVATARUSB)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.oracles.badavatar_usb_builder import (
    BadAvatarUsbBuilder,
    list_detected_usb_mounts,
    validate_destination_dir,
)

NAME = "badavatar_usb"
ABOUT = "Xbox 360 ABadAvatar + XeUnshackle & simple point-to-directory USB/folder stager."
REQUEST_WORD = "BADAVATARUSB"
_TOOL_NAME = "badavatar_usb_validate_or_preview"


class PluginHelper(SuitePluginHelper):
    """Validates staging destinations or previews ABadAvatar + XeUnshackle USB staging."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        dest = str(args.get("dest", "")).strip()
        if dest and args.get("source"):
            b = BadAvatarUsbBuilder()
            srcs = args["source"] if isinstance(args["source"], list) else [args["source"]]
            plan = b.build_plan(dest_dir=dest, source_paths=srcs, create_dir=bool(args.get("create_dir", False)))
            return b.execute_plan(plan, dry_run=True)
        if dest:
            return validate_destination_dir(dest, create_if_missing=bool(args.get("create_dir", False)))
        return {"detected_usb_mounts": list_detected_usb_mounts()}


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Validate a USB/staging path or dry-run preview ABadAvatar + XeUnshackle staging.",
        "inputSchema": {
            "type": "object",
            "properties": {"dest": {"type": "string"}, "source": {"type": "string"}, "create_dir": {"type": "boolean"}},
            "additionalProperties": True,
        },
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
