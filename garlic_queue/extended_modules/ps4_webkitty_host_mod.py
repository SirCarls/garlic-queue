"""PS4 WebKitty (ArabPixel/WebKitty + wobkot + Lapse/Afterglow) safe module.

Self-contained, pure-stdlib OOP drop-in module for garlic-queue
(garlic_queue/builtin_modules/ or modules/). Provides:
  - Ask-loop helper: WEBKITTY: <fw_or_action>
  - MCP tools: ps4_webkitty_plan, ps4_webkitty_safety_audit
  - Safe private-LAN read-only local WebKitty HTTP server (WebKittyLocalServer)

Non-interference & anti-brick guarantees:
  - Zero flash, NAND, NOR, or console system-partition writes.
  - Strictly non-persistent browser entry point (4.50-14.02); never overwrites
    BD-JB, VUE After Free, PPPwn, GoldHEN settings, or Garlic LLM PKGs.
  - Refuses firmware > 14.02, refuses PS5 targets, and advises staying on lower
    supported firmware (e.g. 9.00 / 11.00) rather than upgrading to 14.02.
  - Fails closed when MASTER_OFF / SUITE_OFF.flag / GARLIC_MASTER_OFF=1 is set.
"""

from __future__ import annotations

import functools
import http.server
import ipaddress
import json
import os
import re
import socketserver
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from garlic_queue.modules import Helper  # type: ignore[import-not-found]
except Exception:

    class Helper:  # pragma: no cover - standalone fallback outside repo
        def __init__(
            self,
            word: str,
            solve: Any,
            how: str,
            rounds: int = 3,
            takes_room: bool = False,
        ) -> None:
            self.word = word
            self.solve = solve
            self.how = how
            self.rounds = rounds
            self.takes_room = takes_room
            self.none_left = f"{word}_RESULT: no uses left; answer now."

        def describe(self) -> str:
            return f"{self.how} (at most {self.rounds} times)."

        def prompt(self) -> str:
            return self.describe()

        def find(self, answer: str) -> str | None:
            prefix = f"{self.word}:"
            for raw_line in answer.splitlines():
                line = raw_line.strip().strip("`*")
                if line.startswith(prefix):
                    return line[len(prefix) :].strip()
            return None

        def line(self, request: str) -> str:
            return f"{self.word}: {request}"

        def label(self, request: str) -> str:
            return f"{self.word}({request[:40]})"

        def run(self, request: str, room: int | None = None) -> str:
            try:
                out = (
                    self.solve(request, room)
                    if self.takes_room
                    else self.solve(request)
                )
                return f"{self.word}_RESULT: {out}"
            except ValueError as exc:
                return (
                    f"{self.word}_RESULT: not done: {exc}. "
                    "Fix the request, or answer without it."
                )


NAME = "PS4 WebKitty Host"
ABOUT = (
    "Safe PS4 4.50-14.02 WebKitty (wobkot/Afterglow) setup, non-interference "
    "audit, and private-LAN self-hosting helper."
)

HOW = (
    "`WEBKITTY: <fw e.g. 9.00, 12.02, 14.02 | audit | selfhost>` gives safe "
    "WebKitty/GoldHEN chain, anti-brick checks, and coexistence notes"
)

WEBKITTY_PRIMARY_URL = "http://webkitty.arabpixel.net/"
WEBKITTY_MIRROR_URL = "https://arabpixel.gitlab.io/WebKitty"
WEBKITTY_REPO_URL = "https://github.com/ArabPixel/WebKitty"
DEFAULT_LOCAL_PORT = 8088
RESERVED_GARLIC_PORTS = frozenset({8080, 8082, 8083, 8084, 8091, 2121, 9020, 9021, 9090})
RESERVED_GARLIC_TITLE_IDS = frozenset(
    {"PSAI00001", "PSAI00002", "PSAI00003", "GRLCCST01", "GRLO00001", "GRLCHLP01"}
)

MIN_FW = (4, 50)
MAX_FW = (14, 2)
VUE_MAX_FW = (13, 0)
BDJB_MAX_FW = (13, 0)
GARLIC_LLM_SUPPORTED_FWS = frozenset(
    {"9.00", "9.04", "11.00", "11.52", "12.02", "12.50", "13.50", "13.52", "14.00", "14.02"}
)


