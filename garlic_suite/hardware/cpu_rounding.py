"""Cross-CPU rounding, denormal, NaN, FMA, and carry behavior reference & evaluator.

Explicitly models differences across:
- Intel x86/x64 (x87 80-bit trig ULP, SSE/AVX2/FMA3, MXCSR FTZ/DAZ)
- AMD x86/x64 (x87 transcendental 1-2 ULP divergence vs Intel, FMA3/FMA4, rcpps/rsqrtps diffs)
- ARM64 / AArch64 (FPCR FZ/FZ16/DN/AH, NEON, FJCVTZS, Switch / Switch 2 / Apple Silicon)
- Xbox 360 Xenon PPC32 (32-bit CR0/XER[CA], FPU keeps denormals, VMX128 flushes denormals)
- PS3 Cell PPU (64-bit CR0/XER[CA]) & Cell SPU (non-IEEE: FTZ + RTZ + NaN/Inf flush to +/-Smax or 0)
- PS2 MIPS R5900 EE (single-precision FPU only, no NaN/Inf, clamped MADD.S, VU0/1 FTZ)
- Dreamcast SH-4 (FPSCR PR/SZ/DN single/double switch, FSCA/FSRRA approximations)
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import struct
from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class CpuProfile:
    arch_id: str
    vendor_family: str
    endian: str
    pointer_bits: int
    rounding_default: str
    denormals: str
    nan_inf_rules: str
    fma_behavior: str
    known_divergences: tuple[str, ...]


CPU_PROFILES: dict[str, CpuProfile] = {
    "intel_x86_64": CpuProfile(
        arch_id="intel_x86_64",
        vendor_family="GenuineIntel (Haswell/Core/P3)",
        endian="little",
        pointer_bits=64,
        rounding_default="IEEE-754 RN-even (MXCSR 0x1F80, x87 CW 0x027F/0x037F)",
        denormals="Preserved unless MXCSR FTZ (bit 15) / DAZ (bit 6) enabled",
        nan_inf_rules="Quiet NaN canonical 0xFFC00000; MINPS/MAXPS returns second operand on NaN or -0/+0",
        fma_behavior="Single-rounding FMA3 (vfmadd213ss/sd); matches PPC fmadd on normal values",
        known_divergences=(
            "x87 fsin/fcos/fpatan/f2xm1/fyl2x use Intel microcode; can differ 1-2 ULPs from AMD",
            "rcpps/rsqrtps 12-bit approximation LUT differs slightly from AMD Ryzen/Jaguar",
            "cvtss2si saturates overflow/NaN to 0x80000000 (Intel indefinite int) unlike ARM64 fcvtzs",
        ),
    ),
    "amd_x86_64": CpuProfile(
        arch_id="amd_x86_64",
        vendor_family="AuthenticAMD (Jaguar PS4 / Zen 2 PS5 / Ryzen)",
        endian="little",
        pointer_bits=64,
        rounding_default="IEEE-754 RN-even (MXCSR 0x1F80)",
        denormals="Preserved unless MXCSR FTZ/DAZ enabled",
        nan_inf_rules="Same x86 SSE/AVX NaN order as Intel; watch x87 legacy precision on 32-bit OG Xbox ports",
        fma_behavior="FMA3 (Zen/Ryzen); older Bulldozer had FMA4; Jaguar PS4 has AVX1 without FMA3",
        known_divergences=(
            "x87 transcendentals can drift 1-2 ULPs vs Intel Pentium III (OG Xbox) / Haswell",
            "rcpps/rsqrtps polynomial tables can differ by 1 LSB from Intel silicon",
            "PS4 Jaguar lacks AVX2/FMA3 — never assume FMA3 single-rounding on PS4 builds",
        ),
    ),
    "arm64_aarch64": CpuProfile(
        arch_id="arm64_aarch64",
        vendor_family="ARM64 / AArch64 (Switch Tegra X1 / Switch 2 / Apple Silicon / Linux ARM64)",
        endian="little",
        pointer_bits=64,
        rounding_default="IEEE-754 RN-even via FPCR (FZ, FZ16, DN, AHP, AH alternate handling)",
        denormals="Preserved in IEEE mode; flushed to zero when FPCR.FZ=1 (common in Switch games)",
        nan_inf_rules="FMIN/FMAX vs FMINNM/FMAXNM differ sharply from x86 MINPS/MAXPS on NaN/signed zero!",
        fma_behavior="Native single-rounding FMADD/FMSUB; use SIMDe with care when porting Xenon VMX128",
        known_divergences=(
            "FCVTZS saturates to INT_MIN/INT_MAX (and 0 for NaN) instead of x86 0x80000000!",
            "FMIN/FMAX propagates NaN unless FPCR.AH=1 (FEAT_AFP) is enabled on newer ARMv8.7+",
            "FRECPE/FRSQRTE estimates differ from x86 rcpps/rsqrtps and Xenon vrefp/vrsqrtefp",
        ),
    ),
    "x360_xenon_ppc32": CpuProfile(
        arch_id="x360_xenon_ppc32",
        vendor_family="IBM Xenon PowerPC 32-bit + VMX128 (Xbox 360)",
        endian="big",
        pointer_bits=32,
        rounding_default="FPU: IEEE-754 double/single; VMX128: Java/Non-Java FTZ mode (NJ=1 default)",
        denormals="CRITICAL: Scalar FPU keeps denormals; VMX128 flushes denormals to zero!",
        nan_inf_rules="CR0 and XER[CA] operate on 32-bit words (addc/adde/subfc/subfe/rlwinm.)",
        fma_behavior="Scalar fmadd/fmsub & VMX vmaddfp are true single-rounding FMA",
        known_divergences=(
            "NEVER validate 32-bit CR0/XER[CA] carry chains on PS3 (64-bit PPU)!",
            "XenonRecomp/ReXGlue reverse 16-byte VMX vectors on little-endian hosts (WZYX lane mapping)",
            "vpkd3d/vupkd3d packed formats saturate asymmetrically — verify on real --on x360 oracle",
        ),
    ),
    "ps3_cell_ppu_spu": CpuProfile(
        arch_id="ps3_cell_ppu_spu",
        vendor_family="Sony/IBM Cell PPU (64-bit) + 6x SPU (PS3)",
        endian="big",
        pointer_bits=64,
        rounding_default="PPU: IEEE-754; SPU float32: Round-Toward-Zero (RTZ) truncation!",
        denormals="SPU single-precision flushes all denormals to +0.0",
        nan_inf_rules="SPU float32 has NO NaN and NO Inf (exponent 0xFF treated as extended normal / clamps)",
        fma_behavior="SPU fma/fms/fnms truncate toward zero with non-IEEE extended exponent range",
        known_divergences=(
            "PPU runs 64-bit CR0/carry (diverges from Xbox 360 32-bit)",
            "SPU 256 KB Local Store requires 16-byte aligned DMA; SPU float != IEEE-754",
        ),
    ),
    "ps2_r5900_ee": CpuProfile(
        arch_id="ps2_r5900_ee",
        vendor_family="Toshiba/Sony MIPS R5900 Emotion Engine + VU0/VU1 (PS2)",
        endian="little",
        pointer_bits=32,
        rounding_default="Single-precision float32 ONLY (COP1 has no hardware f64!); RTZ truncation",
        denormals="Flushed to zero on COP1 and VU0/VU1",
        nan_inf_rules="No NaN/Inf on COP1/VU — exponent 0xFF treated as max finite (~3.4028235e38)",
        fma_behavior="MADD.S uses accumulator with clamping; distinct from IEEE FMA3",
        known_divergences=(
            "Standard C++ `float` on x86/ARM64 produces NaN/Inf where PS2 hardware clamps to +/-Fmax!",
            "IOP is a separate MIPS R3000A CPU running .IRX modules (e_type 0xFF80/0xFF81)",
        ),
    ),
    "dreamcast_sh4": CpuProfile(
        arch_id="dreamcast_sh4",
        vendor_family="Hitachi SH-4 (Sega Dreamcast)",
        endian="little",
        pointer_bits=32,
        rounding_default="FPSCR toggles PR (32/64-bit precision) and SZ (32/64-bit transfer) dynamically",
        denormals="FPSCR.DN=1 flushes denormals to zero",
        nan_inf_rules="IEEE-754 compliant when DN=0; fast FSCA/FSRRA use hardware lookup tables",
        fma_behavior="FMAC is NOT fused (rounds after multiply before add on SH-4!)",
        known_divergences=(
            "SH-4 FMAC performs intermediate rounding — using host FMA3 breaks bit-exact SH-4 math",
            "Banked FP register pairs (FR0-FR15 / XF0-XF15) switch via FPSCR.FR bit",
        ),
    ),
}


class CpuRoundingEngine:
    """Evaluates cross-architecture float/int corner cases and flags drift hazards."""

    @staticmethod
    def f32_to_u32(val: float) -> int:
        return struct.unpack("<I", struct.pack("<f", val))[0]

    @staticmethod
    def u32_to_f32(bits: int) -> float:
        return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]

    def spu_ftz_rtz_mul_add(self, a: float, b: float, c: float) -> dict[str, Any]:
        """Software reference for PS3 Cell SPU non-IEEE single-precision FMA (FTZ + RTZ, no NaN/Inf)."""
        def _spu_clean(x: float) -> float:
            if math.isnan(x) or math.isinf(x):
                return 0.0
            bits = self.f32_to_u32(x)
            exp = (bits >> 23) & 0xFF
            if exp == 0:
                return 0.0  # Flush subnormals to +0.0
            return self.u32_to_f32(bits)

        ca, cb, cc = _spu_clean(a), _spu_clean(b), _spu_clean(c)
        exact = math.fma(ca, cb, cc) if hasattr(math, "fma") else (ca * cb + cc)
        f32_max = 3.4028234663852886e38
        if math.isnan(exact):
            res = 0.0
            res_bits = 0x00000000
        elif math.isinf(exact) or abs(exact) > f32_max:
            # Cell SPU non-IEEE overflow saturates to +/-Smax (0x7FFFFFFF / 0xFFFFFFFF)
            neg = exact < 0.0
            res_bits = 0xFFFFFFFF if neg else 0x7FFFFFFF
            res = -f32_max if neg else f32_max
        else:
            # Truncate toward zero to float32 ULP
            f_round = self.u32_to_f32(self.f32_to_u32(exact))
            if abs(f_round) > abs(exact):
                bits = self.f32_to_u32(f_round)
                if (bits & 0x7FFFFFFF) > 0:
                    bits -= 1
                f_round = self.u32_to_f32(bits)
            res = _spu_clean(f_round)
            res_bits = self.f32_to_u32(res)
        return {
            "arch": "ps3_cell_spu_sw_ref",
            "result_f32": res,
            "result_hex": f"0x{res_bits:08X}",
            "hardware_status": "Not assessed (software SPU model; verify on --on ps3)",
        }

    def compare_f2i_saturation(self, val: float) -> dict[str, Any]:
        """Shows exact float-to-int32 divergence across x86 (Intel/AMD), ARM64, PPC Xenon, and PS2."""
        if math.isnan(val):
            return {
                "input": "NaN",
                "x86_cvtss2si": "0x80000000 (-2147483648)",
                "arm64_fcvtzs": "0x00000000 (0)",
                "x360_fctiwz": "0x80000000 (-2147483648)",
                "ps2_cvt_w_s": "0x7FFFFFFF (clamped max)",
            }
        if val >= 2147483648.0:
            return {
                "input": val,
                "x86_cvtss2si": "0x80000000 (indefinite overflow!)",
                "arm64_fcvtzs": "0x7FFFFFFF (INT_MAX saturate)",
                "x360_fctiwz": "0x7FFFFFFF (INT_MAX saturate)",
                "ps2_cvt_w_s": "0x7FFFFFFF (INT_MAX saturate)",
            }
        if val <= -2147483648.0:
            return {
                "input": val,
                "x86_cvtss2si": "0x80000000",
                "arm64_fcvtzs": "0x80000000",
                "x360_fctiwz": "0x80000000",
                "ps2_cvt_w_s": "0x80000000",
            }
        iv = int(math.trunc(val))
        h = f"0x{iv & 0xFFFFFFFF:08X} ({iv})"
        return {"input": val, "x86_cvtss2si": h, "arm64_fcvtzs": h, "x360_fctiwz": h, "ps2_cvt_w_s": h}

    def detect_host_cpu(self) -> dict[str, str]:
        mach = platform.machine().lower()
        proc = platform.processor() or ""
        profile = "arm64_aarch64" if ("arm" in mach or "aarch64" in mach) else ("amd_x86_64" if "amd" in proc.lower() else "intel_x86_64")
        return {"machine": mach, "processor": proc, "suggested_profile": profile}

    def get_profile(self, arch_id: str) -> dict[str, Any]:
        if arch_id not in CPU_PROFILES:
            raise ValueError(f"Unknown arch_id {arch_id!r}. Supported: {sorted(CPU_PROFILES)}")
        return asdict(CPU_PROFILES[arch_id])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect cross-CPU rounding/architecture differences.")
    parser.add_argument("--arch", default="", help="Profile ID or empty to list all")
    parser.add_argument("--f2i", type=float, default=None, help="Compare float->int32 saturation across CPUs")
    args = parser.parse_args(argv)
    eng = CpuRoundingEngine()
    if args.f2i is not None:
        print(json.dumps(eng.compare_f2i_saturation(args.f2i), indent=2))
    elif args.arch:
        print(json.dumps(eng.get_profile(args.arch), indent=2))
    else:
        print(json.dumps({"host": eng.detect_host_cpu(), "profiles": sorted(CPU_PROFILES)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
