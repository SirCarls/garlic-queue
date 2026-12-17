"""Auto-discovered garlic-queue extended module: Local Decomp Pack v2 (DECOMPPACK)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

for _cand in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[2]):
    if (_cand / "garlic_suite").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

from garlic_suite.core.plugin_adapter import SuitePluginHelper, dispatch_tool_call, module_check
from garlic_suite.local_decomp import local_decomp_extras, local_decomp_re, local_decomp_tools

NAME = "local_decomp_pack"
ABOUT = "Struct diff/C reconstruction, magic division, PPC rotate/lis/branch decode, MSVC demangle, XBE/XEX inspect."
REQUEST_WORD = "DECOMPPACK"
_TOOL_NAME = "local_decomp_pack"


def _dispatch(args: dict[str, Any]) -> Any:
    action = str((args or {}).get("action") or "struct_diff").strip().lower()
    if action == "struct_diff":
        return local_decomp_tools.calc_struct_diff(args.get("fields") or [["a", "u32"]], pack=int(args.get("pack", 0)))
    if action == "reconstruct_struct":
        return local_decomp_tools.reconstruct_c_struct(
            args.get("name", "Struct"), args.get("fields") or [["a", "u32"]], pack=int(args.get("pack", 0))
        )
    if action == "addr32_to_64":
        return local_decomp_tools.translate_addr32_to_64(
            str(args.get("guest_addr", "0x0")), int(args.get("offset", 0)),
            str(args.get("host_base", "0x0")), str(args.get("mask", "0xFFFFFFFF")),
        )
    if action == "ppc_bitfield":
        return local_decomp_tools.extract_ppc_bitfield(
            str(args.get("val", "0x0")), int(args.get("start_bit", 0)), int(args.get("end_bit", 31)),
            str(args.get("numbering", "ppc")), int(args.get("width", 32)),
        )
    if action == "magic_div":
        return local_decomp_extras.decode_magic_div(
            str(args.get("magic_hex", "0x55555556")), int(args.get("shift", 0)),
            bool(args.get("signed", True)), bool(args.get("add_dividend", False)),
        )
    if action == "float_format":
        return local_decomp_extras.decode_float_format(
            str(args.get("fmt", "f32")), str(args.get("value", "0x3f800000")), str(args.get("endian", "value"))
        )
    if action == "map_abi":
        return local_decomp_extras.map_abi_args(
            str(args.get("arch", "ppc32")), str(args.get("convention", "sysv")), list(args.get("arg_types") or ["i32"])
        )
    if action == "jumptable":
        return local_decomp_extras.decode_jumptable(
            str(args.get("base_addr", "0x0")), list(args.get("entries_hex") or ["0x10"]), str(args.get("mode", "rel32"))
        )
    if action == "ppc_rotate":
        return local_decomp_re.ppc_rotate_to_c(
            int(args.get("sh", 0)), int(args.get("mb", 0)), int(args.get("me", 31)),
            op=str(args.get("op", "rlwinm")), src=str(args.get("src", "x")),
            test_val=args.get("test_val"),
        )
    if action == "ppc_lis_pair":
        return local_decomp_re.ppc_lis_pair(
            str(args.get("hi16", "0x0")), str(args.get("lo16", "0x0")), str(args.get("lo_op", "addi"))
        )
    if action == "ppc_branch":
        return local_decomp_re.ppc_branch_decode(
            int(args.get("bo", 12)), int(args.get("bi", 2)), str(args.get("pc", "0x0")), int(args.get("disp", 0))
        )
    if action == "game_hashes":
        return local_decomp_re.compute_game_hashes(
            str(args.get("text", "")), bool(args.get("lowercase", False)), str(args.get("target_hex", ""))
        )
    if action == "demangle_msvc":
        return local_decomp_re.demangle_msvc(str(args.get("symbol", "")))
    if action == "xbox_const":
        return local_decomp_re.lookup_xbox_const(str(args.get("category", "ntstatus")), str(args.get("value", "0")))
    if action == "xbe_xor":
        return local_decomp_re.decode_xbe_xor(str(args.get("entry_raw", "0x0")), str(args.get("thunk_raw", "0x0")))
    if action == "inspect_xbe_xex":
        return local_decomp_re.inspect_xbe_xex(
            file_path=str(args.get("file_path", "")), mode=str(args.get("mode", "header")),
            query_addr=str(args.get("query_addr", "0x0")),
        )
    raise ValueError(f"Unknown DECOMPPACK action: {action!r}")


class PluginHelper(SuitePluginHelper):
    """Bridges local_decomp_mcp_pack_v2 helpers into garlic-queue's ask loop & MCP server."""

    word = REQUEST_WORD
    about = ABOUT

    def evaluate(self, args: dict[str, Any]) -> Any:
        if "request" in args and len(args) == 1:
            raw = str(args["request"]).strip()
            if raw.startswith("{"):
                return _dispatch(json.loads(raw))
            parts = raw.split(None, 1)
            action = parts[0].lower()
            rest = parts[1] if len(parts) > 1 else ""
            if action == "demangle_msvc":
                return local_decomp_re.demangle_msvc(rest)
            if action == "game_hashes":
                return local_decomp_re.compute_game_hashes(rest)
            return _dispatch({"action": action, "text": rest})
        return _dispatch(args)


def check(settings: Any = None) -> str | None:
    return module_check(settings)


def helper(settings: Any = None) -> PluginHelper:
    return PluginHelper()


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Local Decomp Pack v2: struct_diff, magic_div, ppc_rotate, ppc_branch, game_hashes, demangle_msvc, inspect_xbe_xex.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return dispatch_tool_call(helper, _TOOL_NAME, name, args)
