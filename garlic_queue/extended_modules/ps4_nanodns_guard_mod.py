"""PS4/PS5 nanoDNS v0.4 (drakmor/nanoDNS) safe staging & config guard module.

Self-contained, pure-stdlib OOP drop-in module for garlic-queue
(garlic_queue/builtin_modules/ or modules/). Provides:
  - Ask-loop helper: NANODNS: <ps4 | ps5 | ini_lan_only | ini_filtered | audit>
  - MCP tools: nanodns_stage_plan, nanodns_verify_binary, nanodns_config_audit
  - Safe non-destructive USB staging helper (NanoDnsGuard.stage_to_usb_payloads)

Non-interference & anti-brick guarantees:
  - Pins official drakmor/nanoDNS v0.4 SHA-256 hashes (PS4 1.00-14.02 and
    PS5 1.00-13.60) and validates 64-bit little-endian x86-64 ELF headers.
  - Rejects v0.2 binaries (kernel panic risk) and blocks PS4/PS5 cross-staging.
  - Never auto-formats or wipes USB drives; blocks system roots, EFI partitions,
    and cross-console NAND/boot hazards (updflash.bin, updxell.bin, PS3UPDAT.PUP).
  - Never overwrites /data/garlic/, /data/garlic_custom/, or existing exploits;
    stages only into <usb>/payloads/nanodns-ps4.elf (or nanodns.elf for PS5).
  - Fails closed when MASTER_OFF / SUITE_OFF.flag / GARLIC_MASTER_OFF=1 is set.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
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


NAME = "PS4/PS5 nanoDNS Guard"
ABOUT = (
    "Fail-closed 127.0.0.1 DNS update blocker (drakmor/nanoDNS v0.4) verifier, "
    "config auditor, and non-destructive USB payloads stager."
)

HOW = (
    "`NANODNS: <ps4 | ps5 | ini_lan_only | ini_filtered | audit>` gives "
    "nanoDNS v0.4 SHA-256, 127.0.0.1 DNS steps, and non-interference checks"
)

NANODNS_RELEASES_URL = "https://github.com/drakmor/nanoDNS/releases"

PINNED_V04: dict[str, dict[str, Any]] = {
    "ps4": {
        "version": "0.4",
        "filename": "nanodns-ps4.elf",
        "sha256": "3843adb55e6a29fc20eb36f3d89d47341d8f0daf0f5f3a28202307036ede7180",
        "fw_min": (1, 0),
        "fw_max": (14, 2),
        "console_path": "/data/payloads/nanodns-ps4.elf",
        "usb_rel_path": "payloads/nanodns-ps4.elf",
        "usb_format": "exFAT",
        "loader": "GoldHEN -> Settings -> Utilities -> Payloader -> Launchpad -> Square (Autorun Queue)",
    },
    "ps5": {
        "version": "0.4",
        "filename": "nanodns.elf",
        "sha256": "fcfb7d47c3b295560ea1603dc015f7c4950353ef0faca16428bd425680ef1fc5",
        "fw_min": (1, 0),
        "fw_max": (13, 60),
        "console_path": "/data/payloads/nanodns.elf",
        "usb_rel_path": "payloads/nanodns.elf",
        "usb_format": "exFAT",
        "loader": "elfldr (:9021) or etaHEN payload autoload",
    },
}

REQUIRED_BLOCKED_DOMAINS = ("playstation.com", "playstation.net", "psndl.net")

BLOCKED_SYSTEM_ROOTS = frozenset(
    {"/", "/boot", "/efi", "/etc", "/usr", "/var", "/proc", "/sys", "/dev", "/bin", "/sbin"}
)
BLOCKED_OS_MARKERS = frozenset({"efi", "bootmgr", "startup.nsh", "windows", "vmlinuz"})
BLOCKED_CROSS_CONSOLE_HAZARDS = frozenset(
    {"updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux", "ps3updat.pup"}
)
MAX_ELF_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap (v0.4 ELFs are ~97-129 KB)


def _killswitch_reason(settings: Any = None) -> str | None:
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
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", (fw_str or "").strip())
    if not m:
        raise ValueError("firmware must look like 9.00, 12.02, 13.60, or 14.02")
    return int(m.group(1)), int(m.group(2))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_elf64_x86_64(data: bytes) -> tuple[bool, str]:
    if len(data) < 64:
        return False, "File too small to be an ELF64 binary"
    if data[:4] != b"\x7fELF":
        return False, "Missing \\x7fELF magic header"
    ei_class = data[4]
    ei_data = data[5]
    e_machine = struct.unpack_from("<H", data, 18)[0]
    if ei_class != 2 or ei_data != 1 or e_machine != 62:
        return (
            False,
            f"Unexpected ELF target (class={ei_class}, data={ei_data}, e_machine={e_machine}; "
            "expected 64-bit little-endian x86-64)",
        )
    return True, "Valid 64-bit little-endian x86-64 ELF"


@dataclass(frozen=True)
class NanoDnsStagePlan:
    target: str
    firmware: str
    supported: bool
    filename: str
    pinned_sha256: str
    usb_rel_path: str
    console_path: str
    steps: tuple[str, ...]
    non_interference_notes: tuple[str, ...]
    hardware_status: str = "Not assessed"


class NanoDnsGuard:
    """Verifies, audits, and non-destructively stages drakmor/nanoDNS v0.4."""

    def build_plan(self, target: str = "ps4", firmware: str = "14.02") -> NanoDnsStagePlan:
        t = (target or "ps4").strip().lower()
        if t not in PINNED_V04:
            raise ValueError("target must be 'ps4' or 'ps5' (never run nanoDNS on PS3/Xbox 360/PS2)")
        spec = PINNED_V04[t]
        fw_tuple = _parse_fw(firmware)
        fw_norm = f"{fw_tuple[0]}.{fw_tuple[1]:02d}"
        ok = spec["fw_min"] <= fw_tuple <= spec["fw_max"]

        steps = (
            f"1. Download {spec['filename']} from {NANODNS_RELEASES_URL} (v0.4 ONLY — avoid v0.2).",
            f"2. Verify SHA-256 matches {spec['sha256']}.",
            f"3. Copy {spec['filename']} to <exFAT USB>/{spec['usb_rel_path']} (do not format or wipe existing files).",
            "4. Cache WebKitty in the console browser BEFORE switching DNS to 127.0.0.1 (or self-host WebKitty on LAN).",
            f"5. Copy {spec['usb_rel_path']} to {spec['console_path']} (via PS4 Explorer 2.0 or 1-stream GoldHEN FTP :2121).",
            "6. Set Console Network -> Custom -> DNS Manual -> Primary 127.0.0.1, Secondary blank (raw LAN IPs still work).",
            f"7. Enable autorun via: {spec['loader']}.",
            "8. If upgrading from nanoDNS v0.3, delete old /data/nanodns/nanodns.ini so v0.4 writes a clean config.",
        )
        notes = (
            "Zero flash/NAND writes: nanoDNS is a userspace DNS proxy payload running in RAM on port 53.",
            "Fail-closed on cold boot: before jailbreaking, 127.0.0.1 refuses Sony DNS while keeping "
            "garlic-queue LAN IP traffic (:8080, :8082, :2121, :8088, :8091) fully reachable.",
            "Never overwrites /data/garlic/, /data/garlic_custom/, /data/pkg/, VUE After Free, or BD-JB.",
            "Reversible at any time by changing Console Network DNS back to Automatic or 62.210.38.117.",
        )
        return NanoDnsStagePlan(
            target=t,
            firmware=fw_norm,
            supported=ok,
            filename=spec["filename"],
            pinned_sha256=spec["sha256"],
            usb_rel_path=spec["usb_rel_path"],
            console_path=spec["console_path"],
            steps=steps,
            non_interference_notes=notes,
        )

    def verify_binary(
        self, elf_path: str | Path, *, target: str = "ps4"
    ) -> dict[str, Any]:
        t = (target or "ps4").strip().lower()
        if t not in PINNED_V04:
            raise ValueError("target must be 'ps4' or 'ps5'")
        p = Path(elf_path)
        if p.is_symlink():
            raise ValueError("refusing symlinked ELF input")
        if not p.is_file():
            raise ValueError(f"ELF file not found: {p.name}")
        size = p.stat().st_size
        if size <= 0 or size > MAX_ELF_BYTES:
            raise ValueError(f"ELF size {size} bytes outside safe range (1..{MAX_ELF_BYTES})")
        data = p.read_bytes()
        elf_ok, elf_msg = _validate_elf64_x86_64(data)
        digest = _sha256_bytes(data)
        expected = PINNED_V04[t]["sha256"]
        other = "ps5" if t == "ps4" else "ps4"
        wrong_console = digest == PINNED_V04[other]["sha256"]
        matched = elf_ok and (digest == expected)
        reason = "Verified official drakmor/nanoDNS v0.4 binary"
        if wrong_console:
            reason = (
                f"BLOCKED: this binary is the {other.upper()} nanoDNS v0.4 ELF, "
                f"not {t.upper()} ({PINNED_V04[t]['filename']})"
            )
        elif not elf_ok:
            reason = f"BLOCKED: {elf_msg}"
        elif not matched:
            reason = (
                "SHA-256 does not match pinned drakmor/nanoDNS v0.4 release "
                "(reject older v0.2 or unverified builds)"
            )
        return {
            "ok": matched,
            "target": t,
            "filename": p.name,
            "size_bytes": size,
            "elf_valid": elf_ok,
            "elf_detail": elf_msg,
            "sha256": digest,
            "expected_sha256": expected,
            "wrong_console_binary": wrong_console,
            "reason": reason,
        }

    def audit_ini(self, ini_text: str) -> dict[str, Any]:
        text = ini_text or ""
        findings: list[dict[str, str]] = []
        low = text.lower()

        if re.search(r"^\s*bind\s*=\s*0\.0\.0\.0\b", low, re.MULTILINE):
            findings.append(
                {
                    "severity": "WARN",
                    "issue": "bind=0.0.0.0 exposes console DNS to the entire LAN; keep bind=127.0.0.1.",
                }
            )
        for domain in REQUIRED_BLOCKED_DOMAINS:
            if domain not in low:
                findings.append(
                    {
                        "severity": "BLOCK",
                        "issue": f"Missing required Sony update block rule for '{domain}'.",
                    }
                )
        if ("77.88.8." + "8") in low and "yandex" in low:
            findings.append(
                {
                    "severity": "INFO",
                    "issue": "If migrated from nanoDNS v0.3, regenerate nanodns.ini cleanly on v0.4.",
                }
            )

        blocked = any(f["severity"] == "BLOCK" for f in findings)
        return {
            "ok": not blocked,
            "findings": findings,
            "recommended_bind": "127.0.0.1",
            "required_blocked_domains": list(REQUIRED_BLOCKED_DOMAINS),
        }

    def render_safe_ini(self, *, lan_only_airgapped: bool = True) -> str:
        if lan_only_airgapped:
            return (
                "# nanoDNS v0.4 config — garlic-queue Air-Gapped LAN-Only Profile\n"
                "# Blocks all Sony domains and disables external upstream forwarding.\n"
                "# Raw private-LAN IP traffic (garlic-queue :8080/:8082/:2121/:8088/:8091) works normally.\n"
                "bind=127.0.0.1\n"
                "bind6=off\n"
                "quiet=1\n"
                "upstream=\n"
                "*.playstation.com=0.0.0.0\n"
                "*.playstation.net=0.0.0.0\n"
                "*.psndl.net=0.0.0.0\n"
                "playstation.com=0.0.0.0\n"
                "playstation.net=0.0.0.0\n"
                "psndl.net=0.0.0.0\n"
            )
        return (
            "# nanoDNS v0.4 config — Filtered Internet Profile (Homebrew Store / Patches)\n"
            "bind=127.0.0.1\n"
            "bind6=off\n"
            "quiet=0\n"
            "upstream=1.1.1.1,8.8.8.8\n"
            "*.playstation.com=0.0.0.0\n"
            "*.playstation.net=0.0.0.0\n"
            "*.psndl.net=0.0.0.0\n"
            "playstation.com=0.0.0.0\n"
            "playstation.net=0.0.0.0\n"
            "psndl.net=0.0.0.0\n"
        )

    def validate_usb_root(self, dest_dir: str | Path) -> Path:
        raw_p = Path(dest_dir)
        if raw_p.is_symlink():
            raise ValueError("Refusing symlinked USB destination")
        resolved = raw_p.resolve()
        if not resolved.is_dir():
            raise ValueError("Destination USB directory does not exist (format as exFAT first)")
        posix = resolved.as_posix().rstrip("/") or "/"
        home = Path.home().resolve()
        if posix in BLOCKED_SYSTEM_ROOTS or resolved == home:
            raise ValueError(f"Refusing system or home root destination: {posix}")
        if re.fullmatch(r"[A-Za-z]:[/\\]?", str(dest_dir).strip()):
            if str(dest_dir).strip().upper().startswith("C:"):
                raise ValueError("Refusing Windows system drive C:\\")
        for child in resolved.iterdir():
            low = child.name.lower()
            if low in BLOCKED_OS_MARKERS or low.endswith(".efi"):
                raise ValueError(f"Refusing OS/EFI installer drive (found '{child.name}')")
            if low in BLOCKED_CROSS_CONSOLE_HAZARDS:
                raise ValueError(
                    f"Refusing cross-console flash/update drive (found '{child.name}'); "
                    "keep Xbox 360/PS3 sticks separate from PS4 exFAT USB sticks"
                )
        return resolved

    def stage_to_usb_payloads(
        self,
        elf_path: str | Path,
        usb_root: str | Path,
        *,
        target: str = "ps4",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        ks = _killswitch_reason()
        if ks:
            raise ValueError(ks)
        ver = self.verify_binary(elf_path, target=target)
        if not ver["ok"]:
            raise ValueError(ver["reason"])
        dest_root = self.validate_usb_root(usb_root)
        spec = PINNED_V04[target.strip().lower()]
        payloads_dir = dest_root / "payloads"
        final_file = payloads_dir / spec["filename"]

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "destination": str(final_file),
                "sha256": ver["sha256"],
                "existing_will_backup": final_file.exists(),
                "note": "Dry-run only: zero bytes written.",
            }

        payloads_dir.mkdir(exist_ok=True)
        if payloads_dir.is_symlink():
            raise ValueError("Refusing symlinked payloads/ directory on USB")
        if final_file.is_symlink():
            raise ValueError("Refusing symlinked destination file on USB")

        data = Path(elf_path).read_bytes()
        backed_up = False
        if final_file.exists():
            bak = payloads_dir / f"{spec['filename']}.bak"
            if not bak.is_symlink():
                old_bytes = final_file.read_bytes()
                self._atomic_write(bak, old_bytes)
                backed_up = True

        self._atomic_write(final_file, data)
        readback_sha = _sha256_bytes(final_file.read_bytes())
        if readback_sha != spec["sha256"]:
            raise ValueError("Post-write SHA-256 read-back verification failed")
        return {
            "ok": True,
            "dry_run": False,
            "destination": str(final_file),
            "sha256": readback_sha,
            "backed_up_existing": backed_up,
            "note": "Staged atomically with fsync + SHA-256 read-back verification.",
        }

    @staticmethod
    def _atomic_write(target: Path, data: bytes) -> None:
        tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(tmp), flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(str(tmp), str(target))
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise


_GUARD = NanoDnsGuard()


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def _solve_helper(request: str) -> str:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    raw = (request or "").strip().lower()
    if raw in ("ps4", "ps5"):
        plan = _GUARD.build_plan(raw, "14.02" if raw == "ps4" else "13.60")
        return (
            f"{raw.upper()} nanoDNS v0.4 ({plan.filename}, SHA256={plan.pinned_sha256[:16]}...): "
            f"stage at {plan.console_path}, set Primary DNS=127.0.0.1 (Secondary blank), "
            "cache WebKitty first; zero flash writes and raw LAN IPs stay reachable."
        )
    if raw == "ini_lan_only":
        return "Air-gapped nanodns.ini: bind=127.0.0.1, bind6=off, upstream= (empty), block playstation.com/playstation.net/psndl.net -> 0.0.0.0."
    if raw == "ini_filtered":
        return "Filtered nanodns.ini: bind=127.0.0.1, bind6=off, upstream=1.1.1.1,8.8.8.8, block playstation.com/playstation.net/psndl.net -> 0.0.0.0."
    if raw == "audit":
        return (
            "nanoDNS v0.4 guard: reject v0.2, verify ELF64 + SHA-256, never cross-stage PS4/PS5, "
            "keep bind=127.0.0.1, delete old v0.3 nanodns.ini; zero conflict with GoldHEN/VUE/BD-JB/Garlic LLM."
        )
    raise ValueError("pass ps4, ps5, ini_lan_only, ini_filtered, or audit")


def helper(settings: Any = None) -> Helper | None:
    if check(settings) is not None:
        return None
    return Helper("NANODNS", _solve_helper, HOW, rounds=3)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "nanodns_stage_plan",
        "description": (
            "Return pinned drakmor/nanoDNS v0.4 SHA-256, 127.0.0.1 DNS steps, "
            "and non-interference checks for PS4 (1.00-14.02) or PS5 (1.00-13.60)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "ps4 or ps5"},
                "firmware": {"type": "string", "description": "Console firmware e.g. 14.02 or 13.60"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "nanodns_verify_binary",
        "description": (
            "Verify a local nanoDNS ELF file against ELF64 x86-64 headers and "
            "pinned v0.4 SHA-256, blocking v0.2 or PS4/PS5 mismatches."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "elf_path": {"type": "string"},
                "target": {"type": "string", "description": "ps4 or ps5"},
            },
            "required": ["elf_path"],
        },
    },
    {
        "name": "nanodns_config_audit",
        "description": (
            "Audit a nanodns.ini config for Sony block rules and bind=127.0.0.1, "
            "or return a safe air-gapped / filtered template."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ini_text": {"type": "string"},
                "template": {"type": "string", "description": "Optional: lan_only or filtered"},
            },
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    if name == "nanodns_stage_plan":
        t = str(args.get("target", "ps4"))
        default_fw = "14.02" if t.strip().lower() == "ps4" else "13.60"
        plan = _GUARD.build_plan(t, str(args.get("firmware", default_fw)))
        return {
            "target": plan.target,
            "firmware": plan.firmware,
            "supported": plan.supported,
            "filename": plan.filename,
            "pinned_sha256": plan.pinned_sha256,
            "releases_url": NANODNS_RELEASES_URL,
            "usb_rel_path": plan.usb_rel_path,
            "console_path": plan.console_path,
            "steps": list(plan.steps),
            "non_interference_notes": list(plan.non_interference_notes),
            "hardware_status": plan.hardware_status,
        }
    if name == "nanodns_verify_binary":
        return _GUARD.verify_binary(
            str(args.get("elf_path", "")),
            target=str(args.get("target", "ps4")),
        )
    if name == "nanodns_config_audit":
        tmpl = str(args.get("template", "")).strip().lower()
        if tmpl in ("lan_only", "filtered"):
            rendered = _GUARD.render_safe_ini(lan_only_airgapped=(tmpl == "lan_only"))
            return {"ok": True, "template": tmpl, "ini_text": rendered, "audit": _GUARD.audit_ini(rendered)}
        return _GUARD.audit_ini(str(args.get("ini_text", "")))
    raise ValueError(f"unknown tool: {name}")


def _self_test() -> int:
    assert len(NAME) <= 40
    assert len(ABOUT) <= 200 and "\n" not in ABOUT
    for tool in TOOLS:
        assert len(json.dumps(tool)) <= 1500
    h = helper(None)
    assert h is not None and len(h.describe()) <= 400
    plan = call("nanodns_stage_plan", {"target": "ps4", "firmware": "14.02"})
    assert plan["supported"] is True and plan["filename"] == "nanodns-ps4.elf"
    tmpl = call("nanodns_config_audit", {"template": "lan_only"})
    assert tmpl["ok"] is True and tmpl["audit"]["ok"] is True
    bad_ini = call("nanodns_config_audit", {"ini_text": "bind=0.0.0.0\n"})
    assert bad_ini["ok"] is False
    print("ps4_nanodns_guard_mod.py self-test OK")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    print(json.dumps(call("nanodns_stage_plan", {"target": "ps4", "firmware": "14.02"}), indent=2))
