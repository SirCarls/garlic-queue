#!/usr/bin/env python3
"""Unified Private-LAN Network Transfer Hub for ALL 9 Ethernet-Capable Consoles.

Covers every Ethernet console with per-IP 1-stream safety locks (scales safely to unlimited consoles on LAN):
  1. Xbox 360        — 100BASE-TX RJ-45  -> Aurora/XeXMenu FTP :21 (blocks root default.xex E71 & /Flash/)
  2. PlayStation 3   — Gigabit Ethernet  -> webMAN MOD FTP :21 (blocks /dev_flash, /dev_blind, /dev_rewrite)
  3. PlayStation 4   — Gigabit Ethernet  -> GoldHEN FTP :2121 + raw TCP Payloader :9090 (blocks /system, /update)
  4. PlayStation 5   — Gigabit Ethernet  -> etaHEN FTP :2121 + raw TCP ELF Loader :9021 (blocks /system, /update)
  5. PlayStation 2   — 100BASE-TX (Slim / Phat Sony Adapter) -> wLaunchELF PS2Net FTP :21 + ps2link (:18193/:18194) + ps2netfs (:18195)
  6. Original Xbox   — 100BASE-TX RJ-45  -> Rocky5/UnleashX/XBMC FTP :21 (blocks /C/ dashboard)
  7. Wii U           — USB Ethernet (AX88772) / LAN -> FTPiiU Everywhere :21 (blocks storage_slc / storage_mlc/sys)
  8. Nintendo Switch — OLED Dock / USB LAN -> ftpd :5000 (blocks /atmosphere/package3, /bootloader/)
  9. Sega Dreamcast  — Broadband Adapter (HIT-0400/0401) -> dcload-ip / dc-tool-ip (UDP/TCP :31313)

(Non-Ethernet consoles like N64 use SummerCart64 USB / EverDrive SD; GameCube BBA optional via Swiss/psoload.)
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.oracles.ftp_client_manager import ConsoleFtpClient
from garlic_suite.oracles.ftp_delivery import SafeFtpDeliverer


@dataclass(frozen=True)
class EthernetConsoleProtocol:
    console_id: str
    display_name: str
    ethernet_hardware: str
    transports: tuple[str, ...]
    default_ports: dict[str, int]
    allowed_extensions: tuple[str, ...]
    safe_destinations: tuple[str, ...]
    notes: str


ALL_9_ETHERNET_CONSOLES: dict[str, EthernetConsoleProtocol] = {
    "x360": EthernetConsoleProtocol(
        "x360", "Xbox 360", "Built-in 100BASE-TX RJ-45", ("ftp",), {"ftp": 21},
        (".xex", ".elf", ".ini", ".bin"), ("/Hdd1/Homebrew/", "/Usb0/BadUpdatePayload/"),
        "Connect Ethernet AFTER ABadAvatar/XeUnshackle loads. NEVER upload default.xex to root (E71 hazard).",
    ),
    "ps3": EthernetConsoleProtocol(
        "ps3", "PlayStation 3", "Built-in Gigabit Ethernet (all Fat/Slim/Super Slim)", ("ftp",), {"ftp": 21},
        (".pkg", ".self", ".sprx", ".elf"), ("/dev_hdd0/packages/", "/dev_hdd0/tmp/"),
        "Run Enable HEN first; 1-stream webMAN MOD FTP :21.",
    ),
    "ps4": EthernetConsoleProtocol(
        "ps4", "PlayStation 4", "Built-in Gigabit Ethernet (Fat/Slim/Pro)", ("ftp", "tcp_payload"),
        {"ftp": 2121, "tcp_payload": 9090, "webkitty_payload": 9020},
        (".pkg", ".elf", ".bin", ".prx"), ("/data/pkg/", "/data/garlic_custom/models/", "/data/payloads/"),
        "GoldHEN FTP :2121 for .pkg & model folders (1 stream per PS4 IP); TCP :9090 for raw .bin/.elf payloads.",
    ),
    "ps5": EthernetConsoleProtocol(
        "ps5", "PlayStation 5", "Built-in Gigabit Ethernet", ("ftp", "tcp_elf"),
        {"ftp": 2121, "tcp_elf": 9021},
        (".elf", ".pkg", ".bin"), ("/data/homebrew/", "/data/pkg/"),
        "etaHEN FTP :2121 for files; raw TCP :9021 streams ELF payloads directly to memory.",
    ),
    "ps2": EthernetConsoleProtocol(
        "ps2", "PlayStation 2", "Built-in 100BASE-TX (Slim) or Sony Network Adapter (Phat)",
        ("ftp", "ps2client"), {"ftp": 21, "ps2link_tcp": 18193, "ps2link_udp": 18194, "ps2netfs": 18195},
        (".elf", ".irx", ".tsv"), ("/mass/0/GARLIC_PS2/", "/mc/0/APPS/"),
        "Supports wLaunchELF PS2Net FTP :21 (1-stream) OR ps2client/ps2link over LAN; falls back to FAT32 MBR USB on GameStar SATA clones.",
    ),
    "xbox": EthernetConsoleProtocol(
        "xbox", "Original Xbox", "Built-in 100BASE-TX RJ-45", ("ftp",), {"ftp": 21},
        (".xbe", ".bin", ".ini"), ("/E/Apps/GarlicOracle/", "/F/Apps/"),
        "UnleashX/XBMC FTP :21; /C/ dashboard partition is hard-blocked.",
    ),
    "wiiu": EthernetConsoleProtocol(
        "wiiu", "Wii U", "USB Ethernet (ASIX AX88772) or Wi-Fi LAN", ("ftp",), {"ftp": 21},
        (".wuhb", ".rpx", ".elf"), ("/fs/vol/external01/wiiu/apps/", "/wiiu/apps/"),
        "Aroma FTPiiU Everywhere :21 (keep system-file access OFF).",
    ),
    "switch": EthernetConsoleProtocol(
        "switch", "Nintendo Switch", "OLED Dock Ethernet / USB LAN or Wi-Fi", ("ftp",), {"ftp": 5000},
        (".nro", ".nsp"), ("/switch/garlic_oracle/",),
        "Atmosphere ftpd :5000 (1-stream safe).",
    ),
    "dreamcast": EthernetConsoleProtocol(
        "dreamcast", "Sega Dreamcast", "Broadband Adapter (HIT-0400/0401 RTL8139)", ("dcload_ip",), {"dcload_ip": 31313},
        (".elf", ".bin"), ("/dcload/",),
        "Transfers .elf/.bin over private LAN via dc-tool-ip (dcload-ip UDP/TCP :31313).",
    ),
}


class PerHostStreamLockPool:
    """Enforces strictly 1 concurrent transfer stream per console IP while allowing parallel transfers to DIFFERENT consoles."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def lock_for(self, host: str) -> threading.Lock:
        key = (host or "").strip().lower()
        with self._guard:
            lk = self._locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._locks[key] = lk
            return lk


