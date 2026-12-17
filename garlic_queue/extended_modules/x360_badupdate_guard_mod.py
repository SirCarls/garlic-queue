"""Drop-in garlic-queue module: Xbox 360 BadUpdate / ABadAvatar / IPTVHaxx & Transport Preflight Guard.

Encodes the exact console-state, exploit-mode, motherboard, and transport quirks
that make Xbox 360 app/oracle deployment different from PS3/PS4:
- Non-persistent hypervisor exploits (BadUpdate, ABadAvatar v1.3-beta, IPTVHaxx)
  reset on every cold power-off; never stack exploits without a cold reboot.
- Hard-blocks running BadUpdate / IPTVHaxx on already-hardmodded RGH/JTAG or
  Devkit/Testkit consoles (RGH/JTAG boots XeLL natively via Eject!).
- Enforces motherboard-matched xell.bin:
  * Xenon/Zephyr/Opus/Falcon/Jasper/Trinity/Corona -> Free60Project v0.993 (xell-2f.bin)
  * Xbox 360 E Winchester -> alex-free v0.993-d4f08b4
- Enforces transport awareness:
  * While Aurora / XeXMenu 1.2 / FSD is running -> FTP (:21) is available to persist files.
  * While XeLL / xenon.elf is running -> FTP (:21) is NOT running; use HTTP (:8080)
    RAM update ('./garlic-queue.sh oracle update send') without rebooting!
  * During exploit trigger -> keep Ethernet unplugged / Wi-Fi forgotten.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

NAME = "x360_badupdate_guard"
ABOUT = "Xbox 360 BadUpdate/ABadAvatar/IPTVHaxx, motherboard XeLL & Aurora/XeXMenu transport preflight."
REQUEST_WORD = "X360BADUPDATE"
_TOOL_NAME = "x360_badupdate_preflight"

VALID_BOARDS = frozenset({
    "xenon", "zephyr", "opus", "falcon", "jasper", "trinity", "corona", "winchester", "auto",
})

VALID_EXPLOITS = frozenset({
    "abadavatar_1_3", "badupdate_rbb", "iptvhaxx_datarrest", "rgh_jtag_eject",
})

VALID_STATES = frozenset({
    "stock_17559",
    "rgh_jtag",
    "devkit_xdk",
    "active_aurora_ftp",
    "active_xexmenu_ftp",
    "active_xell_oracle",
    "active_exploit_stack_risk",
    "wrong_dashboard",
})


def _suite_is_off(settings: Any = None) -> bool:
    for key in ("GARLIC_SUITE_OFF", "GARLIC_MASTER_OFF"):
        if os.environ.get(key, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    roots = [Path.cwd()]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.insert(0, Path(home))
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.insert(0, Path(str(dp)))
    for root in roots:
        for flag in ("SUITE_OFF.flag", "MASTER_OFF", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / flag).exists():
                    return True
            except OSError:
                continue
    return False


def evaluate_x360_session(payload: Any) -> dict[str, Any]:
    """Evaluate Xbox 360 console state, exploit, motherboard, and transport safely."""
    try:
        if _suite_is_off():
            return {"ok": False, "target": "x360", "status": "suite_off", "error": "Master OFF switch is active."}
        if isinstance(payload, str):
            payload = json.loads(payload)
        if not isinstance(payload, dict):
            return {
                "ok": False,
                "target": "x360",
                "status": "malformed_input",
                "error": f"Expected JSON object, got {type(payload).__name__}.",
            }

        allowed_keys = {"console_state", "exploit_mode", "board", "xell_variant"}
        unknown_keys = set(payload.keys()) - allowed_keys
        if unknown_keys:
            return {
                "ok": False,
                "target": "x360",
                "status": "malformed_input",
                "error": f"Unknown/unexpected keys in preflight payload: {sorted(unknown_keys)}",
            }
        for k, v in payload.items():
            if not isinstance(v, str):
                return {
                    "ok": False,
                    "target": "x360",
                    "status": "malformed_input",
                    "error": f"Field {k!r} must be a string, got {type(v).__name__}.",
                }

        state = payload.get("console_state", "stock_17559").strip().lower()
        exploit = payload.get("exploit_mode", "abadavatar_1_3").strip().lower()
        board = payload.get("board", "auto").strip().lower()
        xell_variant = payload.get("xell_variant", "").strip().lower()

        if state not in VALID_STATES:
            return {"ok": False, "target": "x360", "status": "malformed_input", "error": f"Unknown console_state: {state!r}"}
        if exploit not in VALID_EXPLOITS:
            return {"ok": False, "target": "x360", "status": "malformed_input", "error": f"Unknown exploit_mode: {exploit!r}"}
        if board not in VALID_BOARDS:
            return {"ok": False, "target": "x360", "status": "malformed_input", "error": f"Unknown board: {board!r}"}

        if state == "wrong_dashboard":
            return {
                "ok": False,
                "target": "x360",
                "status": "blocked_dashboard",
                "error": "BadUpdate / ABadAvatar / IPTVHaxx require retail dashboard 17559.",
            }
        if state == "devkit_xdk":
            return {
                "ok": False,
                "target": "x360",
                "status": "blocked_devkit",
                "error": "Never run retail hypervisor exploits on a Devkit/XDK console.",
            }
        if state == "rgh_jtag" and exploit != "rgh_jtag_eject":
            return {
                "ok": False,
                "target": "x360",
                "status": "blocked_rgh_exploit_mismatch",
                "error": "RGH/JTAG consoles already boot XeLL natively via Eject; do not run BadUpdate/IPTVHaxx.",
            }
        if state == "active_exploit_stack_risk":
            return {
                "ok": False,
                "target": "x360",
                "status": "blocked_exploit_stack",
                "error": "Never stack two hypervisor exploits; perform a cold power-off/reboot first.",
            }

        expected_xell = "alex_free_winchester" if board == "winchester" else "free60_v0993_2f"
        if xell_variant:
            if board == "winchester" and "winchester" not in xell_variant and "alex" not in xell_variant:
                return {
                    "ok": False,
                    "target": "x360",
                    "status": "blocked_xell_board_mismatch",
                    "error": "Xbox 360 E Winchester requires alex-free v0.993-d4f08b4 XeLL, not standard xell-2f.bin.",
                }
            if board not in ("winchester", "auto") and ("winchester" in xell_variant or "alex" in xell_variant):
                return {
                    "ok": False,
                    "target": "x360",
                    "status": "blocked_xell_board_mismatch",
                    "error": f"Board {board} uses Free60 v0.993 xell-2f.bin, not Winchester-specific XeLL.",
                }

        if state == "active_xell_oracle":
            transport = "http_8080_ram_update"
            ftp_available = False
            guidance = (
                "XeLL/xenon.elf is running: FTP (:21) is NOT active. Use HTTP (:8080) RAM update "
                "('./garlic-queue.sh oracle update send') without rebooting."
            )
        elif state == "active_xexmenu_ftp":
            transport = "ftp_21_xexmenu"
            ftp_available = True
            guidance = "XeXMenu 1.2 FTP (:21, xbox/xbox, 1 stream, LIST-first, DELE-before-RENAME) is active."
        elif state == "active_aurora_ftp":
            transport = "ftp_21_aurora"
            ftp_available = True
            guidance = "Aurora FTP (:21, xboxftp/xboxftp, 1 stream) and optional NOVA (:9999) are active."
        else:
            transport = "offline_usb_trigger_then_lan"
            ftp_available = False
            guidance = (
                "Keep Ethernet unplugged / Wi-Fi forgotten while triggering the non-persistent exploit; "
                "connect private LAN only after XeUnshackle/Aurora or XeLL loads."
            )

        return {
            "ok": True,
            "target": "x360",
            "status": "preflight_ok",
            "console_state": state,
            "exploit_mode": exploit,
            "board": board,
            "expected_xell": expected_xell,
            "ftp_available": ftp_available,
            "recommended_transport": transport,
            "guidance": guidance,
        }
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "target": "x360", "status": "malformed_input", "error": f"Invalid preflight request: {exc}"}


class X360BadUpdateHelper:
    """garlic-queue drop-in helper contract wrapper."""

    word = REQUEST_WORD
    rounds = 3
    request_max = 800
    result_max = 4000

    def __init__(self, max_uses: int = 8) -> None:
        self.uses = 0
        self.max_uses = max_uses

    def describe(self) -> str:
        return "Xbox 360 BadUpdate/ABadAvatar/IPTVHaxx preflight: blocks exploit stacking, checks board XeLL & FTP vs XeLL transport."

    def prompt(self) -> str:
        return (
            f"Use `{REQUEST_WORD}: {{\"console_state\":\"active_aurora_ftp\",\"exploit_mode\":\"abadavatar_1_3\","
            f"\"board\":\"trinity\"}}` to validate Xbox 360 exploit state, XeLL variant, and FTP availability."
        )

    def run(self, arg: str, budget_chars: int = 2000) -> str:
        if self.uses >= self.max_uses:
            return json.dumps({"ok": False, "target": "x360", "status": "budget_exhausted", "error": "Call limit reached."})
        self.uses += 1
        out = json.dumps(evaluate_x360_session(arg), separators=(",", ":"))
        return out[: max(64, int(budget_chars))]


def _solve_line(req: str) -> str:
    return json.dumps(evaluate_x360_session(req), separators=(",", ":"))


def check(settings: Any = None) -> str | None:
    return "Master Killswitch engaged." if _suite_is_off(settings) else None


def helper(settings: Any = None) -> Any:
    if _suite_is_off(settings):
        return None
    from garlic_queue.modules import Helper

    return Helper(
        REQUEST_WORD,
        _solve_line,
        f"`{REQUEST_WORD}: {{\"console_state\":\"active_aurora_ftp\",\"exploit_mode\":\"abadavatar_1_3\",\"board\":\"trinity\"}}` checks Xbox 360 exploit & transport rules",
        rounds=3,
    )


TOOLS: list[dict[str, Any]] = [
    {
        "name": _TOOL_NAME,
        "description": "Validate Xbox 360 BadUpdate/ABadAvatar/IPTVHaxx state, board XeLL match, and FTP vs XeLL transport.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "console_state": {"type": "string", "enum": sorted(VALID_STATES)},
                "exploit_mode": {"type": "string", "enum": sorted(VALID_EXPLOITS)},
                "board": {"type": "string", "enum": sorted(VALID_BOARDS)},
                "xell_variant": {"type": "string"},
            },
            "required": ["console_state"],
        },
    }
]


def call(tool_name: Any, args: Any) -> dict[str, Any]:
    if _suite_is_off():
        return {"ok": False, "target": "x360", "status": "suite_off", "error": "Master OFF switch is active."}
    if tool_name == _TOOL_NAME:
        return evaluate_x360_session(args)
    return {"ok": False, "target": "x360", "status": "unknown_tool", "error": f"Unknown tool: {tool_name!r}"}