def _killswitch_reason(settings: Any = None) -> str | None:
    """Return a refusal message if garlic-queue's dual killswitch is active."""
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        val = os.environ.get(env_name, "").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return f"Master Killswitch active ({env_name}={val})"
    candidate_dirs: list[Path] = [Path.cwd()]
    for attr in ("data_dir", "base_dir", "home_dir", "root_dir"):
        raw = getattr(settings, attr, None) if settings is not None else None
        if raw:
            candidate_dirs.append(Path(str(raw)))
    if os.environ.get("GARLIC_QUEUE_HOME"):
        candidate_dirs.append(Path(os.environ["GARLIC_QUEUE_HOME"]))
    seen: set[Path] = set()
    for d in candidate_dirs:
        try:
            rd = d.resolve()
        except OSError:
            continue
        if rd in seen:
            continue
        seen.add(rd)
        for flag in ("MASTER_OFF", "SUITE_OFF.flag"):
            if (rd / flag).exists():
                return f"Master Killswitch file present ({flag})"
    return None


def _parse_fw(fw_str: str) -> tuple[int, int]:
    text = (fw_str or "").strip()
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", text)
    if not m:
        raise ValueError("firmware must look like 9.00, 11.00, 12.02, or 14.02")
    return int(m.group(1)), int(m.group(2))


def _is_private_or_loopback_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


@dataclass(frozen=True)
class WebKittyChainSpec:
    firmware: str
    supported: bool
    recommended_goldhen: str
    exploit_chain: str
    garlic_llm_v122_supported: bool
    coexistence_notes: tuple[str, ...]
    safety_warnings: tuple[str, ...]
    hardware_status: str = "Not assessed"


