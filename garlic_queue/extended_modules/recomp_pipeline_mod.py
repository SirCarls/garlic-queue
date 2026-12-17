#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: Recomp Pipeline & Patch XML Auditor (RECOMPPIPE).

100% pure Python standard library — zero external dependencies.
Drop directly into `garlic_queue/builtin_modules/` or `modules/`, or run standalone:
    python3 -I recomp_pipeline_mod.py --self-test

Integrates verified static-recompilation pipelines & patch safety rules across:
- Original Xbox (`xbox`): `extract-xiso` -> `sp00nznet/xboxrecomp` (7-stage XBE->C) + `nxdk`
- PlayStation 4 (`ps4`): `ShadPs4Plus-PkgExtractor` (v1.1+ required for >2 GB PKGs) ->
  `wie-project/PS4Recomp` (ELF/PRX AOT + shadPS4 XML patch validator) + `shadPS4` HLE ref
- PlayStation 5 (`ps5`): `boykopovar/AnyPS5` ELF relinker + SPIR-V validation
- PlayStation 3 (`ps3`): `RPCS3` reference + `--on ps3` real PPU/SPU oracle
- Xbox 360 (`x360`): `ReXGlue` v0.14+ / `XenonRecomp` + `--on x360` real PPC32/VMX128 oracle
- PlayStation 2 (`ps2`): `PS2Recomp` + FreeMCBoot FAT32 MBR USB (`mass0:/GARLIC_PS2/`)
- Nintendo 64 (`n64`): `N64Recomp` + `sm64` matching decomp reference
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Callable
import xml.etree.ElementTree as ET

NAME = "Recomp Pipeline Auditor"
ABOUT = "Multi-console recomp pipelines (xboxrecomp, PS4Recomp, AnyPS5, ReXGlue) & shadPS4 XML patch auditor."
REQUEST_WORD = "RECOMPPIPE"
_REQUEST_MAX = 400
_HEX_RE = re.compile(r"^(?:0x)?[0-9a-fA-F]+$")
_PS4RECOMP_BLOCKED_PATCH_TYPES = frozenset({"mask", "mask_jump32", "utf16"})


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


@dataclass(frozen=True)
class RecompToolchainSpec:
    """Normalized static-recompilation pipeline specification for one console."""

    target: str
    extractor: str
    recompiler: str
    sdk_or_emu_ref: str
    stages: tuple[str, ...]
    critical_pitfalls: tuple[str, ...]
    hardware_oracle: str


class ShadPs4PatchXmlAuditor:
    """Validates shadPS4 / PS4Recomp patch XML files offline without executing anything."""

    @classmethod
    def audit_xml(cls, xml_text: str) -> dict[str, Any]:
        """Parse patch XML and flag unsupported PS4Recomp types (mask/mask_jump32/utf16) or malformed hex."""
        if not xml_text or not xml_text.strip():
            raise ValueError("xml_text must be non-empty XML.")
        if len(xml_text) > 256_000:
            raise ValueError("xml_text exceeds 256 KB safety cap.")
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise ValueError(f"Malformed XML: {exc}") from None

        entries = 0
        errors: list[str] = []
        warnings: list[str] = []
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag not in ("line", "patchline", "patch_line", "entry"):
                continue
            entries += 1
            ptype = (elem.attrib.get("Type") or elem.attrib.get("type") or "").strip().lower()
            addr = (elem.attrib.get("Address") or elem.attrib.get("address") or "").strip()
            val = (elem.attrib.get("Value") or elem.attrib.get("value") or "").strip()

            if ptype in _PS4RECOMP_BLOCKED_PATCH_TYPES:
                errors.append(
                    f"Entry #{entries}: type {ptype!r} is rejected by PS4Recomp AOT patcher (only static fixed-address writes apply before lifting)."
                )
            if not addr or not _HEX_RE.fullmatch(addr):
                errors.append(f"Entry #{entries}: invalid or non-hex Address {addr!r}.")
            if ptype in ("bytes", "byte", "bytes16", "bytes32", "bytes64"):
                hex_clean = re.sub(r"[\s]+", "", val)
                if not hex_clean or not _HEX_RE.fullmatch(hex_clean) or (len(hex_clean.removeprefix("0x")) % 2 != 0):
                    errors.append(f"Entry #{entries}: byte Value {val!r} must be even-length hex.")
            elif not val:
                warnings.append(f"Entry #{entries}: empty Value attribute.")

        return {
            "ok": len(errors) == 0,
            "root_tag": root.tag.split("}")[-1],
            "entries_checked": entries,
            "errors": errors,
            "warnings": warnings,
            "hardware_status": "Not assessed",
        }


