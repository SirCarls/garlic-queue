"""All-Console Sub-Revision Matrix & Homebrew/GUI Memory Guard for garlic-queue.

Self-contained, pure-stdlib OOP drop-in module for garlic-queue
(garlic_queue/builtin_modules/ or modules/). Provides:
  - Ask-loop helper: REVMEM: <x360 | ps3 | ps4 | ps2 | xbox | ps5 | memory>
  - MCP tools: console_revision_lookup, memory_budget_audit
  - Covers every retail console revision & sub-revision across Xbox 360, PS3,
    PS4, PS2, Original Xbox, and PS5, plus memory-leak/OOM audits for
    garlic-queue GUI/logging and all console homebrew apps.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

try:
    from garlic_queue.modules import Helper  # type: ignore[import-not-found]
except Exception:

    class Helper:  # pragma: no cover - standalone fallback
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


NAME = "Console Revision & Memory Guard"
ABOUT = (
    "Looks up exploit/anti-brick rules across all console sub-revisions and "
    "audits garlic-queue GUI/logging & console homebrew RAM limits."
)

HOW = (
    "`REVMEM: <revision e.g. tonasket, corona_4gb, cech-25xx, scph-9000x, "
    "xbox_1.6b, ps4_pro | memory>` gives exact exploit & RAM guardrails"
)


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        val = os.environ.get(env_name, "").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return f"Master Killswitch active ({env_name}={val})"
    for d in (Path.cwd(),):
        for flag in ("MASTER_OFF", "SUITE_OFF.flag"):
            if (d / flag).exists():
                return f"Master Killswitch file present ({flag})"
    return None


@dataclass(frozen=True)
class ConsoleRevisionRule:
    console: str
    revision: str
    sub_revisions: str
    storage_flash: str
    softmod_exploit: str
    hardmod_or_cfw: str
    brick_or_hardware_hazard: str
    memory_profile: str


REVISION_CATALOG: tuple[ConsoleRevisionRule, ...] = (
    # --- Xbox 360 (Every Retail Board & Sub-Revision) ---
    ConsoleRevisionRule(
        "x360", "xenon", "Xenon / Elpis (service GPU)", "16 MB NAND (no HDMI, 12V 16.5A)",
        "Dash 17559: IPTVHaxx (DaTArrest) -> official XeLL v0.993 (xell-2f.bin) -> /xenon.elf; or ABadAvatar v1.3-beta + XeUnshackle v1.03",
        "JTAG (early dash <=7371) or EXT_CLK / RGH1.2; press Eject for native XeLL (NEVER run IPTVHaxx on RGH/JTAG)",
        "High RROD/leaky CPU cap risk; NEVER leave updflash.bin/updxell.bin/default.xex on USB root",
        "512 MiB unified GDDR3; XeLL xell.bin <=256 KiB; keep /ops-list <= output buffer",
    ),
    ConsoleRevisionRule(
        "x360", "zephyr", "Zephyr_A / Zephyr_B (fixed heatsink)", "16 MB NAND (HDMI + HANA, 12V 16.5A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "JTAG (<=7371) or RGH1.2 / EXT_CLK; press Eject on hardmodded units",
        "Early 90nm GPU RROD risk; block root updflash.bin/updxell.bin/default.xex",
        "512 MiB unified GDDR3; lwIP socket pool must close idle connections cleanly",
    ),
    ConsoleRevisionRule(
        "x360", "opus", "Opus (Falcon service board, no HDMI)", "16 MB NAND (12V 14.2A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "RGH1.2 / RGH3; press Eject on hardmodded units",
        "Custom A/V without HDMI; block root updflash.bin/updxell.bin/default.xex",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "falcon", "Falcon v1 (low-Tg early) / Falcon v2 (fixed Rhea)", "16 MB NAND (HDMI, 12V 14.2A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "JTAG (<=7371) / RGH1.2 / RGH3; press Eject on hardmodded units",
        "Early Falcons have GPU solder risk; NEVER stack IPTVHaxx on RGH/JTAG or leave updflash.bin on USB",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "jasper", "Jasper v1 (16/256/512 MB BB) / Tonasket (Kronos, Jasper v2)", "16 MB or 256/512 MB Big-Block NAND (12V 12.1A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "RGH1.2 / RGH3 (gold-standard reliability); press Eject on hardmodded units",
        "NEVER substitute Winchester XeLL onto Jasper; dump 64 MB minimum for 256/512 MB BB NANDs using RO Flasher v1.5b",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "trinity", "Trinity (360 S, 16 MB NAND + optional removable 4 GB USB MU)", "16 MB NAND (12V 10.83A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "RGH3 / S-RGH; press Eject on hardmodded units",
        "If internal 4 GB daughterboard fails it can be unplugged; keep 1-USB rule active for DaTArrest",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "corona_16mb", "Corona v1 / v3 (Waitsburg) / v5 (Stingray 360 E)", "16 MB NAND (12V 9.6A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin, Corona HDMI)",
        "RGH3 (v3/v5 need Postfix adapter); Peer Pressure NOT supported on Corona",
        "Confirm Corona vs Winchester on 360 E (MFR before ~2014-08-14 is Stingray/Corona)",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "corona_4gb", "Corona v2 / v4 (Waitsburg) / v6 (Stingray 360 E)", "4 GB onboard eMMC NAND (12V 9.6A)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + official XeLL v0.993 (xell-2f.bin)",
        "RGH3 (needs SD-tool + Postfix on v4/v6); Peer Pressure NOT supported",
        "SEVERE WEAR HAZARD: Onboard 4 GB eMMC dies from heavy writes! NEVER write logs/temp/oracle files to Mu0:; use FAT32 USB only",
        "512 MiB unified GDDR3",
    ),
    ConsoleRevisionRule(
        "x360", "winchester", "Winchester (Late 360 E, MFR ~2014-08-14+, 16 MB or 4 GB eMMC)", "16 MB NAND or 4 GB eMMC (bare-die XCGPU)",
        "Dash 17559: IPTVHaxx (DaTArrest) or ABadAvatar v1.3-beta + alex-free Winchester XeLL v0.993-d4f08b4 (REQUIRED)",
        "NO RGH/JTAG/Peer Pressure (RGH patched in silicon); software-only exploits only",
        "Official 2021 XeLL black-screens on Winchester; on 4 GB eMMC Winchester NEVER write logs/saves to onboard MU (irreplaceable)",
        "512 MiB unified GDDR3; DaTArrest xell.bin <=256 KiB cap",
    ),
    # --- PlayStation 3 (Every Phat, Slim, Super Slim Board & Sub-Revision) ---
    ConsoleRevisionRule(
        "ps3", "phat_bc_nand", "CECHA (COK-001 full EE+GS), CECHB (COK-001 no Wi-Fi), CECHC/CECHE (COK-002 partial GS)", "256 MB NAND (metldr)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h (safe fallback); NEVER enable FSM on HEN",
        "Full CFW (Evilnat 4.93 [PEX]): select NAND in 4.93 Flash Writer; double-dump + PyPS3tools verify BEFORE & AFTER writing",
        "90nm RSX YLOD thermal risk (avoid 21-30% static fan); NEVER run Frameshift on CFW",
        "256 MiB XDR (~200 MiB GameOS) + 256 MiB RSX VRAM; PS3 oracle uses ~25 MiB shadow+shown FBs at 1080p",
    ),
    ConsoleRevisionRule(
        "ps3", "phat_nonbc_nand", "CECHG (SEM-001, 90nm RSX)", "256 MB NAND (metldr)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h",
        "Full CFW (Evilnat 4.93 [PEX]): MUST select NAND (NOT NOR!) in Flash Writer",
        "Selecting NOR instead of NAND or flashing unverified dump bricks console; 90nm RSX heat",
        "256 MiB XDR + 256 MiB RSX VRAM; PS2 via software ps2_netemu (MIPS exec = Not assessed)",
    ),
    ConsoleRevisionRule(
        "ps3", "phat_nor", "CECHH (DIA-001 90nm), CECHJ/K (DIA-002 65nm), CECHL/M/P/Q (VER-001 65nm)", "16 MB NOR (metldr)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h",
        "Full CFW (Evilnat 4.93 [PEX]): select NOR in 4.93 Flash Writer; verify dumps in PyPS3tools",
        "Do NOT run Frameshift on CFW; keep PS3 oracle under normal GameOS",
        "256 MiB XDR + 256 MiB RSX VRAM",
    ),
    ConsoleRevisionRule(
        "ps3", "slim_cfw", "CECH-20xx (DYN-001 65nm), CECH-21xx (SUR-001 40nm), early CECH-25xx (JTP-001/JSD-001 MinVer <=3.56, metldr)", "16 MB NOR (metldr)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h",
        "Full CFW (Evilnat 4.93 [PEX]): MUST run MinVerChk on CECH-25xx (<=3.56 required; NEVER use 9.99 downgrader on 3.56)",
        "Flashing CFW on a late CECH-25xx with MinVer >=3.60 (metldr2) causes PERMANENT BRICK",
        "256 MiB XDR + 256 MiB RSX VRAM",
    ),
    ConsoleRevisionRule(
        "ps3", "slim_hen_only", "Late CECH-25xx (MinVer >=3.60, metldr2), CECH-30xx (KTE-001, 40nm, metldr2)", "16 MB NOR (metldr2)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h (standard); opt-in manual-only Frameshift v1.1.0 (4.55-4.93 CEX)",
        "NO standard CFW (optional hardware BadWDSD RP2040 qCFW only)",
        "PERMANENT BRICK TRAP: NEVER install CFW/qCFW/FSM or write /dev_blind/NOR under Frameshift (especially after soft-reboot BadWDSD illusion)",
        "256 MiB XDR + 256 MiB RSX VRAM; do NOT run Frameshift for garlic-queue oracle loops",
    ),
    ConsoleRevisionRule(
        "ps3", "superslim_nor", "CECH-40xxB/C (MSX/MPX 40nm), CECH-42xxB/C (NPX/PPX 28nm), CECH-43xxB/C (PQX/RTX/REX 28nm)", "16 MB NOR + internal 2.5\" HDD (metldr2)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h; opt-in manual-only Frameshift v1.1.0",
        "NO standard CFW (optional BadWDSD RP2040 qCFW on NOR models)",
        "PERMANENT BRICK TRAP: NEVER flash CFW/FSM or write NOR under Frameshift; cold power-off clears soft-reboot BadWDSD illusion",
        "256 MiB XDR + 256 MiB RSX VRAM (28nm models coolest for 24/7 oracle runs)",
    ),
    ConsoleRevisionRule(
        "ps3", "superslim_12gb_emmc", "CECH-40xxA / 42xxA / 43xxA (12 GB flash models without internal HDD)", "12 GB onboard eMMC (metldr2)",
        "HFW 4.93.1 + PS3HEN 3.6.0 + webMAN MOD 1.47.50h; opt-in manual-only Frameshift v1.1.0 RO dump",
        "NO standard CFW",
        "EXTREME SPACE & WEAR HAZARD: 12 GB eMMC holds OS + games; NEVER dump eMMC or stage large PKGs to internal flash — use FAT32 MBR usb000 only",
        "256 MiB XDR + 256 MiB RSX VRAM; minimal internal disk free space",
    ),
    # --- PlayStation 4 (Every Fat, Slim, Pro Revision) ---
    ConsoleRevisionRule(
        "ps4", "ps4_fat", "CUH-10xx (SAA-001 16x512MB), CUH-11xx (SAB-001), CUH-12xx (SAC-001 8x1GB)", "SATA II + 2.4 GHz Wi-Fi only + Gigabit Ethernet",
        "FW 4.50-14.02: ArabPixel/WebKitty (wobkot + Lapse/Afterglow) + GoldHEN 2.4b18.14 (14.02) + nanoDNS v0.4 (DNS 127.0.0.1); VUE/BD-JB <=13.00",
        "Tethered RAM jailbreak only (survives Rest Mode; never update >14.02)",
        "2.4 GHz Wi-Fi chokes multi-GB FTP (use wired Gigabit); CUH-10xx/11xx run hot (~145 W) — cap soft_prompt_budget=4096-6144",
        "8 GB GDDR5: ~4,990-5,022 MiB GPU + 512 MiB /dev/dmem0; if ext_mem_mib==0 cap 9B->32K / 27B->8K; 1 foreground app only",
    ),
    ConsoleRevisionRule(
        "ps4", "ps4_slim", "CUH-20xx (SAD), CUH-21xx (SAE), CUH-22xx (SAF) — 16nm FinFET", "SATA II + 5 GHz Wi-Fi + Gigabit Ethernet",
        "FW 4.50-14.02: ArabPixel/WebKitty + GoldHEN 2.4b18.14 + nanoDNS v0.4 (DNS 127.0.0.1)",
        "Tethered RAM jailbreak only",
        "Best 24/7 base-tier node (~75-85 W); keep 2x PKG free HDD peak during installs",
        "Same ~5.0 GiB + 512 MiB /dev/dmem0 map as Fat; 112 MiB Flex RAM cap; Voice Killswitch keeps rec_buf=0 B",
    ),
    ConsoleRevisionRule(
        "ps4", "ps4_pro", "CUH-70xx (NVA loud blower), CUH-71xx (NVB), CUH-72xx (NVG quietest)", "SATA III (2x SSD speed) + 5 GHz Wi-Fi + Gigabit Ethernet",
        "FW 4.50-14.02: ArabPixel/WebKitty + GoldHEN 2.4b18.14 + nanoDNS v0.4 (DNS 127.0.0.1)",
        "Tethered RAM jailbreak only",
        "Use 36/25/20/18 CU thermal profiles on loud CUH-70xx while keeping +640 MiB Neo RAM; FW 9.00 Pro shows harmless CE-34878-0 on 27B exit",
        "8 GB GDDR5 + 1 GB DDR3 OS offload: ~5,760 MiB direct GPU (+640 MiB over Base/Slim, native ext_own_open, zero dmem0 fragility)",
    ),
    # --- PlayStation 2 (All Fat & Slim BootROM Sub-Revisions) ---
    ConsoleRevisionRule(
        "ps2", "ps2_early_jp_fat", "SCPH-10000 / 15000 / 18000 (Protocernel ROM 1.00-1.01)", "External PCMCIA + MC0 (FAT32 MBR USB mass0:)",
        "FMCB 1.966 (requires special Protokernel install; SCPH-18000 supports OpenTuna)",
        "Persistent on Memory Card (mc0:)",
        "Do NOT install standard multi-region FMCB onto SCPH-10000/15000 without Protokernel support",
        "32 MiB EE RDRAM + 2 MiB IOP RAM + 4 MiB GS VRAM (stream queue_batch.tsv line-by-line!)",
    ),
    ConsoleRevisionRule(
        "ps2", "ps2_fat_standard", "SCPH-3000x / 3500x / 3900x / 5000x (BIOS 1.10-1.90)", "Internal IDE/SATA Bay + MC0 (FAT32 MBR USB mass0:)",
        "Standard FreeMCBoot (mc0:) or FHDB -> Configure OSDSYS -> mass0:/GARLIC_PS2/QUEUE_CHECK.ELF",
        "Persistent on MC0 or HDD",
        "Never use GPT/exFAT/NTFS for standard PS2 USB loaders or USB A-to-A cables",
        "32 MiB EE RDRAM + 2 MiB IOP RAM (return MODULE_NO_RESIDENT_END for one-shot .IRX!)",
    ),
    ConsoleRevisionRule(
        "ps2", "ps2_slim_fmcb", "SCPH-7000x / 7500x / 7700x / 7900x & early SCPH-9000x (Date Code 8A/8B/some 8C, BIOS <=2.20)", "MC0 + FAT32 MBR USB (mass0:)",
        "Standard FreeMCBoot (mc0:) -> Configure OSDSYS -> Save CNF to MC0",
        "Persistent on MC0",
        "SCPH-7000x lacks internal HDD bay (IDE pads only); SCPH-7500x+ moved IOP to Deckard PPC emulation",
        "32 MiB EE RDRAM + 2 MiB IOP RAM + 4 MiB GS VRAM",
    ),
    ConsoleRevisionRule(
        "ps2", "ps2_slim_9000x_late", "Late SCPH-9000x (Date Code 8C/8D/9x/0x/1x, BIOS 2.30+)", "MC0 + FAT32 MBR USB (mass0:)",
        "FunTuna-Fork / OpenTuna / OpenGate (Dec 2026 standard MC installer) — standard FMCB autoboot is patched in BIOS 2.30+",
        "Memory Card browser trigger (or modchip)",
        "Never delete the invisible FORTUNA/OPENTUNA 'Corrupted Data' icon on MC0 (it IS the exploit trigger)",
        "32 MiB EE RDRAM + 2 MiB IOP RAM + 4 MiB GS VRAM",
    ),
    # --- Original Xbox (All Retail Revisions 1.0 - 1.6b) ---
    ConsoleRevisionRule(
        "xbox", "xbox_1.0_1.1", "v1.0 (GPU fan + USB daughterboard) / v1.1 (passive GPU sink); Conexant encoder, 12-pin AT PSU", "1024 KB TSOP + FATX HDD + RJ-45 Ethernet",
        "ENDGAME (dashboard Memory exploit) + Rocky5 Softmodding Tool v1.3.0 via <=4 GB USB 2.0/1.1 (FATXplorer)",
        "Persistent softmod OR 1024 KB TSOP flash / modchip",
        "CRITICAL: Remove leaking clock capacitor immediately; v1.0 AC solder joints crack; PSU is 1.0/1.1-only; backup E:\\Backups\\EEPROM",
        "64 MiB DDR RAM (unpopulated pads allow 128 MiB upgrade); x87/NV2A static helper only in garlic-queue",
    ),
    ConsoleRevisionRule(
        "xbox", "xbox_1.2_1.3_1.4", "v1.2-1.3 (Conexant, 1.3 cut LPC LFRAME) / v1.4 (Focus encoder); 20-pin ATX PSU (v1.5 does not exist)", "256 KB TSOP + FATX HDD + RJ-45 Ethernet",
        "ENDGAME + Rocky5 Softmodding Tool v1.3.0 via <=4 GB USB 2.0/1.1",
        "Persistent softmod OR 256 KB TSOP flash / modchip",
        "CRITICAL: Remove leaking clock capacitor (even gold caps on late 1.4 can leak) & check bulging 3300uF 6.3V CPU VRM caps; backup EEPROM",
        "64 MiB DDR RAM (128 MiB pad-upgradeable)",
    ),
    ConsoleRevisionRule(
        "xbox", "xbox_1.6_1.6b", "v1.6 (Samsung RAM) / v1.6b (Hynix RAM); Xcalibur encoder, white 20-pin PSU", "Xyclops read-only ROM (NO TSOP!) + FATX HDD",
        "ENDGAME + Rocky5 Softmodding Tool v1.3.0 via <=4 GB USB 2.0/1.1 (best zero-solder path)",
        "TSOP IMPOSSIBLE; modchip requires LPC rebuild board",
        "CRITICAL: Do NOT remove v1.6/1.6b clock cap without replacing it (console will NOT boot without it!); PSU is 1.6-only; never touch real C:",
        "64 MiB DDR RAM (fixed, no extra RAM pads)",
    ),
    # --- PlayStation 5 (Optional Fleet Node Revisions) ---
    ConsoleRevisionRule(
        "ps5", "ps5_fat_slim_pro", "CFI-10xx/11xx/12xx Fat, CFI-20xx/21xx Slim, CFI-70xx/71xx Pro", "Internal NVMe SSD + exFAT USB",
        "FW 3.00-12.70: WebKit/BD-J/LUA + current non-expired etaHEN + drakmor/nanoDNS v0.4 (nanodns.elf, <=13.60)",
        "Tethered RAM jailbreak only; FW 14.00+ has NO public exploit (never update)",
        "Do NOT cross-stage PS4 nanodns-ps4.elf onto PS5; always check etaHEN build expiration date; Slim/Pro disc drives require prior pairing",
        "16 GB GDDR6 (Zen 2 AVX2/FMA3 — strictly isolated from PS4 Jaguar :8082)",
    ),
)


class MemoryAuditEngine:
    """Evaluates GUI, logging, and console homebrew RAM budgets for OOM/leak risks."""

    def audit_garlic_queue_gui(
        self,
        *,
        server_count: int = 4,
        console_count: int = 4,
        watched_schedules: int = 2,
        queued_jobs_on_disk: int = 200,
        hours_running: float = 24.0,
        max_visible_model_cards: int = 0,
        dashboard_rebuilds_full_cards: bool = True,
        unbounded_connect_status_log: bool = True,
        hidden_tabs_still_poll: bool = True,
        nested_subtabs_enabled: bool = False,
    ) -> dict[str, Any]:
        findings: list[dict[str, str]] = []
        est_tk_widgets = 80  # base shell
        est_tk_widgets += max(0, server_count) * 14  # Models tab card + tk.Text + Dashboard card + top bar
        est_tk_widgets += max(0, console_count) * 8  # Dashboard oracle card + top bar
        est_tk_widgets += max(0, watched_schedules) * 28  # 2 Treeviews + 1 tk.Text + labels per schedule
        if nested_subtabs_enabled:
            est_tk_widgets += 120

        if max_visible_model_cards == 0 and server_count > 6:
            findings.append(
                {
                    "severity": "HIGH",
                    "area": "models_tab.py + gui.py top bar",
                    "issue": (
                        f"All {server_count} model servers render simultaneously with individual tk.Text "
                        "widgets and pinned top-bar rows (no pagination or collapse)."
                    ),
                    "fix": "Cap visible model cards (e.g., 4-6 per page or collapsible accordion) and collapse top status bar to 1 summary line.",
                }
            )
        if dashboard_rebuilds_full_cards and hours_running >= 4:
            rebuilds = int((hours_running * 3600) / 8)
            findings.append(
                {
                    "severity": "HIGH",
                    "area": "dashboard_tab.py (_render_snapshot)",
                    "issue": (
                        f"Live metric/temp changes alter llm_sig every ~8 s, destroying & rebuilding ALL "
                        f"LLM cards + recursive wrap_labels() (~{rebuilds:,} full rebuilds over {hours_running:g} h), "
                        "fragmenting Tcl/Tk heap."
                    ),
                    "fix": "Key card lifecycle ONLY on server IDs/order; update existing StringVar/Label text in place.",
                }
            )
        if unbounded_connect_status_log:
            findings.append(
                {
                    "severity": "MEDIUM",
                    "area": "gui.py (say() + text_box undo=True)",
                    "issue": (
                        "Connect tab status tk.Text grows unboundedly (no line cap), and editable "
                        "tk.Text boxes (Ask question, Dashboard inbox) set undo=True with unlimited maxundo."
                    ),
                    "fix": "Cap say() at 500 lines (trim oldest 100) and pass maxundo=128 on editable tk.Text widgets.",
                }
            )
        if hidden_tabs_still_poll:
            findings.append(
                {
                    "severity": "MEDIUM",
                    "area": "models_tab.py + schedules_tab.py + dashboard_tab.py",
                    "issue": (
                        "Background/timer loops poll disk & network every 3-8 s even when tabs are hidden, "
                        "and models_tab/schedules_tab perform disk reads synchronously on the Tk main thread."
                    ),
                    "fix": "Gate refreshes on winfo_ismapped() and move server_activity/read_status reads off the Tk main thread.",
                }
            )
        if queued_jobs_on_disk > 500:
            findings.append(
                {
                    "severity": "MEDIUM",
                    "area": "gui.py (jobs_snapshot -> store.all())",
                    "issue": (
                        f"jobs_snapshot() reloads all {queued_jobs_on_disk:,} job JSON files from disk "
                        "every 10 s (and per log line) even though only active + last 20 finished jobs render."
                    ),
                    "fix": "Cache parsed finished-job summaries by mtime and read only active/recent job files.",
                }
            )
        if nested_subtabs_enabled:
            findings.append(
                {
                    "severity": "MEDIUM",
                    "area": "legacy consoles_tab.py (4 nested subtabs)",
                    "issue": (
                        "Legacy 4-subtab Notebook inside a scroll_area keeps 4 extra scroll canvases + "
                        "unbounded lines/statuses queues alive simultaneously."
                    ),
                    "fix": "Use the unified 2-pane consoles_tab.py (bounded queues, 1,500-line terminal, reset log_lines=0 on Clear).",
                }
            )

        return {
            "ok": not any(f["severity"] == "HIGH" for f in findings),
            "estimated_live_tk_widgets": est_tk_widgets,
            "recommended_limits": {
                "max_visible_model_cards_per_page": 6,
                "max_top_bar_rows_expanded": 6,
                "max_terminal_or_status_lines": 1500,
                "editable_text_maxundo": 128,
                "log_file_rotation": "2 MB x 5 backups (24 MB total max; auto-prune debug-report-*.txt > 10)",
            },
            "findings": findings,
        }


_MEM_ENGINE = MemoryAuditEngine()


def lookup_revisions(query: str) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q or q == "all":
        return [asdict(r) for r in REVISION_CATALOG]
    matches = [
        asdict(r)
        for r in REVISION_CATALOG
        if q in r.console.lower()
        or q in r.revision.lower()
        or q in r.sub_revisions.lower()
        or q in r.softmod_exploit.lower()
    ]
    if not matches:
        raise ValueError(
            f"no console revision matched '{query}'; try x360, ps3, ps4, ps2, xbox, ps5, "
            "jasper, tonasket, corona_4gb, winchester, cech-25xx, scph-9000x, xbox_1.6b"
        )
    return matches


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def _solve_helper(request: str) -> str:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    raw = (request or "").strip().lower()
    if not raw:
        raise ValueError("pass a console/revision (e.g. jasper, corona_4gb, cech-25xx, scph-9000x, ps4_pro) or 'memory'")
    if raw == "memory":
        return (
            "Memory hot-spots: (1) dashboard_tab rebuilds all LLM cards every 8s on temp changes; "
            "(2) models_tab renders unlimited tk.Text cards & polls hidden tabs every 3s; "
            "(3) gui.py say() & undo=True lack caps; (4) PS3 uses ~25MiB FBs; PS4 Fat needs dmem0 guard; "
            "PS2 has 32MiB EE/2MiB IOP (stream TSV line-by-line)."
        )
    rows = lookup_revisions(raw)
    top = rows[0]
    more = f" (+{len(rows)-1} more)" if len(rows) > 1 else ""
    return (
        f"{top['console'].upper()} {top['revision']} ({top['sub_revisions']}){more}: "
        f"softmod={top['softmod_exploit']}; hazard={top['brick_or_hardware_hazard']}; "
        f"mem={top['memory_profile']}"
    )


def helper(settings: Any = None) -> Helper | None:
    if check(settings) is not None:
        return None
    return Helper("REVMEM", _solve_helper, HOW, rounds=3)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "console_revision_lookup",
        "description": (
            "Look up exploit compatibility, anti-brick rules, and RAM limits across "
            "all Xbox 360, PS3, PS4, PS2, Original Xbox, and PS5 sub-revisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Console or sub-revision e.g. tonasket, corona_4gb, winchester, cech-25xx, scph-9000x, xbox_1.6b, ps4_pro",
                }
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_budget_audit",
        "description": (
            "Audit garlic-queue GUI/logging memory growth (model cards, sub-tabs, "
            "widget rebuild churn, unbounded logs) and return concrete fixes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "server_count": {"type": "integer"},
                "console_count": {"type": "integer"},
                "watched_schedules": {"type": "integer"},
                "queued_jobs_on_disk": {"type": "integer"},
                "hours_running": {"type": "number"},
                "max_visible_model_cards": {"type": "integer"},
                "nested_subtabs_enabled": {"type": "boolean"},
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
    if name == "console_revision_lookup":
        rows = lookup_revisions(str(args.get("query", "")))
        return {"count": len(rows), "revisions": rows}
    if name == "memory_budget_audit":
        return _MEM_ENGINE.audit_garlic_queue_gui(
            server_count=int(args.get("server_count", 4)),
            console_count=int(args.get("console_count", 4)),
            watched_schedules=int(args.get("watched_schedules", 2)),
            queued_jobs_on_disk=int(args.get("queued_jobs_on_disk", 200)),
            hours_running=float(args.get("hours_running", 24.0)),
            max_visible_model_cards=int(args.get("max_visible_model_cards", 0)),
            nested_subtabs_enabled=bool(args.get("nested_subtabs_enabled", False)),
        )
    raise ValueError(f"unknown tool: {name}")


def _self_test() -> int:
    assert len(NAME) <= 40
    assert len(ABOUT) <= 200 and "\n" not in ABOUT
    for tool in TOOLS:
        assert len(json.dumps(tool)) <= 1500
    h = helper(None)
    assert h is not None and len(h.describe()) <= 400
    assert len(call("console_revision_lookup", {"query": "x360"})["revisions"]) == 9
    assert len(call("console_revision_lookup", {"query": "ps3"})["revisions"]) == 7
    assert len(call("console_revision_lookup", {"query": "ps2"})["revisions"]) == 4
    assert len(call("console_revision_lookup", {"query": "xbox"})["revisions"]) == 3
    audit = call("memory_budget_audit", {"server_count": 10, "queued_jobs_on_disk": 1000, "hours_running": 24})
    assert audit["ok"] is False and len(audit["findings"]) >= 4
    print("console_revision_and_memory_guard_mod.py self-test OK")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    print(json.dumps(call("memory_budget_audit", {"server_count": 8, "hours_running": 24}), indent=2))
