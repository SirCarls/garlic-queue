"""Complete Console Platform Matrix, Decomp Difficulty Ratings, Soft-Mod & Delivery Profiles."""
from __future__ import annotations

import json

CONSOLE_PROFILES = {
    "ps3": {
        "cpu_gpu": "Cell PPU (PPC64 BE) + 6x SPU (256 KB LS, non-IEEE FTZ/RTZ) + RSX (NV40)",
        "decomp_difficulty": "EXTREME (9.5/10) — asymmetric PPU+6xSPU DMA jobs + non-IEEE SPU float math + RSX microcode",
        "softmod": "PS3HEN 3.5.0 (all models Fat/Slim/Super Slim via HFW 4.93.1 FAT32 MBR USB) or Evilnat 4.93 CFW",
        "delivery": "FTP port 21 via webMAN MOD (/dev_hdd0/packages/*.pkg) or FAT32 MBR USB",
        "recomp_emulators": ["https://github.com/rpcs3/rpcs3"],
        "gamepad_keyboard": "DualShock 3/4 + USB HID Keyboard (cellKbInit) + LAN Web UI",
    },
    "xbox360": {
        "cpu_gpu": "IBM Xenon (PPC32 BE, 3 cores) + VMX128 + ATI Xenos (R500 + 10 MB EDRAM)",
        "decomp_difficulty": "HIGH (7.5/10) — 32-bit CR0/XER[CA], VMX128 FTZ vs FPU denormals, Xenos EDRAM/PM4",
        "softmod": "ABadAvatar v1.3-beta + XeUnshackle v1.03 on Dashboard 2.0.17559.0 (non-persistent FAT32 USB)",
        "delivery": "FAT32 USB (xenon.elf / default.xex) or LAN FTP port 21 once XeUnshackle/Aurora is active",
        "recomp_emulators": ["https://github.com/rexglue/rexglue-sdk", "https://github.com/hedge-dev/XenonRecomp", "Xenia / Xenia Canary"],
        "gamepad_keyboard": "Xbox 360/One/Series Controller + USB Keyboard + LAN Web UI",
    },
    "ps2": {
        "cpu_gpu": "MIPS R5900 EE (single-precision only, no NaN/Inf) + VU0/VU1 + GS (4 MB VRAM) + MIPS R3000A IOP (.IRX)",
        "decomp_difficulty": "VERY HIGH (8.5/10) — dual-CPU EE+IOP, VU1 microcode, non-IEEE float clamping, VIF/GIF DMA chains",
        "softmod": "FreeMCBoot (mc0:) + FAT32 (MBR) USB (mass0:/GARLIC_PS2/QUEUE_CHECK.ELF)",
        "delivery": "Offline FAT32 (MBR) USB staging (or FTP via uLaunchELF if Ethernet adapter present)",
        "recomp_emulators": ["https://github.com/ran-j/ps2recomp", "https://github.com/open-goal/jak-project", "PCSX2"],
        "gamepad_keyboard": "DualShock 2 (libpad) + USB Keyboard (usbd + ps2kbd.irx)",
    },
    "ps4": {
        "cpu_gpu": "AMD x86-64 Jaguar (8 cores, AVX1 no FMA3) + GCN 1.1/Polaris (Orbis OS / FreeBSD)",
        "decomp_difficulty": "MEDIUM-HIGH (6.5/10) — standard x86-64 ELF/PRX but proprietary GNM/GNMX GPU & Orbis syscalls",
        "softmod": "Dec 2026 WebKitty (FW 4.50-14.02, Wabcot/Afterglow -> GoldHEN) + nanoDNS (/data/payloads/nanoDNS-PS4.elf, DNS 127.0.0.1) + Disable Updates payload",
        "delivery": "GoldHEN FTP port 2121 (/data/pkg/) or exFAT USB root (.pkg) + Payloader port 9090",
        "recomp_emulators": ["shadPS4", "Garlic-LLM v1.22 (LAN AI worker on :8080)"],
        "gamepad_keyboard": "DualShock 4 (scePad) + USB Keyboard (libSceIme / USB HID) + LAN Web UI",
    },
    "ps5": {
        "cpu_gpu": "AMD x86-64 Zen 2 + RDNA 2 (Prospero / FreeBSD)",
        "decomp_difficulty": "MEDIUM-HIGH (7/10) — native x86-64 relinking via AnyPS5 is huge leap, but hypervisor/DRM & AGC GPU commands are complex",
        "softmod": "etaHEN / WebKit / BD-JB / Lua userland + kernel exploit (keep offline & block Sony updates)",
        "delivery": "etaHEN FTP port 2121 (/data/homebrew/) or Payload ELF loader port 9021",
        "recomp_emulators": ["https://github.com/boykopovar/AnyPS5"],
        "gamepad_keyboard": "DualSense (scePad) + SDL2/Keyboard (`anyps5-input.ini`) + LAN Web UI",
    },
    "switch_switch2": {
        "cpu_gpu": "ARM64 Tegra X1 (Maxwell) / Switch 2 ARM64 (Ampere) + NVN/NVN2",
        "decomp_difficulty": "MEDIUM-HIGH (7/10) — clean ARM64 ISA, but NVN/NVN2 shaders & Horizon IPC services",
        "softmod": "Atmosphere CFW (Switch 1) + legally dumped ExeFS/RomFS",
        "delivery": "FTP (ftpd port 5000) or USB MTP via DBI",
        "recomp_emulators": ["https://github.com/SwitchRECOMP-Dev/Switch2RECOMP", "https://github.com/SwitchRECOMP-Dev/SwitchRECOMP"],
        "gamepad_keyboard": "Joy-Con / Pro Controller / SDL2 + USB Keyboard",
    },
    "wiiu": {
        "cpu_gpu": "IBM Espresso (PPC32 BE, 3 cores) + AMD Latte GX2",
        "decomp_difficulty": "HIGH (7.5/10) — paired-single floats (psq_l/ps_madd) + GX2 shaders",
        "softmod": "Aroma CFW on SD card",
        "delivery": "FTPiiU Everywhere (port 21) or SD card",
        "recomp_emulators": ["https://github.com/BlackLineInteractive/nWiiURecomp", "Cemu"],
        "gamepad_keyboard": "Wii U GamePad / Pro Controller + USB Keyboard",
    },
    "dreamcast": {
        "cpu_gpu": "Hitachi SH-4 (non-fused FMAC, FPSCR PR/SZ banking) + PowerVR2 (tile-based deferred)",
        "decomp_difficulty": "HIGH (8/10) — dynamic FPSCR precision/bank switching & PVR2 TA display lists",
        "softmod": "GDEMU / MODE / Dreamshell SD",
        "delivery": "Serial / Broadband Adapter (dcload-ip) or SD card",
        "recomp_emulators": ["https://github.com/AltoRetrato/Dreamcast-Disassembly-Debugging-and-Decompilation-Diaries", "Flycast"],
        "gamepad_keyboard": "Dreamcast Controller + Dreamcast Keyboard (Maple Bus)",
    },
    "n64": {
        "cpu_gpu": "MIPS R4300i + RSP (SIMD microcode) + RDP",
        "decomp_difficulty": "HIGH (7.5/10) — custom RSP microcode & compiler optimization matching (IDO/GCC)",
        "softmod": "EverDrive-64 / SummerCart64",
        "delivery": "USB (SummerCart64) or SD card",
        "recomp_emulators": ["https://github.com/N64Recomp/N64Recomp"],
        "gamepad_keyboard": "N64 / SDL2 Gamepad + Keyboard",
    },
}

if __name__ == "__main__":
    print(json.dumps(CONSOLE_PROFILES, indent=2))