class NetworkConsoleTransferHub:
    """Unified fail-closed LAN transfer hub for all 9 Ethernet consoles (FTP, TCP Payload/ELF, ps2client, dc-tool-ip)."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.ftp_client = ConsoleFtpClient(self.suite_root)
        self.validator = SafeFtpDeliverer(self.suite_root)
        self.host_locks = PerHostStreamLockPool()

    def list_consoles(self) -> dict[str, Any]:
        return {k: asdict(v) for k, v in ALL_9_ETHERNET_CONSOLES.items()}

    def plan_or_transfer(
        self,
        *,
        console_id: str,
        host: str,
        local_file: str | Path,
        transport: str = "",
        remote_path: str = "",
        port: int | None = None,
        user: str | None = None,
        password: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        self.killswitch.assert_running()
        cid = (console_id or "").strip().lower()
        if cid not in ALL_9_ETHERNET_CONSOLES:
            return {"ok": False, "error": f"unknown_ethernet_console:{cid}. Supported: {sorted(ALL_9_ETHERNET_CONSOLES)}"}
        if not is_private_or_loopback(host):
            return {"ok": False, "error": f"non_private_lan_host_blocked:{host}"}

        proto = ALL_9_ETHERNET_CONSOLES[cid]
        mode = (transport or proto.transports[0]).strip().lower()
        if mode not in proto.transports:
            return {"ok": False, "error": f"transport_{mode}_unsupported_for_{cid}; allowed={proto.transports}"}

        p_local = Path(local_file)
        art = self.validator.validate_artifact(p_local)
        if not art["ok"]:
            return {"ok": False, "error": art["error"], "artifact": art}
        if art["ext"] not in proto.allowed_extensions:
            return {"ok": False, "error": f"extension_{art['ext']}_not_allowed_for_{cid}; allowed={proto.allowed_extensions}"}

        # Serialize per console IP (1 stream per console, unlimited different consoles concurrently!)
        with self.host_locks.lock_for(host):
            if mode == "ftp":
                return self.ftp_client.upload_file(
                    console_id=cid, host=host, local_file=p_local, remote_path=remote_path,
                    port=port, user=user, password=password, dry_run=dry_run,
                )

            if mode in ("tcp_payload", "tcp_elf"):
                use_port = port if port is not None else proto.default_ports[mode]
                plan = {
                    "ok": True, "dry_run": dry_run, "console": cid, "transport": mode,
                    "endpoint": f"tcp://{host}:{use_port}", "artifact": art,
                }
                if dry_run:
                    return plan
                sent = 0
                with socket.create_connection((host, use_port), timeout=30) as sock, p_local.open("rb") as fh:
                    while True:
                        self.killswitch.assert_running()
                        buf = fh.read(65536)
                        if not buf:
                            break
                        sock.sendall(buf)
                        sent += len(buf)
                return {**plan, "dry_run": False, "uploaded": True, "bytes_sent": sent}

            if mode == "ps2client":
                exe = shutil.which("ps2client") or "ps2client"
                cmd = [exe, "-h", host, "excee", f"host:{p_local.name}"]
                plan = {
                    "ok": True, "dry_run": dry_run, "console": "ps2", "transport": "ps2client",
                    "endpoint": f"ps2link://{host}:18193", "command": cmd, "artifact": art,
                }
                if dry_run:
                    return plan
                if not shutil.which("ps2client"):
                    return {"ok": False, "error": "ps2client_not_installed_use_ftp_or_usb", "plan": plan}
                proc = subprocess.run(cmd, cwd=p_local.parent, capture_output=True, text=True, timeout=60)
                return {**plan, "dry_run": False, "returncode": proc.returncode, "stdout": proc.stdout[:500], "stderr": proc.stderr[:500], "ok": proc.returncode == 0}

            if mode == "dcload_ip":
                exe = shutil.which("dc-tool-ip") or shutil.which("dc-tool") or "dc-tool-ip"
                cmd = [exe, "-t", host, "-x", str(p_local)]
                plan = {
                    "ok": True, "dry_run": dry_run, "console": "dreamcast", "transport": "dcload_ip",
                    "endpoint": f"dcload-ip://{host}:31313", "command": cmd, "artifact": art,
                }
                if dry_run:
                    return plan
                if not (shutil.which("dc-tool-ip") or shutil.which("dc-tool")):
                    return {"ok": False, "error": "dc_tool_ip_not_installed", "plan": plan}
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                return {**plan, "dry_run": False, "returncode": proc.returncode, "stdout": proc.stdout[:500], "stderr": proc.stderr[:500], "ok": proc.returncode == 0}

        return {"ok": False, "error": f"unhandled_transport:{mode}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified Private-LAN Transfer Hub for ALL 9 Ethernet Consoles.")
    parser.add_argument("--list", action="store_true", help="List all 9 Ethernet consoles & transports")
    parser.add_argument("--console", default="")
    parser.add_argument("--host", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--transport", default="")
    parser.add_argument("--remote", default="")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    hub = NetworkConsoleTransferHub()
    if args.list or not args.console:
        print(json.dumps(hub.list_consoles(), indent=2))
        return 0
    res = hub.plan_or_transfer(
        console_id=args.console, host=args.host, local_file=args.file,
        transport=args.transport, remote_path=args.remote, dry_run=not args.execute,
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