class RecompPipelineAdvisor:
    """OOP catalog & stage planner derived from real open-source recomp/extractor dependencies."""

    PIPELINES: dict[str, RecompToolchainSpec] = {
        "xbox": RecompToolchainSpec(
            target="xbox",
            extractor="extract-xiso (disc image -> default.xbe)",
            recompiler="sp00nznet/xboxrecomp (xbe_parser -> disasm -> func_id -> recomp -> C runtime)",
            sdk_or_emu_ref="nxdk + xemu / Cxbx-Reloaded",
            stages=(
                "1. Extract XBE (extract-xiso)",
                "2. Parse XBE headers & kernel ordinals (tools/xbe_parser)",
                "3. Disassemble & build CFG (tools/disasm)",
                "4. Classify CRT / RenderWare / D3D / game code (tools/func_id)",
                "5. Lift x86 + x87 FPU stack to C (tools/recomp)",
                "6. Link kernel/D3D/NV2A runtime (templates/runtime)",
                "7. Compile native x86-64 / ARM64 binary",
            ),
            critical_pitfalls=(
                "Original Xbox uses 80-bit x87 FPU stack & control words (0x027F/0x007F/0x0E7F) + NV2A combiners.",
                "Do NOT confuse Original Xbox x86 xboxkrnl.exe ordinals with Xbox 360 PPC32 ordinals.",
            ),
            hardware_oracle="x87_eval (host x86; hardware Pentium III oracle planned -> stamp Not assessed)",
        ),
        "ps4": RecompToolchainSpec(
            target="ps4",
            extractor="AzaharPlus/ShadPs4Plus-PkgExtractor v1.1+ (MUST be >=1.1 to avoid >2 GB PKG corruption)",
            recompiler="wie-project/PS4Recomp (AOT x86-64 ELF -> native ARM64, static shadPS4 XML patches)",
            sdk_or_emu_ref="shadPS4 HLE + OpenOrbis + ps4libdoc NIDs",
            stages=(
                "1. Decrypt/extract PKG with ShadPs4Plus-PkgExtractor v1.1+ (never v1.0 on >2 GB PKGs)",
                "2. Analyze eboot.bin CFG & referenced PRX NIDs",
                "3. Validate static shadPS4 XML patches (reject mask / mask_jump32 / utf16)",
                "4. Lift x86-64 ELF ahead-of-time & link HLE PRX shims",
                "5. Audit guest-pointer copy-in validation (libSceNKWebKit / libc / ICU / Font)",
            ),
            critical_pitfalls=(
                "ShadPs4Plus-PkgExtractor v1.0 corrupts extracted files in PKGs >2 GB; always require v1.1+.",
                "PS4Recomp rejects mask, mask_jump32, and utf16 patch XML entries.",
                "PS4 Jaguar x86-64 (SSE4.2/AVX1) never substitutes for x360 PPC32 or ps3 PPU/SPU.",
            ),
            hardware_oracle="PS4 :8082 helper (yields Not assessed while :8080 Garlic-LLM is busy)",
        ),
        "ps5": RecompToolchainSpec(
            target="ps5",
            extractor="Decrypted PS5 ELF/PRX dump (etaHEN FTP :1337)",
            recompiler="boykopovar/AnyPS5 (automatic PS5 ELF relinker/porter + SPIR-V validation)",
            sdk_or_emu_ref="ps5-payload-sdk + etaHEN elfldr :9021",
            stages=(
                "1. Inspect PS5 ELF64 & PRX imports",
                "2. Validate GCN/RDNA SPIR-V shader translation (watch GFX1010/GFX1013 modifiers)",
                "3. Relink & test input mapping (anyps5-input.ini)",
            ),
            critical_pitfalls=(
                "Keep PS5 Zen 2 (AVX2/FMA3) isolated from PS4 Jaguar (AVX1-only) and PPC consoles.",
            ),
            hardware_oracle="PS5 :8084 (Not assessed when offline)",
        ),
        "x360": RecompToolchainSpec(
            target="x360",
            extractor="extract-xiso / GDFX ISO (read-only mount) -> default.xex",
            recompiler="ReXGlue SDK v0.14+ (C++23, Clang 22+ Win / Clang 18+ Linux) / XenonRecomp",
            sdk_or_emu_ref="Xenia Canary + ReXGlue rexmatch",
            stages=(
                "1. Inspect XEX2 headers & xboxkrnl/xam ordinals",
                "2. Run codegen & keep CallFrame initialized + 16B jmp_buf alignment",
                "3. Verify 32-bit CR0/carry (addc/subfc/rlwinm.) & VMX128 on --on x360",
            ),
            critical_pitfalls=(
                "Never substitute PS3 64-bit PPU for Xbox 360 32-bit CR0/XER[CA] carry checks.",
                "ReXGlue v0.13+ retired flat TOML keys: headless, user_language, video_driver.",
            ),
            hardware_oracle="--on x360 (physical Xbox 360 via XeLL / Bad Update)",
        ),
        "ps3": RecompToolchainSpec(
            target="ps3",
            extractor="Decrypted PS3 SELF/ELF/PRX (FAT32 MBR USB or webMAN FTP :21)",
            recompiler="PPU64 + Cell SPU lifting + PRX SHA-1 NID resolution",
            sdk_or_emu_ref="RPCS3 (Linux/Win binaries for SPU XFloat & RSX surface cache ref)",
            stages=(
                "1. Resolve PRX SHA-1 NIDs & LV2 syscalls (PS3NID)",
                "2. Pre-check Cell SPU non-IEEE FTZ / exp 0xFF (±Smax) / RTZ (ps3_spu_oracle)",
                "3. Verify on physical PS3 (--on ps3); RPCS3 is reference only",
            ),
            critical_pitfalls=(
                "Cell SPU has NO NaN/Inf: exponent 0xFF is finite up to ±Smax (0x7FFFFFFF/0xFFFFFFFF).",
            ),
            hardware_oracle="--on ps3 (physical PS3 HEN/CFW; port 80 probe restricted to PS3)",
        ),
        "ps2": RecompToolchainSpec(
            target="ps2",
            extractor="PS2 ISO -> ELF + IOP .IRX",
            recompiler="ran-j/PS2Recomp (ps2xRecomp + ps2xRuntime + ps2xIOP)",
            sdk_or_emu_ref="ps2dev/ps2sdk + PCSX2 reference",
            stages=(
                "1. Inspect MIPS R5900 EE ELF & R3000A IOP .IRX",
                "2. Decode VIF UNPACK & GS GIFtag packets (PS2PKT)",
                "3. Stage offline checks on FAT32 MBR USB (mass0:/GARLIC_PS2/) via FreeMCBoot",
            ),
            critical_pitfalls=(
                "Physical PS2 required for true R5900/VU0-VU1 ±FLT_MAX clamp (PS3 GameOS cannot substitute).",
            ),
            hardware_oracle="ps2 (FreeMCBoot USB mass0:/GARLIC_PS2/ -> Not assessed until run)",
        ),
        "n64": RecompToolchainSpec(
            target="n64",
            extractor="Big-endian .z64 ROM image",
            recompiler="N64Recomp/N64Recomp (MIPS R4300i -> native C) + sm64 matching decomp patterns",
            sdk_or_emu_ref="libdragon + sm64-master reference",
            stages=(
                "1. Verify .z64 big-endian byte order & symbol map",
                "2. Lift MIPS R4300i functions & RSP/RDP microcode",
            ),
            critical_pitfalls=(
                "Watch MIPS delay slots and 32-bit vs. 64-bit sign-extension in lifted C.",
            ),
            hardware_oracle="Offline EverDrive/SummerCart64 SD (Not assessed in software)",
        ),
    }

    ALIASES: dict[str, str] = {
        "og_xbox": "xbox",
        "ogxbox": "xbox",
        "xbox1": "xbox",
        "xbox360": "x360",
        "360": "x360",
        "xenon": "x360",
        "cell": "ps3",
        "ee": "ps2",
        "r5900": "ps2",
        "orbis": "ps4",
        "prospero": "ps5",
    }

    @classmethod
    def get_pipeline(cls, target: str) -> dict[str, Any]:
        raw = str(target or "").strip().lower()
        if raw in ("", "all", "list"):
            return {"targets": sorted(cls.PIPELINES), "count": len(cls.PIPELINES)}
        norm = cls.ALIASES.get(raw, raw)
        if norm not in cls.PIPELINES:
            raise ValueError(f"Unknown target {target!r}; expected one of: {', '.join(sorted(cls.PIPELINES))}")
        return asdict(cls.PIPELINES[norm])


