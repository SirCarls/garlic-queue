"""Shared adapter making garlic_suite drop-in plugins conform cleanly to garlic_queue/modules.py."""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch

CUT_NOTE = "\n[cut to fit context]"
REQUEST_MAX = 400
RESULT_MAX = 6000


def parse_request_args(raw_args: str | dict[str, Any] = "") -> dict[str, Any]:
    """Parse JSON dict or simple comma/space-separated key=value pairs without eval."""
    if isinstance(raw_args, dict):
        return dict(raw_args)
    text = str(raw_args or "").strip()
    if not text or text == "{}":
        return {}
    if text.startswith("{"):
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("expected a JSON object of arguments")
        return parsed
    out: dict[str, Any] = {}
    for token in re.split(r"[,\s]+", text):
        if not token or "=" not in token:
            continue
        k, v = token.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
            continue
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def module_check(_settings: Any = None) -> str | None:
    """Return None when ready, or a plain-text reason when halted."""
    if MasterKillSwitch().is_off():
        return "GARLIC_MASTER_OFF is active"
    return None


class SuitePluginHelper:
    """Implements BOTH garlic_queue/modules.py Helper methods and v3 suite helper methods."""

    word: str = ""
    about: str = ""
    rounds: int = 3
    takes_room: bool = True

    def __init__(self) -> None:
        self.none_left = f"No {self.word} uses are left. Answer the question now."
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(self.word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

    def describe(self) -> str:
        return f"{self.word}: {self.about.strip().rstrip('.')} (at most {self.rounds} times)."[:400]

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, reply with one line `"
            + self.word
            + ": <json_args>` and nothing else. If you don't need it, answer directly.\n\n"
            + self.describe()
        )[:800]

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        request = match.group(1).strip().strip("`*\"").strip() if match else ""
        return request[:REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return str(request)[:80]

    def check(self) -> tuple[bool, str]:
        if MasterKillSwitch().is_off():
            return False, "GARLIC_MASTER_OFF is active"
        return True, "ready"

    def evaluate(self, args: dict[str, Any]) -> Any:  # pragma: no cover - overridden per plugin
        raise NotImplementedError

    def call(self, raw_args: str | dict[str, Any] = "") -> str:
        MasterKillSwitch().assert_running()
        args = parse_request_args(raw_args)
        result = self.evaluate(args)
        return json.dumps(result, sort_keys=True) if not isinstance(result, str) else result

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            body = self.call(request)
        except (ValueError, RuntimeError) as exc:
            body = f"not done: {exc or 'that request cannot be done'}"
        text = prefix + body
        limit = min(RESULT_MAX, room) if room else RESULT_MAX
        if len(text) > limit:
            text = text[: max(0, limit - len(CUT_NOTE))] + CUT_NOTE
        return text


def dispatch_tool_call(
    helper_factory: Callable[..., SuitePluginHelper],
    expected_tool_name: str,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Execute a module MCP tool and return a JSON-serializable dict for garlic_queue/modules.py."""
    if name != expected_tool_name:
        raise ValueError(f"unknown tool {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    MasterKillSwitch().assert_running()
    raw = helper_factory(None).evaluate(args)
    if isinstance(raw, dict):
        return raw
    return {"tool": expected_tool_name, "result": raw}


def dispatch_multi_tool(
    helper_factory: Callable[..., SuitePluginHelper],
    action_by_tool: dict[str, dict[str, Any]],
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Execute one of several named MCP tools mapped to preset action arguments."""
    if name not in action_by_tool:
        raise ValueError(f"unknown tool {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    MasterKillSwitch().assert_running()
    merged = {**action_by_tool[name], **args}
    raw = helper_factory(None).evaluate(merged)
    if isinstance(raw, dict):
        return raw
    return {"tool": name, "result": raw}
