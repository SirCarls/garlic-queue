#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: 5-Year-Old-Easy Client Connector & Key Helper (`EASYCONN`).

100% pure Python standard library — zero external dependencies.
Auto-discovered in `garlic_queue/builtin_modules/` or `modules/`.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

NAME = "Easy Connect & Encrypted Delivery"
ABOUT = "3-step connection guides (consoles/LLMs/APIs/agents), easy key setup, & GLK1 encrypted delivery."
REQUEST_WORD = "EASYCONN"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
            "you get the result back and can then answer or use it again. If you don't need it, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        req = match.group(1).strip().strip('`*"').strip() if match else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return str(request)[:80]

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


def _get_easy_connect():
    try:
        from garlic_queue import easy_connect
        return easy_connect
    except ImportError:
        import importlib.util
        cand = Path(__file__).resolve().parent.parent / "easy_connect.py"
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("garlic_queue.easy_connect", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        raise ValueError("garlic_queue.easy_connect not found.")


TOOLS = [
    {
        "name": "easy_connect_client",
        "description": "Get simple 3-step setup instructions for connecting consoles (ps4/ps3/x360/ps5/ps2/xbox), local_llm, cloud_api, or ai_agent (MCP).",
        "inputSchema": {
            "type": "object",
            "properties": {"client": {"type": "string", "description": "Client ID (ps4, ps3, x360, ps5, ps2, xbox, local_llm, cloud_api, ai_agent, or all)."}},
            "required": ["client"],
        },
    },
    {
        "name": "easy_key_status_or_create",
        "description": "Check secret key badge ID or auto-generate & save a chmod-600 easy key (never prints the raw secret).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "generate"]},
                "profile": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "easy_stage_and_seal_artifact",
        "description": "Stage a PS3/PS4/PS5 .pkg or X360/PS2/Xbox .xex/.elf/.xbe artifact and optionally seal it into a GLKPKG01 AEAD encrypted bundle.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["ps3", "ps4", "ps5", "x360", "xbox", "ps2"]},
                "stage_dir": {"type": "string"},
                "artifact_file": {"type": "string"},
                "title_id": {"type": "string"},
            },
            "required": ["target", "stage_dir"],
        },
    },
]


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper:
    def _solve(request: str) -> str:
        ks = _killswitch_reason(settings)
        if ks:
            raise ValueError(ks)
        ec = _get_easy_connect()
        req = request.strip().lower()
        if req == "agent":
            return json.dumps(ec.EasyClientConnector.mcp_agent_config(), separators=(",", ":"))
        guide = ec.EasyClientConnector.get_guide(req or "all")
        if "clients" in guide:
            return "clients=" + ",".join(guide["clients"])
        return f"{guide['display_name']} | {guide['encryption_mode']} | {guide['quick_command']}"

    return PortableHelper(
        REQUEST_WORD,
        _solve,
        "`EASYCONN: <ps4|ps3|x360|ps5|ps2|xbox|local_llm|cloud_api|ai_agent|agent|all>` gives 3-step connection & encryption setup.",
        rounds=3,
    )


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    ec = _get_easy_connect()
    if name == "easy_connect_client":
        return ec.EasyClientConnector.get_guide(str(args.get("client", "all")))
    if name == "easy_key_status_or_create":
        act = str(args.get("action", "status")).strip().lower()
        prof = str(args.get("profile", "main")).strip() or "main"
        if act == "generate":
            return ec.EasyKeyManager.save_easy_key(None, profile=prof)
        return ec.EasyKeyManager.check_key_status(profile=prof)
    if name == "easy_stage_and_seal_artifact":
        return ec.UniversalArtifactDeliverer.stage_seal_and_deliver(
            target=str(args.get("target", "")),
            stage_dir=str(args.get("stage_dir", "")),
            artifact_file=str(args.get("artifact_file", "")) or None,
            title_id=str(args.get("title_id", "GRLCCST01")),
        )
    raise ValueError(f"Unknown tool {name!r}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Easy Connect built-in module CLI.")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        assert check(None) is None
        print("[PASS] easy_connect_mod.py self-test OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
