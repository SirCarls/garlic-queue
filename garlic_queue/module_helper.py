"""Shared helper for multi-tool extended modules (`SuitePluginHelper` & `dispatch_multi_tool`)."""
from __future__ import annotations

from typing import Any, Callable


class SuitePluginHelper:
    """Lightweight OOP descriptor & self-check helper for extended modules."""

    def __init__(
        self,
        module_id: str,
        title: str,
        tools: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
    ) -> None:
        self.module_id = str(module_id)
        self.title = str(title)
        self.tools = dict(tools)

    def module_check(self) -> dict[str, Any]:
        return {
            "ok": True,
            "module": self.module_id,
            "title": self.title,
            "tools": sorted(self.tools.keys()),
        }


def dispatch_multi_tool(
    module_id: str,
    tools: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
    tool: str,
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch `tool` by name against `tools`, returning a structured dict on unknown tools."""
    fn = tools.get(tool)
    if fn is None:
        return {
            "ok": False,
            "module": module_id,
            "error": f"unknown tool {tool!r}; available: {', '.join(sorted(tools))}",
        }
    return fn(dict(args or {}))
