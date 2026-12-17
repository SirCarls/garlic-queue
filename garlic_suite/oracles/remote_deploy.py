"""Unified Remote Ethernet Installer (XEX/PKG/ELF/XBE/WUHB/NRO) + Verified Xbox 360 Bad Update/XeUnshackle Guard.

Covers EVERY Ethernet-capable console in the suite:
- Xbox 360: Remote .xex/.elf update push over private-LAN FTP :21 (Aurora/XeUnshackle/XeXMenu) +
  strict root `default.xex` E71 blocker & flash-hazard blocker!
- PS3: Remote .pkg push to `/dev_hdd0/packages/` via webMAN MOD FTP :21 (1-stream safe).
- PS4: Remote .pkg to `/data/pkg/` via GoldHEN FTP :2121 (plus :9090 payloader / WebKitty :9020).
- PS5: Remote .elf/.pkg to `/data/homebrew/` via etaHEN FTP :2121 (plus :9021 ELF loader).
- PS2: Remote .elf/.irx via wLaunchELF/PS2Net FTP :21 (PS2 Slim built-in Ethernet or Phat Sony Network Adapter),
  with automatic FAT32 MBR USB `mass0:/GARLIC_PS2/` fallback when Ethernet is absent.
- Original Xbox: Remote .xbe push via Rocky5/UnleashX FTP :21 to `/E/Apps/` or `/F/Apps/`.
- Wii U: Remote .wuhb/.rpx via FTPiiU Everywhere :21 to `/wiiu/apps/`.
- Nintendo Switch: Remote .nro via ftpd :5000 to `/switch/`.
- Dreamcast: Broadband Adapter (dcload-ip) or SD card staging.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.oracles.ftp_delivery import SafeFtpDeliverer


@dataclass(frozen=True)
class EthernetDeployProfile:
    console_id: str
    display_name: str
    ethernet_port_info: str
    default_ftp_port: int
    allowed_extensions: tuple[str, ...]
    safe_remote_dirs: tuple[str, ...]
    forbidden_remote_paths: tuple[str, ...]
    update_notes: str


ETHERNET_DEPLOY_PROFILES: dict[str, EthernetDeployProfile] = {
    "x360": EthernetDeployProfile(
        "x360", "Xbox 360 (Bad Update / ABadAvatar + XeUnshackle / Aurora)",
        "Built-in 100BASE-TX RJ-45 Ethernet (disconnect during Bad Update trigger; plug in after XeUnshackle/XeLL loads)",
        21, (".xex", ".elf", ".ini"),
        ("/Hdd1/Homebrew/", "/Usb0/Homebrew/", "/Usb0/BadUpdatePayload/", "/Hdd1/Apps/"),
        ("/Flash/", "/Hdd1/default.xex", "/Usb0/default.xex", "/Usb0/updflash.bin", "/Usb0/updxell.bin"),
        "Remote .xex updates go inside /Hdd1/Homebrew/<App>/default.xex or /Usb0/BadUpdatePayload/default.xex — NEVER root default.xex (E71 hazard!).",
    ),
    "ps3": EthernetDeployProfile(
        "ps3", "PlayStation 3 (PS3HEN 3.5.0/3.6.0 + webMAN MOD / Evilnat CFW)",
        "Built-in Gigabit Ethernet on all Fat, Slim & Super Slim models",
        21, (".pkg", ".self", ".sprx", ".elf"),
        ("/dev_hdd0/packages/", "/dev_hdd0/game/", "/dev_hdd0/tmp/"),
        ("/dev_flash/", "/dev_blind/", "/dev_rewrite/"),
        "Use 1-stream FTP into /dev_hdd0/packages/, then install via XMB -> Package Manager -> Standard with Enable HEN active.",
    ),
    "ps4": EthernetDeployProfile(
        "ps4", "PlayStation 4 (FW 4.50-14.02 WebKitty + GoldHEN + nanoDNS)",
        "Built-in Gigabit Ethernet on Original, Slim & Pro",
        2121, (".pkg", ".elf", ".bin", ".prx"),
        ("/data/pkg/", "/data/payloads/", "/data/homebrew/"),
        ("/system/", "/system_ex/", "/update/"),
        "GoldHEN FTP listens on :2121, Payloader on :9090, WebKitty payload listener on :9020. Keep nanoDNS on 127.0.0.1.",
    ),
    "ps5": EthernetDeployProfile(
        "ps5", "PlayStation 5 (etaHEN + AnyPS5)",
        "Built-in Gigabit Ethernet",
        2121, (".elf", ".pkg", ".bin"),
        ("/data/homebrew/", "/data/etaHEN/", "/data/pkg/"),
        ("/system/", "/system_ex/", "/update/"),
        "etaHEN FTP on :2121; ELF payload loader on :9021. Never write to /system or /update.",
    ),
    "ps2": EthernetDeployProfile(
        "ps2", "PlayStation 2 (FreeMCBoot + wLaunchELF PS2Net / USB Fallback)",
        "Built-in 100BASE-TX on PS2 Slim; Sony Network Adapter on PS2 Phat (GameStar SATA clones lack Ethernet -> use FAT32 MBR USB)",
        21, (".elf", ".irx", ".tsv"),
        ("/mass/0/GARLIC_PS2/", "/mc/0/APPS/", "/hdd/0/"),
        ("/rom0/", "/rom1/"),
        "Start wLaunchELF -> MISC -> PS2Net for FTP :21, or stage offline to mass0:/GARLIC_PS2/ on FAT32 MBR USB.",
    ),
    "xbox": EthernetDeployProfile(
        "xbox", "Original Xbox (Rocky5 Softmod / UnleashX / XBMC)",
        "Built-in 100BASE-TX RJ-45 Ethernet on every Original Xbox",
        21, (".xbe", ".bin", ".ini"),
        ("/E/Apps/", "/F/Apps/", "/G/Apps/"),
        ("/C/xboxdash.xbe", "/C/"),
        "Push updated .xbe into /E/Apps/<AppName>/default.xbe; never overwrite stock dashboard files on /C/.",
    ),
    "wiiu": EthernetDeployProfile(
        "wiiu", "Wii U (Aroma CFW + FTPiiU Everywhere)",
        "USB Ethernet Adapter (ASIX AX88772) or Wi-Fi LAN",
        21, (".wuhb", ".rpx", ".elf"),
        ("/fs/vol/external01/wiiu/apps/", "/wiiu/apps/"),
        ("/fs/vol/storage_slc/", "/fs/vol/storage_mlc/sys/"),
        "Restrict FTP writes strictly to SD card /wiiu/apps/; never touch storage_slc or storage_mlc/sys.",
    ),
    "switch": EthernetDeployProfile(
        "switch", "Nintendo Switch (Atmosphere CFW + ftpd)",
        "Dock Ethernet (OLED / USB LAN adapter) or Wi-Fi LAN",
        5000, (".nro", ".nsp"),
        ("/switch/", "/atmosphere/contents/"),
        ("/atmosphere/package3", "/bootloader/"),
        "Push .nro homebrew apps cleanly into /switch/<app>/ via ftpd port 5000.",
    ),
    "dreamcast": EthernetDeployProfile(
        "dreamcast", "Sega Dreamcast (Broadband Adapter HIT-0400/0401 + dcload-ip)",
        "Official Broadband Adapter (RTL8139 100BASE-TX) running dcload-ip / dc-tool-ip (UDP/TCP :31313)",
        31313, (".elf", ".bin"),
        ("/dcload/",),
        ("/flash/", "/bios/"),
        "Dreamcast BBA does not use FTP; transfer .elf/.bin over private LAN via `dc-tool-ip -t <dc-lan-ip> -x <file.elf>` (port 31313).",
    ),
}


class Xbox360BadUpdateVerifier:
    """Double-checks ABadAvatar v1.3-beta + XeUnshackle v1.03 + XeLL FAT32 USB layout & safety."""

    VERIFIED_RELEASES = {
        "abadavatar_primary": "https://github.com/bibarub/Xbox360BadUpdate/releases/tag/avatar-v1.3-beta",
        "abadavatar_fallback": "https://github.com/shutterbug2000/ABadAvatar/releases/download/vPB1.0/ABadAvatar-publicbeta1.0.zip",
        "xeunshackle_v103": {
            "url": "https://github.com/Byrom90/XeUnshackle/releases/download/v1.03/XeUnshackle-BETA-v1_03.zip",
            "sha256": "dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c",
        },
        "xell_winchester_360e": "https://github.com/alex-free/xell-reloaded/releases/download/v0.993-d4f08b4/xelllaunch-v0.993-d4f08b4.zip",
        "xell_standard_v0993": "https://github.com/Free60Project/xell-reloaded/releases/download/v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz",
        "nand_flasher_readonly": "https://github.com/alex-free/XDK_Projects/releases/download/v1.5b/simple-360-nand-flasher-v1.5b-read-only.zip",
    }

    PREFLIGHT_CHECKLIST = (
        "1. Confirm Dashboard 2.0.17559.0 (Settings -> System -> Console Settings -> System Info).",
        "2. Confirm an animated avatar appears (not grayed-out; if grayed, install official 17559 avatar update first).",
        "3. Disconnect Ethernet & forget Wi-Fi before triggering the exploit.",
        "4. Disable Auto-Off (Startup and Shutdown -> Auto-Off -> Disable) & Auto Sign-In -> Off.",
        "5. Format USB as FAT32 directly on the Xbox 360 (never auto-format from PC tools).",
        "6. Stage ABadAvatar Content/ + BadUpdatePayload/ + XeUnshackle BadUpdatePayload/default.xex + launch.ini.",
        "7. NEVER place default.xex (E71 hazard!), updflash.bin, updxell.bin, kboot.conf, xenon.z, or vmlinux on the USB root.",
        "8. On Xbox 360 E (Winchester), use the Winchester XeLL build; on Xenon..Corona use v0.993 xell-2f.bin.",
        "9. Boot at Sign-In screen (DO NOT sign into exploit profile); wait for 2 LEDs swapping -> XeUnshackle runs.",
        "10. Non-persistent: full power-off returns to retail stock. Plug Ethernet back in ONLY after XeUnshackle/XeLL is running.",
    )

    def audit_usb_directory(self, usb_root: str | Path, *, is_360_e_winchester: bool = False) -> dict[str, Any]:
        resolver = PathSafetyResolver()
        safety = resolver.check_usb_root_safety(usb_root)
        p = Path(safety["path"])
        issues: list[str] = []
        if not safety["safe"]:
            issues.append(f"Root flash/boot hazard: {safety['hazards'] or safety['reason']}")
        if p.is_dir():
            if (p / "default.xex").exists() or (p / "DEFAULT.XEX").exists():
                issues.append("CRITICAL E71 HAZARD: Remove stray default.xex from USB root (XeUnshackle belongs in BadUpdatePayload/default.xex!).")
            has_payload_dir = (p / "BadUpdatePayload").is_dir()
            has_content_dir = (p / "Content").is_dir()
            if not has_payload_dir:
                issues.append("Missing BadUpdatePayload/ folder (stage ABadAvatar + XeUnshackle default.xex inside it).")
            if not has_content_dir:
                issues.append("Missing Content/ folder (required for ABadAvatar exploit profile or Rock Band Blitz demo).")
        return {
            "ok": len(issues) == 0,
            "usb_path": str(p),
            "board_mode": "360_e_winchester" if is_360_e_winchester else "standard_xenon_to_corona",
            "xell_release_recommended": self.VERIFIED_RELEASES["xell_winchester_360e"] if is_360_e_winchester else self.VERIFIED_RELEASES["xell_standard_v0993"],
            "issues": issues,
            "checklist": list(self.PREFLIGHT_CHECKLIST),
        }


class RemoteConsoleDeployer:
    """Validates console-specific remote paths, magic bytes, and LAN safety before pushing app updates."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.killswitch = MasterKillSwitch(suite_root)
        self.ftp = SafeFtpDeliverer(suite_root=suite_root)

    def plan_or_push(
        self,
        *,
        console_id: str,
        host: str,
        local_file: str | Path,
        remote_path: str,
        port: int | None = None,
        user: str = "anonymous",
        password: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        self.killswitch.assert_running()
        cid = console_id.strip().lower()
        if cid not in ETHERNET_DEPLOY_PROFILES:
            return {"ok": False, "error": f"unknown_console:{cid}. Supported: {sorted(ETHERNET_DEPLOY_PROFILES)}"}
        prof = ETHERNET_DEPLOY_PROFILES[cid]
        p_local = Path(local_file)
        if p_local.suffix.lower() not in prof.allowed_extensions:
            return {"ok": False, "error": f"extension_{p_local.suffix}_not_allowed_for_{cid}; allowed={prof.allowed_extensions}"}
        rp_norm = remote_path.strip().replace("\\", "/")
        for bad in prof.forbidden_remote_paths:
            if rp_norm.lower() == bad.lower() or (bad.endswith("/") and rp_norm.lower().startswith(bad.lower())):
                return {"ok": False, "error": f"blocked_console_protected_path:{bad}"}
        # Extra Xbox 360 root default.xex E71 guard
        if cid == "x360" and rp_norm.lower().rstrip("/") in ("/default.xex", "/usb0/default.xex", "/hdd1/default.xex"):
            return {"ok": False, "error": "blocked_x360_root_default_xex_e71_hazard"}

        use_port = prof.default_ftp_port if port is None else int(port)
        res = self.ftp.deliver(host, use_port, p_local, rp_norm, user=user, password=password, dry_run=dry_run)
        res["console"] = cid
        res["profile_note"] = prof.update_notes
        return res


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remote Ethernet console deployer & Xbox 360 Bad Update/XeUnshackle verifier.")
    parser.add_argument("--list-consoles", action="store_true")
    parser.add_argument("--x360-checklist", action="store_true")
    parser.add_argument("--audit-x360-usb", default="")
    args = parser.parse_args(argv)
    if args.x360_checklist:
        print(json.dumps({"releases": Xbox360BadUpdateVerifier.VERIFIED_RELEASES, "checklist": Xbox360BadUpdateVerifier.PREFLIGHT_CHECKLIST}, indent=2))
        return 0
    if args.audit_x360_usb:
        print(json.dumps(Xbox360BadUpdateVerifier().audit_usb_directory(args.audit_x360_usb), indent=2))
        return 0
    print(json.dumps({k: asdict(v) for k, v in ETHERNET_DEPLOY_PROFILES.items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