class WebKittyPlanner:
    """Determines safe WebKitty exploit chain and non-interference rules."""

    def plan_for_firmware(
        self,
        firmware: str,
        *,
        console: str = "ps4",
        existing_exploits: list[str] | None = None,
        self_host: bool = False,
    ) -> WebKittyChainSpec:
        target = (console or "ps4").strip().lower()
        if target != "ps4":
            raise ValueError(
                f"WebKitty is PS4-only (got '{target}'); never run PS4 browser "
                "exploits or payloads on PS5, PS3, Xbox 360, or PS2"
            )

        major, minor = _parse_fw(firmware)
        fw_norm = f"{major}.{minor:02d}"
        fw_tuple = (major, minor)
        existing = [e.strip().lower() for e in (existing_exploits or []) if e.strip()]

        if fw_tuple < MIN_FW or fw_tuple > MAX_FW:
            return WebKittyChainSpec(
                firmware=fw_norm,
                supported=False,
                recommended_goldhen="None (unsupported firmware)",
                exploit_chain="Unsupported — do NOT attempt exploit or update blindly",
                garlic_llm_v122_supported=False,
                coexistence_notes=(
                    "Keep console offline and wait if above 14.02; never attempt "
                    "hardware firmware revert without soldering experience.",
                ),
                safety_warnings=(
                    f"Firmware {fw_norm} is outside WebKitty's tested 4.50-14.02 range.",
                ),
            )

        if fw_tuple == (14, 2):
            goldhen = "GoldHEN 2.4b18.14 (required for 14.02)"
            chain = "wobkot (WebKit) + Afterglow (14.02 kernel) via WebKitty"
        elif fw_tuple == (14, 0):
            goldhen = "GoldHEN 2.4b18.13 or 2.4b18.14"
            chain = "wobkot (WebKit) + Afterglow/Lapse via WebKitty"
        elif fw_tuple >= (12, 0):
            goldhen = "GoldHEN 2.4b18.14 (latest)"
            chain = "wobkot (WebKit) + Lapse / Afterglow via WebKitty (auto-selected)"
        elif fw_tuple >= (9, 0):
            goldhen = "GoldHEN 2.4b18.14 (latest)"
            chain = "PSFree / wobkot + Lapse / pOOBs4 via WebKitty (auto-selected)"
        else:
            goldhen = "GoldHEN 2.4b18.14 (latest compatible)"
            chain = "WebKitty auto-detected legacy WebKit + kernel chain"

        coexist: list[str] = [
            "Zero flash/NAND writes: WebKitty is tethered in RAM and leaves stock firmware untouched.",
            "Installed Garlic LLM PKGs (PSAI00001/02/03, GRLCCST01, GRLO00001) and saves are untouched.",
            "Clearing PS4 browser cookies/website data only clears old browser caches (reversible); "
            "it never touches installed apps, GoldHEN config, BD-JB discs, or VUE After Free.",
        ]
        if any("vue" in e for e in existing):
            if fw_tuple > VUE_MAX_FW:
                coexist.append(
                    "VUE After Free tops out at 13.00; WebKitty browser chain replaces it safely on 14.00-14.02."
                )
            else:
                coexist.append(
                    "Coexists cleanly with VUE After Free: you can keep Vue installed as a fallback "
                    "while using WebKitty from the browser; never run both in the same boot."
                )
        if any("bd" in e or "lapse" in e for e in existing):
            coexist.append(
                "Coexists cleanly with BD-JB Lapse 1.2 discs: eject the disc or simply use WebKitty "
                "on cold boot; never trigger two kernel exploits in one session."
            )
        if any("pppwn" in e for e in existing):
            coexist.append(
                "Coexists with PPPwn: switch PS4 Network from PPPoE to standard LAN/DHCP (with DNS 127.0.0.1 "
                "+ nanoDNS) when using WebKitty; revert to PPPoE anytime if desired."
            )
        if self_host:
            coexist.append(
                f"Self-host WebKitty locally on private LAN port {DEFAULT_LOCAL_PORT} "
                "(avoids garlic-queue ports 8080/8082/8083/8084/8091 and works offline)."
            )

        warnings: list[str] = [
            "Do NOT update from a lower supported firmware (such as 9.00 or 11.00) to 14.02.",
            "Run browser exploit from a fresh cold boot rather than immediately after Rest Mode.",
            "Avoid editing Debug Settings NP Environment ('sp-int'), which can cause GoldHEN freezes.",
            "Never run a second kernel exploit after GoldHEN is already loaded in the same boot.",
        ]
        if fw_tuple >= (14, 0):
            warnings.append(
                "On 14.00-14.02, apps like Apollo, Itemzflow, and Orbis Toolbox may crash on Rest Mode."
            )
        if fw_tuple == (12, 50):
            warnings.append(
                "On 12.50, standalone Disable Updates payloads can occasionally panic; prefer 127.0.0.1 + nanoDNS v0.4."
            )
        if fw_norm not in GARLIC_LLM_SUPPORTED_FWS:
            warnings.append(
                f"Garlic LLM v1.22 explicitly lists {', '.join(sorted(GARLIC_LLM_SUPPORTED_FWS))}; "
                f"verify compatibility before installing Garlic LLM on {fw_norm}."
            )

        return WebKittyChainSpec(
            firmware=fw_norm,
            supported=True,
            recommended_goldhen=goldhen,
            exploit_chain=chain,
            garlic_llm_v122_supported=(fw_norm in GARLIC_LLM_SUPPORTED_FWS),
            coexistence_notes=tuple(coexist),
            safety_warnings=tuple(warnings),
        )

    def audit_safety(
        self,
        *,
        firmware: str,
        current_dns: str = "",
        existing_exploits: list[str] | None = None,
        local_port: int = DEFAULT_LOCAL_PORT,
        has_disable_updates: bool = False,
        np_env: str = "np",
    ) -> dict[str, Any]:
        spec = self.plan_for_firmware(
            firmware, console="ps4", existing_exploits=existing_exploits
        )
        findings: list[dict[str, str]] = []

        if not spec.supported:
            findings.append(
                {"severity": "BLOCK", "issue": f"Unsupported PS4 firmware {spec.firmware}."}
            )
        if local_port in RESERVED_GARLIC_PORTS or not (1024 <= int(local_port) <= 65535):
            findings.append(
                {
                    "severity": "BLOCK",
                    "issue": (
                        f"Port {local_port} collides with garlic-queue/PS4 service ports "
                        f"{sorted(RESERVED_GARLIC_PORTS)}; use {DEFAULT_LOCAL_PORT}."
                    ),
                }
            )
        if (np_env or "np").strip().lower() != "np":
            findings.append(
                {
                    "severity": "WARN",
                    "issue": (
                        f"NP Environment is '{np_env}' (not 'np'); 'sp-int' can cause "
                        "GoldHEN instability. Restore 'np' and use 127.0.0.1 + nanoDNS instead."
                    ),
                }
            )
        dns_clean = (current_dns or "").strip()
        if dns_clean and dns_clean not in ("127.0.0.1", "62.210.38.117"):
            findings.append(
                {
                    "severity": "WARN",
                    "issue": (
                        f"DNS '{dns_clean}' is not 127.0.0.1 (nanoDNS fail-closed). "
                        "Cache WebKitty first, then switch Primary DNS to 127.0.0.1 + nanoDNS v0.4."
                    ),
                }
            )
        elif dns_clean == "127.0.0.1":
            findings.append(
                {
                    "severity": "INFO",
                    "issue": (
                        "Primary DNS is 127.0.0.1 (fail-closed). If WebKitty is not yet cached, "
                        "either serve WebKitty from your local garlic-queue LAN IP or cache it once before switching DNS."
                    ),
                }
            )
        if has_disable_updates:
            findings.append(
                {
                    "severity": "INFO",
                    "issue": (
                        "Disable Updates dummy files (/update/PS4UPDATE.PUP & .net.temp) are "
                        "0-byte blockers: safe, non-bricking, and reversible via PS4 Explorer 2.0."
                    ),
                }
            )

        blocked = any(f["severity"] == "BLOCK" for f in findings)
        return {
            "ok": not blocked,
            "firmware": spec.firmware,
            "supported": spec.supported,
            "brick_risk": "none (non-persistent RAM exploit; zero flash writes)",
            "exploit_interference": "none when only one exploit is triggered per cold boot",
            "findings": findings,
            "recommended_host_urls": [WEBKITTY_PRIMARY_URL, WEBKITTY_MIRROR_URL],
            "self_host_repo": WEBKITTY_REPO_URL,
            "hardware_status": "Not assessed",
        }