TOOLS = [
    {
        "name": "recomp_pipeline_guide",
        "description": "Return verified static-recompilation pipeline stages & pitfalls for xbox (xboxrecomp/nxdk), ps4 (PS4Recomp/ShadPs4Plus v1.1+), ps5 (AnyPS5), x360 (ReXGlue), ps3 (RPCS3), ps2 (PS2Recomp), or n64.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "description": "Console target or 'all'."}},
            "required": ["target"],
        },
    },
    {
        "name": "audit_shadps4_patch_xml",
        "description": "Audit a shadPS4 / PS4Recomp XML patch offline (rejects mask/mask_jump32/utf16 and validates hex addresses & byte lengths).",
        "inputSchema": {
            "type": "object",
            "properties": {"xml_text": {"type": "string", "description": "Patch XML contents."}},
            "required": ["xml_text"],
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
        text = request.strip()
        if text.startswith("<"):
            rep = ShadPs4PatchXmlAuditor.audit_xml(text)
            return json.dumps(rep, separators=(",", ":"))
        pipe = RecompPipelineAdvisor.get_pipeline(text)
        if "targets" in pipe:
            return "targets=" + ",".join(pipe["targets"])
        return f"{pipe['target']}: {pipe['extractor']} -> {pipe['recompiler']} | oracle={pipe['hardware_oracle']}"

    return PortableHelper(
        REQUEST_WORD,
        _solve,
        "`RECOMPPIPE: <xbox|ps4|ps5|x360|ps3|ps2|n64|all>` gives recomp stages & pitfalls, or pass patch XML.",
        rounds=3,
    )


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    if name == "recomp_pipeline_guide":
        return RecompPipelineAdvisor.get_pipeline(str(args.get("target", "all")))
    if name == "audit_shadps4_patch_xml":
        return ShadPs4PatchXmlAuditor.audit_xml(str(args.get("xml_text", "")))
    raise ValueError(f"Unknown tool {name!r}.")


def _self_test() -> int:
    for tgt in ("xbox", "ps4", "ps5", "x360", "ps3", "ps2", "n64"):
        p = RecompPipelineAdvisor.get_pipeline(tgt)
        assert p["target"] == tgt and len(p["stages"]) >= 2
    good_xml = '<Patch><Line Type="bytes" Address="0x00401000" Value="9090" /></Patch>'
    bad_xml = '<Patch><Line Type="mask_jump32" Address="0x00401000" Value="9090" /></Patch>'
    assert ShadPs4PatchXmlAuditor.audit_xml(good_xml)["ok"] is True
    assert ShadPs4PatchXmlAuditor.audit_xml(bad_xml)["ok"] is False
    print("[PASS] recomp_pipeline_mod.py self-test OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recomp Pipeline & shadPS4 Patch XML Auditor.")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--target", default="ps4")
    args = parser.parse_args(argv)
    if args.self_test:
        return _self_test()
    print(json.dumps(RecompPipelineAdvisor.get_pipeline(args.target), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
