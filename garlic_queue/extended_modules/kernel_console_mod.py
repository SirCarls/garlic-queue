#!/usr/bin/env python3
"""Portable drop-in module: PS3 / Xbox 360 / Original Xbox Kernel Helper (KRNL).

Provides 0-LLM-token deterministic kernel lookups, CELL_* / NTSTATUS / trap vector
decoding, and strict 64-bit vs 32-bit vs x86 isolation checks via `KRNL:` in ask loops
and MCP tools `kernel_lookup`, `kernel_decode_status`, `kernel_arch_diff`.
"""
from __future__ import annotations

import json
import re
from typing import Any

NAME = "Kernel Console Helper"
ABOUT = "PS3 LV2 syscalls/CELL_*, Xbox 360 xboxkrnl/XAM/NTSTATUS/traps, and Original Xbox x86 kernel lookup."
REQUEST_WORD = "KRNL"
_REQUEST_MAX = 400


class _KernelLineHelper:
    def __init__(self, rounds: int = 4) -> None:
        self.word = REQUEST_WORD
        self.rounds = rounds
        self.takes_room = False
        self.none_left = f"No {REQUEST_WORD} uses are left. Answer the question now."
        self._req_re = re.compile(rf"(?m)^[\s>*`_-]*{REQUEST_WORD}\s*[*`_]*\s*:\s*(.+?)\s*$")
        self._suite = None

    def _get_suite(self):
        if self._suite is None:
            from garlic_queue.kernel_helpers import KernelHelperSuite
            self._suite = KernelHelperSuite()
        return self._suite

    def describe(self) -> str:
        return (
            "KRNL: ps3|x360|xbox <syscall/ordinal/symbol/status_hex> — look up LV2 syscalls, "
            "CELL_*/NTSTATUS/trap codes, or xboxkrnl ordinals (at most 4 times)."
        )

    def prompt(self) -> str:
        return (
            "You have KRNL. Reply with one line `KRNL: <target> <query>` to resolve PS3 LV2, "
            "Xbox 360 xboxkrnl/XAM, or Original Xbox x86 kernel info deterministically.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        m = self._req_re.search(answer or "")
        req = m.group(1).strip().strip('`*"').strip() if m else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return request[:80]

    def run(self, request: str, room: int | None = None) -> str:
        parts = (request or "").strip().split(None, 1)
        if len(parts) < 2:
            out = f"{self.word}_RESULT: Pass `<target> <query>` e.g. `ps3 348` or `x360 0xC0000023`."
        else:
            tgt, q = parts[0], parts[1].strip()
            suite = self._get_suite()
            try:
                if q.lower().startswith(("0x8001", "0xc000", "0x700", "0x600", "0xf20")):
                    res = suite.decode_status(tgt, q)
                else:
                    res = suite.lookup(tgt, q)
                out = f"{self.word}_RESULT: " + json.dumps(res, ensure_ascii=True)
            except Exception as exc:  # noqa: BLE001
                out = f"{self.word}_RESULT: not done: {exc}"
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


TOOLS: list[dict[str, Any]] = [
    {
        "name": "kernel_lookup",
        "description": "Look up PS3 LV2 syscall/PRX NID, Xbox 360 xboxkrnl/XAM ordinal, or Original Xbox x86 export.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["ps3", "x360", "xbox"]},
                "query": {"type": "string"},
            },
            "required": ["target", "query"],
        },
    },
    {
        "name": "kernel_decode_status",
        "description": "Decode PS3 CELL_E*, Xbox 360 NTSTATUS/trap vector (0x700/0x600/0xF20), or Original Xbox NTSTATUS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["ps3", "x360", "xbox"]},
                "code": {"type": "string"},
            },
            "required": ["target", "code"],
        },
    },
    {
        "name": "kernel_arch_diff",
        "description": "Compare kernel ABI, MSR[SF] 64-bit vs 32-bit, cache-line size, and carry isolation warnings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_a": {"type": "string", "enum": ["ps3", "x360", "xbox"]},
                "target_b": {"type": "string", "enum": ["ps3", "x360", "xbox"]},
            },
            "required": ["target_a", "target_b"],
        },
    },
]


def helper(settings: Any = None) -> _KernelLineHelper:
    _ = settings
    return _KernelLineHelper()


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    from garlic_queue.kernel_helpers import KernelHelperSuite

    suite = KernelHelperSuite()
    if name == "kernel_lookup":
        return suite.lookup(args["target"], args["query"])
    if name == "kernel_decode_status":
        return suite.decode_status(args["target"], args["code"])
    if name == "kernel_arch_diff":
        return suite.compare_targets(args["target_a"], args["target_b"])
    raise ValueError(f"Unknown tool {name!r}")


def check(settings: Any = None) -> str | None:
    _ = settings
    return None