class _PrivateLanReadOnlyHandler(http.server.SimpleHTTPRequestHandler):
    """Serves a cloned WebKitty directory read-only to private RFC 1918 LAN peers."""

    def _allow_peer(self) -> bool:
        peer_ip = self.client_address[0] if self.client_address else ""
        if _killswitch_reason() is not None:
            self.send_error(503, "Master Killswitch active")
            return False
        if not _is_private_or_loopback_ip(peer_ip):
            self.send_error(403, "Private LAN or loopback peers only")
            return False
        return True

    def _safe_path(self) -> bool:
        base = Path(self.directory).resolve()
        translated = Path(self.translate_path(self.path))
        try:
            resolved = translated.resolve()
            resolved.relative_to(base)
        except (OSError, ValueError):
            self.send_error(403, "Path outside WebKitty root blocked")
            return False
        return True

    def do_GET(self) -> None:
        if not self._allow_peer() or not self._safe_path():
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        if not self._allow_peer() or not self._safe_path():
            return
        super().do_HEAD()

    def do_POST(self) -> None:
        self.send_error(405, "Read-only WebKitty host")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class WebKittyLocalServer:
    """Safe, read-only local HTTP server for self-hosting a cloned WebKitty repo."""

    def __init__(
        self,
        webkitty_dir: str | Path,
        host: str = "127.0.0.1",
        port: int = DEFAULT_LOCAL_PORT,
    ) -> None:
        if _killswitch_reason() is not None:
            raise ValueError("Master Killswitch active; refusing to bind WebKitty host")
        if host != "0.0.0.0" and not _is_private_or_loopback_ip(host):
            raise ValueError("WebKittyLocalServer only binds to 0.0.0.0, loopback, or RFC 1918 LAN")
        if port in RESERVED_GARLIC_PORTS or not (1024 <= int(port) <= 65535):
            raise ValueError(
                f"Port {port} conflicts with garlic-queue/PS4 ports; choose a free port like {DEFAULT_LOCAL_PORT}"
            )
        root = Path(webkitty_dir).resolve()
        if not root.is_dir() or not (root / "index.html").is_file():
            raise ValueError("webkitty_dir must be a cloned WebKitty directory containing index.html")
        self.root = root
        self.host = host
        self.port = int(port)
        self._httpd: socketserver.TCPServer | None = None

    def start(self) -> tuple[str, int]:
        handler = functools.partial(_PrivateLanReadOnlyHandler, directory=str(self.root))
        socketserver.TCPServer.allow_reuse_address = True
        self._httpd = socketserver.TCPServer((self.host, self.port), handler)
        return self._httpd.server_address[0], int(self._httpd.server_address[1])

    def serve_forever(self) -> None:
        if self._httpd is None:
            self.start()
        assert self._httpd is not None
        self._httpd.serve_forever()

    def close(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


_PLANNER = WebKittyPlanner()


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def _solve_helper(request: str) -> str:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    raw = (request or "").strip()
    if not raw:
        raise ValueError("pass a PS4 firmware like 9.00 or 14.02, or 'audit' / 'selfhost'")
    low = raw.lower()
    if low == "selfhost":
        return (
            f"Clone {WEBKITTY_REPO_URL} and serve read-only on private LAN port "
            f"{DEFAULT_LOCAL_PORT} (never collides with 8080/8082/8083/8084/8091). "
            "Zero flash writes; coexists with VUE/BD-JB/Garlic LLM."
        )
    if low == "audit":
        return (
            "WebKitty safety: RAM-only tethered exploit (4.50-14.02, PS4 only), "
            "zero flash/NAND writes, keep lower FW (9.00/11.00) if already there, "
            "never trigger 2 kernel exploits in one boot, pair with 127.0.0.1 + nanoDNS v0.4."
        )
    spec = _PLANNER.plan_for_firmware(raw, console="ps4", self_host=True)
    if not spec.supported:
        return f"PS4 {spec.firmware}: UNSUPPORTED ({spec.safety_warnings[0]})"
    garlic_ok = "yes" if spec.garlic_llm_v122_supported else "check version"
    return (
        f"PS4 {spec.firmware}: {spec.exploit_chain} -> {spec.recommended_goldhen}; "
        f"Garlic LLM v1.22={garlic_ok}; brick_risk=none; zero conflict with installed PKGs/VUE/BD-JB."
    )


def helper(settings: Any = None) -> Helper | None:
    if check(settings) is not None:
        return None
    return Helper("WEBKITTY", _solve_helper, HOW, rounds=3)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "ps4_webkitty_plan",
        "description": (
            "Return the safe ArabPixel/WebKitty + wobkot/Afterglow + GoldHEN plan "
            "and coexistence notes for a PS4 firmware (4.50-14.02)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "firmware": {"type": "string", "description": "PS4 firmware e.g. 9.00, 12.02, 14.02"},
                "console": {"type": "string", "description": "Must be ps4 (blocks non-PS4 targets)"},
                "existing_exploits": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Currently used exploits e.g. vue, bd-jb, pppwn",
                },
                "self_host": {"type": "boolean", "description": "Include local LAN hosting guidance"},
            },
            "required": ["firmware"],
        },
    },
    {
        "name": "ps4_webkitty_safety_audit",
        "description": (
            "Audit a PS4 WebKitty setup for port collisions, DNS safety, NP env "
            "risks, and non-interference with installed exploits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "firmware": {"type": "string"},
                "current_dns": {"type": "string"},
                "existing_exploits": {"type": "array", "items": {"type": "string"}},
                "local_port": {"type": "integer"},
                "has_disable_updates": {"type": "boolean"},
                "np_env": {"type": "string"},
            },
            "required": ["firmware"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    if name == "ps4_webkitty_plan":
        spec = _PLANNER.plan_for_firmware(
            str(args.get("firmware", "")),
            console=str(args.get("console", "ps4")),
            existing_exploits=args.get("existing_exploits"),
            self_host=bool(args.get("self_host", False)),
        )
        return {
            "firmware": spec.firmware,
            "supported": spec.supported,
            "recommended_goldhen": spec.recommended_goldhen,
            "exploit_chain": spec.exploit_chain,
            "garlic_llm_v122_supported": spec.garlic_llm_v122_supported,
            "primary_url": WEBKITTY_PRIMARY_URL,
            "mirror_url": WEBKITTY_MIRROR_URL,
            "repo_url": WEBKITTY_REPO_URL,
            "local_port": DEFAULT_LOCAL_PORT,
            "coexistence_notes": list(spec.coexistence_notes),
            "safety_warnings": list(spec.safety_warnings),
            "hardware_status": spec.hardware_status,
        }
    if name == "ps4_webkitty_safety_audit":
        return _PLANNER.audit_safety(
            firmware=str(args.get("firmware", "")),
            current_dns=str(args.get("current_dns", "")),
            existing_exploits=args.get("existing_exploits"),
            local_port=int(args.get("local_port", DEFAULT_LOCAL_PORT)),
            has_disable_updates=bool(args.get("has_disable_updates", False)),
            np_env=str(args.get("np_env", "np")),
        )
    raise ValueError(f"unknown tool: {name}")


def _self_test() -> int:
    assert len(NAME) <= 40
    assert len(ABOUT) <= 200 and "\n" not in ABOUT
    for tool in TOOLS:
        assert len(json.dumps(tool)) <= 1500
    h = helper(None)
    assert h is not None and len(h.describe()) <= 400
    res_1402 = call("ps4_webkitty_plan", {"firmware": "14.02", "existing_exploits": ["vue"]})
    assert res_1402["supported"] is True and "2.4b18.14" in res_1402["recommended_goldhen"]
    res_bad = call("ps4_webkitty_plan", {"firmware": "14.50"})
    assert res_bad["supported"] is False
    audit_clash = call("ps4_webkitty_safety_audit", {"firmware": "9.00", "local_port": 8080})
    assert audit_clash["ok"] is False
    print("ps4_webkitty_host_mod.py self-test OK")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    print(json.dumps(call("ps4_webkitty_plan", {"firmware": "14.02", "self_host": True}), indent=2))
