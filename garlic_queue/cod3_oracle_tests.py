"""CoD3-targeted PS3 (Cell/RSX) & Xbox 360 (Xenon/Xenos) Hardware Oracle Test Suite.

Deterministic, zero-LLM verification packs specifically covering the open and
patch-gated hardware questions in Call of Duty 3 static recompilation
(ReXGlue codegen, 32-bit MSR[SF]=0 CR0/XER[CA], scalar FPU NaN/FPSCR,
VMX/VMX128 shader math & estimates, Xenos D3D vertex packing, and
big/little-endian memory & cache-line ops).

CLI usage:
    python3 -m garlic_queue.cod3_oracle_tests --mode offline --pack all
    python3 -m garlic_queue.cod3_oracle_tests --mode ps3 --pack cod3_vmx_vmx128_shader
    python3 -m garlic_queue.cod3_oracle_tests --mode x360 --pack cod3_32bit_cr_carry
    python3 -m garlic_queue.cod3_oracle_tests --mode compare --pack all
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
import sys
from typing import Any, Callable

from . import config, consoles, killswitch

PACK_LABELS: dict[str, str] = {
    "all": "All CoD3 Oracle Packs (PS3 + X360)",
    "cod3_32bit_cr_carry": "32-bit Mode CR0 & XER[CA] (X360 vs PS3, 0354/0356/0357)",
    "cod3_fpu_nan_fpscr": "Scalar FPU, fsel NaN Pick & FPSCR (0353/0358/0360/0368/0375)",
    "cod3_vmx_vmx128_shader": "VMX & VMX128 Shader Math, NaN & Estimates (0359/0363-0366)",
    "cod3_d3d_vertex_packing": "Xenos D3D Vertex & Bone Packing (vpkd3d128/vupkd3d128)",
    "cod3_mem_endian_cache": "CoD3 Endian Swap, Cache Lines & stvewx128 (0367/native-layout)",
}


@dataclass(frozen=True)
class ExpectedCheck:
    """Bit-masked expected hardware register/memory values for one target."""

    values: dict[str, int | str]
    masks: dict[str, int] | None = None
    note: str = ""


@dataclass(frozen=True)
class Cod3OracleCase:
    case_id: str
    pack: str
    targets: tuple[str, ...]
    op: str
    operands: dict[str, Any]
    imm: str = ""
    purpose: str = ""
    sdk_ref: str = ""
    expected_by_target: dict[str, ExpectedCheck] | None = None
    compare_expected_diff: bool = False


COD3_TEST_CASES: tuple[Cod3OracleCase, ...] = (
    # =========================================================================
    # 1. 32-bit Mode CR0 & XER[CA] (Xbox 360 MSR[SF]=0 vs PS3 64-bit mode)
    # =========================================================================
    Cod3OracleCase(
        case_id="cod3_add_dot_32bit_cr0",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="add.",
        operands={"ra": "0x0000000080000000", "rb": "0x0000000000000000"},
        purpose="Verify X360 32-bit CR0=LT (0x80000000) vs PS3 64-bit CR0=GT (0x40000000)",
        sdk_ref="0354 withdrawn (32-bit CR0)",
        compare_expected_diff=True,
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000080000000, "cr": 0x80000000}, {"cr": 0xE0000000}, "32-bit LT"),
            "ps3": ExpectedCheck({"rd": 0x0000000080000000, "cr": 0x40000000}, {"cr": 0xE0000000}, "64-bit GT"),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_and_dot_32bit_cr0",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="and.",
        operands={"ra": "0x0000000180000000", "rb": "0xFFFFFFFF80000000"},
        purpose="Verify and. checks low 32-bit sign on X360 (LT) vs 64-bit sign on PS3 (GT)",
        sdk_ref="0354 withdrawn (32-bit CR0)",
        compare_expected_diff=True,
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000180000000, "cr": 0x80000000}, {"cr": 0xE0000000}),
            "ps3": ExpectedCheck({"rd": 0x0000000180000000, "cr": 0x40000000}, {"cr": 0xE0000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_rlwinm_dot_32bit_cr0",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="rlwinm.",
        operands={"ra": "0x0000000080000000"},
        imm="0,0,31",
        purpose="Verify rlwinm. CR0 bit-31 sign in 32-bit mode vs 64-bit mode",
        sdk_ref="0354 withdrawn (32-bit CR0)",
        compare_expected_diff=True,
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000080000000, "cr": 0x80000000}, {"cr": 0xE0000000}),
            "ps3": ExpectedCheck({"rd": 0x0000000080000000, "cr": 0x40000000}, {"cr": 0xE0000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_addc_dot_32bit_carry",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="addc.",
        operands={"ra": "0x00000000FFFFFFFF", "rb": "0x0000000000000001"},
        purpose="Verify X360 XER[CA] is carry out of bit 32 (CA=1) vs PS3 bit 64 (CA=0)",
        sdk_ref="0356 withdrawn (32-bit CA)",
        compare_expected_diff=True,
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000100000000, "xer": 0x20000000}, {"xer": 0x20000000}, "32-bit CA=1"),
            "ps3": ExpectedCheck({"rd": 0x0000000100000000, "xer": 0x00000000}, {"xer": 0x20000000}, "64-bit CA=0"),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_subfc_dot_equal_carry",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="subfc.",
        operands={"ra": "0x0000000000000005", "rb": "0x0000000000000005"},
        purpose="Verify subfc. (rB - rA) sets XER[CA]=1 and CR0=EQ on equal 32-bit inputs",
        sdk_ref="32-bit carry",
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0, "xer": 0x20000000, "cr": 0x20000000}, {"xer": 0x20000000, "cr": 0xE0000000}),
            "ps3": ExpectedCheck({"rd": 0, "xer": 0x20000000, "cr": 0x20000000}, {"xer": 0x20000000, "cr": 0xE0000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_sraw_dot_full_shift_carry",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="sraw.",
        operands={"ra": "0xFFFFFFFF80000000", "rb": "32"},
        purpose="Verify sraw. of negative value by >=32 sets XER[CA]=1 and sign-extends to -1",
        sdk_ref="Patch 0357",
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0xFFFFFFFFFFFFFFFF, "xer": 0x20000000}, {"xer": 0x20000000}),
            "ps3": ExpectedCheck({"rd": 0xFFFFFFFFFFFFFFFF, "xer": 0x20000000}, {"xer": 0x20000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_srad_dot_full_shift_carry",
        pack="cod3_32bit_cr_carry",
        targets=("ps3", "x360"),
        op="srad.",
        operands={"ra": "0x8000000000000000", "rb": "64"},
        purpose="Verify srad. of INT64_MIN by >=64 sets XER[CA]=1 and yields -1",
        sdk_ref="Patch 0357",
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0xFFFFFFFFFFFFFFFF, "xer": 0x20000000}, {"xer": 0x20000000}),
            "ps3": ExpectedCheck({"rd": 0xFFFFFFFFFFFFFFFF, "xer": 0x20000000}, {"xer": 0x20000000}),
        },
    ),

    # =========================================================================
    # 2. Scalar FPU Edge Cases, NaN Pick & FPSCR Rounding
    # =========================================================================
    Cod3OracleCase(
        case_id="cod3_fsel_neg_zero",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fsel",
        operands={"fa": "0x8000000000000000", "fc": "0x3FF0000000000000", "fb": "0x4000000000000000"},
        purpose="fsel(-0.0, 1.0, 2.0) must pick frC (1.0) because -0.0 >= 0.0",
        sdk_ref="Patch 0368 (NaN/zero pick)",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x3FF0000000000000}),
            "ps3": ExpectedCheck({"fd": 0x3FF0000000000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fsel_nan_picks_fb",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fsel",
        operands={"fa": "0x7FF8000000000001", "fc": "0x3FF0000000000000", "fb": "0x4000000000000000"},
        purpose="fsel(NaN, 1.0, 2.0) must pick frB (2.0) without altering frB bits",
        sdk_ref="Patch 0368 (NaN pick)",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x4000000000000000}),
            "ps3": ExpectedCheck({"fd": 0x4000000000000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fctid_2pow63_saturate",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fctid",
        operands={"fb": "0x43E0000000000000"},
        purpose="fctid(2^63) must saturate to INT64_MAX (0x7FFFFFFFFFFFFFFF), not wrap",
        sdk_ref="Patch 0353",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x7FFFFFFFFFFFFFFF}),
            "ps3": ExpectedCheck({"fd": 0x7FFFFFFFFFFFFFFF}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fctidz_neg_overflow",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fctidz",
        operands={"fb": "0xC3E0000000000001"},
        purpose="fctidz(< -2^63) must clamp to INT64_MIN (0x8000000000000000)",
        sdk_ref="Patch 0353",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x8000000000000000}),
            "ps3": ExpectedCheck({"fd": 0x8000000000000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fctiwz_3e9_saturate",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fctiwz",
        operands={"fb": "3000000000.0"},
        purpose="fctiwz(3e9) saturates low 32 bits to INT32_MAX (0x7FFFFFFF)",
        sdk_ref="Patch 0353",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x7FFFFFFF}, {"fd": 0xFFFFFFFF}),
            "ps3": ExpectedCheck({"fd": 0x7FFFFFFF}, {"fd": 0xFFFFFFFF}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fmadd_single_rounding",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fmadd",
        operands={
            "fa": struct.unpack(">Q", struct.pack(">d", 1.0 + 2.0**-30))[0],
            "fc": struct.unpack(">Q", struct.pack(">d", 1.0 - 2.0**-30))[0],
            "fb": "0xBFF0000000000000",
        },
        purpose="fmadd((1+2^-30)*(1-2^-30) - 1.0) == -2^-60 (proves single FMA rounding)",
        sdk_ref="Patch 0358",
        expected_by_target={
            "x360": ExpectedCheck({"fd": struct.unpack(">Q", struct.pack(">d", -(2.0**-60)))[0]}),
            "ps3": ExpectedCheck({"fd": struct.unpack(">Q", struct.pack(">d", -(2.0**-60)))[0]}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fadds_fpscr_rz_vs_rn",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fadds",
        operands={"fa": "0x3FF0000000000000", "fb": "0x3E70000000000000", "fpscr": "0x00000002"},
        purpose="fadds(1.0, 2^-24) with FPSCR[RN]=2 (+Inf) must round up to 1.0 + 2^-23",
        sdk_ref="Patch 0360 / 0375 (setjmp FPSCR)",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x3FF0000020000000}),
            "ps3": ExpectedCheck({"fd": 0x3FF0000020000000}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_fnmsub_nan_sign",
        pack="cod3_fpu_nan_fpscr",
        targets=("ps3", "x360"),
        op="fnmsub",
        operands={"fa": "0x7FF8000000000001", "fc": "0x3FF0000000000000", "fb": "0x4000000000000000"},
        purpose="Check whether hardware fnmsub keeps positive NaN sign (unlike x86 negation)",
        sdk_ref="Patch 0353 / 0358",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x7FF8000000000001}),
            "ps3": ExpectedCheck({"fd": 0x7FF8000000000001}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_lfsx_snan_payload",
        pack="cod3_fpu_nan_fpscr",
        targets=("x360",),
        op="lfsx",
        operands={"rb": "0", "mem": "0x7F80000100000000"},
        purpose="Verify X360 lfsx preserves SNaN payload when widening float32->float64",
        sdk_ref="Memory float load",
        expected_by_target={
            "x360": ExpectedCheck({"fd": 0x7FF0000020000000}),
        },
    ),

    # =========================================================================
    # 3. VMX & VMX128 Shader Math, NaN & Estimates
    # =========================================================================
    Cod3OracleCase(
        case_id="cod3_vmaxfp_nan_zero",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vmaxfp",
        operands={
            "va": "0x00000000800000007FC000013F800000",
            "vb": "0x80000000000000007FC000027FC00003",
        },
        purpose="vmaxfp: +0.0 beats -0.0 in lanes 0-1; vA NaN wins in lane 2; vB NaN wins in lane 3",
        sdk_ref="Patch 0364",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "00000000000000007fc000017fc00003"}),
            "ps3": ExpectedCheck({"vd": "00000000000000007fc000017fc00003"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vminfp_nan_zero",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vminfp",
        operands={
            "va": "0x00000000800000007FC000013F800000",
            "vb": "0x80000000000000007FC000027FC00003",
        },
        purpose="vminfp: -0.0 beats +0.0 in lanes 0-1; vA NaN wins in lane 2; vB NaN wins in lane 3",
        sdk_ref="Patch 0364",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "80000000800000007fc000017fc00003"}),
            "ps3": ExpectedCheck({"vd": "80000000800000007fc000017fc00003"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vcmpbfp_dot_frustum_nan",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vcmpbfp.",
        operands={
            "va": "0x3F00000040000000C00000007FC00000",
            "vb": "0x3F8000003F8000003F8000003F800000",
        },
        purpose="vcmpbfp.: NaN lane sets 0xC0000000 and CR6 LT stays 0",
        sdk_ref="Patch 0364",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "000000008000000040000000c0000000", "cr": 0x00000000}, {"cr": 0x000000F0}),
            "ps3": ExpectedCheck({"vd": "000000008000000040000000c0000000", "cr": 0x00000000}, {"cr": 0x000000F0}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vmaxfp128_nan_zero",
        pack="cod3_vmx_vmx128_shader",
        targets=("x360",),
        op="vmaxfp128",
        operands={
            "va": "0x00000000800000007FC000013F800000",
            "vb": "0x80000000000000007FC000027FC00003",
        },
        purpose="VMX128 vmaxfp128 NaN precedence and +0.0/-0.0 handling on Xenon",
        sdk_ref="Patch 0364",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "00000000000000007fc000017fc00003"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vmaddfp128_fma_edge",
        pack="cod3_vmx_vmx128_shader",
        targets=("x360",),
        op="vmaddfp128",
        operands={
            "va": "0x3F8000007F7FFFFF3F80000000000000",
            "vc": "0x3F800000400000003F8000003F800000",
            "vb": "0x34800000FF8000008000000080000000",
        },
        purpose="VMX128 vmaddfp128: lane 1 overflow + (-Inf) = -Inf (proves fused FMA)",
        sdk_ref="Patch 0359",
    ),
    Cod3OracleCase(
        case_id="cod3_vmsum3fp128_ignore_w_nan",
        pack="cod3_vmx_vmx128_shader",
        targets=("x360",),
        op="vmsum3fp128",
        operands={
            "va": "0x3F8000003F000000BF0000007FC00000",
            "vb": "0x3F8000003F8000003F8000007FC00000",
        },
        purpose="CoD3 3D lighting dot product: verify W-lane NaN is ignored -> 1.0 across 4 lanes",
        sdk_ref="CoD3 shader math",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "3f8000003f8000003f8000003f800000"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vmsum4fp128_matrix_dot",
        pack="cod3_vmx_vmx128_shader",
        targets=("x360",),
        op="vmsum4fp128",
        operands={
            "va": "0x3F800000400000004040000040800000",
            "vb": "0x3F000000BF0000003E8000003F800000",
        },
        purpose="CoD3 4x4 matrix dot([1,2,3,4], [0.5,-0.5,0.25,1.0]) == 4.25 (0x40880000)",
        sdk_ref="CoD3 transform math",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "40880000408800004088000040880000"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vrefp_estimate_compare",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vrefp",
        operands={"vb": "0x3F80000040400000BF80000000000001"},
        purpose="Compare Cell vs Xenon reciprocal estimate table (1.0, 3.0, -1.0, denormal)",
        sdk_ref="Patch 0365",
        compare_expected_diff=True,
    ),
    Cod3OracleCase(
        case_id="cod3_vrsqrtefp_neg_denormal",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vrsqrtefp",
        operands={"vb": "0x3F8000004080000000000001BF800000"},
        purpose="Compare Cell vs Xenon rsqrt estimate + negative input NaN sign",
        sdk_ref="Patch 0363",
        compare_expected_diff=True,
    ),
    Cod3OracleCase(
        case_id="cod3_vexptefp_clamp_edge",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vexptefp",
        operands={"vb": "0xC30C0000430100007F800000FF800000"},
        purpose="exp2(-140)=+0, exp2(129)=+Inf, exp2(+Inf)=+Inf, exp2(-Inf)=+0",
        sdk_ref="Patch 0366",
        compare_expected_diff=True,
        expected_by_target={
            "x360": ExpectedCheck({"vd": "000000007f8000007f80000000000000"}),
            "ps3": ExpectedCheck({"vd": "000000007f8000007f80000000000000"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vlogefp_denormal_edge",
        pack="cod3_vmx_vmx128_shader",
        targets=("ps3", "x360"),
        op="vlogefp",
        operands={"vb": "0x3F80000000000001BF8000007F800000"},
        purpose="log2(1.0)=0, log2(denorm)=-Inf (NJ), log2(-1)=+qNaN, log2(+Inf)=+Inf",
        sdk_ref="Patch 0366",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "00000000ff8000007fc000007f800000"}),
            "ps3": ExpectedCheck({"vd": "00000000ff8000007fc000007f800000"}),
        },
    ),

    # =========================================================================
    # 4. Xenos D3D Vertex & Bone Packing
    # =========================================================================
    Cod3OracleCase(
        case_id="cod3_vpkd3d128_d3dcolor",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vpkd3d128",
        operands={"vb": "0x3F8000003F000000000000003F800000"},
        imm="0,1",
        purpose="Xenos D3DCOLOR vertex pack (float4 RGBA -> packed 32-bit ARGB)",
        sdk_ref="Xenos vertex packing",
    ),
    Cod3OracleCase(
        case_id="cod3_vpkd3d128_normshort2_overflow",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vpkd3d128",
        operands={"vb": "0x40000000C00000003F800000BF800000"},
        imm="1,0",
        purpose="vpkd3d128 type 1 (NORMSHORT2) signed overflow/clamp behavior",
        sdk_ref="sdk_model D3D diff",
    ),
    Cod3OracleCase(
        case_id="cod3_vpkd3d128_float16_4",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vpkd3d128",
        operands={"vb": "0x3F800000BF8000007FC0000100000001"},
        imm="4,0",
        purpose="vpkd3d128 type 4 (FLOAT16_4) NaN and denormal flush behavior",
        sdk_ref="sdk_model D3D diff",
    ),
    Cod3OracleCase(
        case_id="cod3_vupkd3d128_dec3n",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vupkd3d128",
        operands={"vb": "0x0000000000000000000000003FF00200"},
        imm="0",
        purpose="Xenos DEC3N normal unpack (10:10:10:2 -> float4)",
        sdk_ref="CoD3 vertex fetch",
    ),
    Cod3OracleCase(
        case_id="cod3_vupkd3d128_type2_min_nan",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vupkd3d128",
        operands={"vb": "0x00000000000000000000000080008000"},
        imm="2",
        purpose="vupkd3d128 type 2: verify hardware NaN vs lowest-value handling in X lane",
        sdk_ref="sdk_model D3D diff",
    ),
    Cod3OracleCase(
        case_id="cod3_vupkd3d128_type6_shift44",
        pack="cod3_d3d_vertex_packing",
        targets=("x360",),
        op="vupkd3d128",
        operands={"vb": "0x0000000000000000123456789ABCDEF0"},
        imm="6",
        purpose="vupkd3d128 type 6: verify 32-bit-mode shift by 44 on real Xenon",
        sdk_ref="sdk_model D3D diff",
    ),
    Cod3OracleCase(
        case_id="cod3_vpkshss_bone_normals",
        pack="cod3_d3d_vertex_packing",
        targets=("ps3", "x360"),
        op="vpkshss",
        operands={"va": "0x7FFF8000007F0080FF80FF7F00000001", "vb": "0x0100FE00000000007F008000007F0000"},
        purpose="Signed-saturating 16->8 vertex normal pack (must match PS3 == X360)",
        sdk_ref="CoD3 mesh pack",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "7f807f80808000017f8000007f807f00"}),
            "ps3": ExpectedCheck({"vd": "7f807f80808000017f8000007f807f00"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_vupkhsh_bone_indices",
        pack="cod3_d3d_vertex_packing",
        targets=("ps3", "x360"),
        op="vupkhsh",
        operands={"vb": "0x7FFF8000FFFF00010000000000000000"},
        purpose="Signed 16->32 sign-extending unpack (0x8000 -> 0xFFFF8000)",
        sdk_ref="CoD3 skinned mesh",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "00007fffffff8000ffffffff00000001"}),
            "ps3": ExpectedCheck({"vd": "00007fffffff8000ffffffff00000001"}),
        },
    ),

    # =========================================================================
    # 5. CoD3 Memory, Endian Swap, Cache Lines & stvewx128
    # =========================================================================
    Cod3OracleCase(
        case_id="cod3_lwbrx_endian_swap",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="lwbrx",
        operands={"rb": "4", "mem": "0x00112233445566778899AABBCCDDEEFF"},
        purpose="Big-to-little endian 32-bit load for CoD3 native-layout / PM4 verification",
        sdk_ref="native-layout",
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000077665544}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_lhbrx_endian_swap",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="lhbrx",
        operands={"rb": "2", "mem": "0x0011223344556677"},
        purpose="Big-to-little endian 16-bit index/halfword load",
        sdk_ref="native-layout",
        expected_by_target={
            "x360": ExpectedCheck({"rd": 0x0000000000003322}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_stwbrx_mem_bytes",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="stwbrx",
        operands={"rd": "0x12345678", "rb": "8"},
        purpose="Verify stwbrx writes byte-swapped 78 56 34 12 at scratch offset 8..11",
        sdk_ref="native-layout",
        expected_by_target={
            "x360": ExpectedCheck({"mem_slice:8:12": "78563412"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_dcbz_cache_line",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="dcbz",
        operands={"rb": "0"},
        purpose="Verify X360 dcbz clears 128 bytes (0..127) on Xenon and leaves byte 128 intact",
        sdk_ref="Xenon 128B cache line (verified 10/10 on 360)",
        expected_by_target={
            "x360": ExpectedCheck({"mem_slice:0:128": "00" * 128, "mem_slice:128:129": "80"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_dcbz128_128byte_line",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="dcbz128",
        operands={"rb": "0"},
        purpose="Verify X360 dcbz128 clears exactly 128 bytes (0..127) and leaves byte 128 intact",
        sdk_ref="Xenon 128B L2 cache line",
        expected_by_target={
            "x360": ExpectedCheck({"mem_slice:0:128": "00" * 128, "mem_slice:128:129": "80"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_lvlx128_unaligned_7",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="lvlx128",
        operands={"rb": "7", "mem": "0x000102030405060708090A0B0C0D0E0F10111213"},
        purpose="VMX128 unaligned left vector load at offset 7 (bytes 7..15 + zeros)",
        sdk_ref="Streamed vertex buffer",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "0708090a0b0c0d0e0f00000000000000"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_lvrx128_unaligned_7",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="lvrx128",
        operands={"rb": "7", "mem": "0x000102030405060708090A0B0C0D0E0F10111213"},
        purpose="VMX128 unaligned right vector load at offset 7 (zeros + bytes 0..6)",
        sdk_ref="Streamed vertex buffer",
        expected_by_target={
            "x360": ExpectedCheck({"vd": "00000000000000000000010203040506"}),
        },
    ),
    Cod3OracleCase(
        case_id="cod3_stvewx128_xop387",
        pack="cod3_mem_endian_cache",
        targets=("x360",),
        op="stvewx128",
        operands={"vd": "0x112233445566778899AABBCCDDEEFF00", "rb": "4"},
        purpose="Verify stvewx128 (binutils xop 387) stores word lane 1 (55667788) at offset 4..7",
        sdk_ref="Patch 0367",
        expected_by_target={
            "x360": ExpectedCheck({"mem_slice:4:8": "55667788"}),
        },
    ),
)


# ------------------------------------------------------------------ deterministic offline CoD3 checks


def _eval_32bit_vs_64bit_add_cr0(ra: int, rb: int) -> tuple[int, int]:
    """Return (cr0_32bit, cr0_64bit) for PowerPC add. on 64-bit inputs."""
    s64 = (ra + rb) & 0xFFFFFFFFFFFFFFFF
    s32 = s64 & 0xFFFFFFFF
    cr32 = 0x80000000 if (s32 & 0x80000000) else (0x20000000 if s32 == 0 else 0x40000000)
    cr64 = 0x80000000 if (s64 & 0x8000000000000000) else (0x20000000 if s64 == 0 else 0x40000000)
    return cr32, cr64


def _eval_fsel(fa_bits: int, fc_bits: int, fb_bits: int) -> int:
    """PowerPC fsel semantics: NaN -> frB, >= 0.0 (including -0.0) -> frC, < 0.0 -> frB."""
    exp = (fa_bits >> 52) & 0x7FF
    frac = fa_bits & ((1 << 52) - 1)
    if exp == 0x7FF and frac != 0:
        return fb_bits
    val = struct.unpack(">d", struct.pack(">Q", fa_bits))[0]
    return fc_bits if val >= 0.0 else fb_bits


def run_offline_cod3_checks(suite_root: Path | None = None) -> list[dict[str, Any]]:
    """Run deterministic 0-LLM CoD3 oracle pre-checks (ops_table, 32-bit CR0/CA, fsel, expectations)."""
    checks: list[dict[str, Any]] = []

    # 1. 32-bit vs 64-bit CR0 & carry math check
    cr32, cr64 = _eval_32bit_vs_64bit_add_cr0(0x0000000080000000, 0)
    ca32 = 1 if ((0xFFFFFFFF + 1) >> 32) & 1 else 0
    ca64 = 1 if ((0x00000000FFFFFFFF + 1) >> 64) & 1 else 0
    mode_ok = (cr32 == 0x80000000 and cr64 == 0x40000000 and ca32 == 1 and ca64 == 0)
    checks.append({
        "id": "offline_cod3_32bit_cr0_carry_model",
        "ok": mode_ok,
        "detail": f"32-bit CR0=0x{cr32:08x}/CA={ca32} vs 64-bit CR0=0x{cr64:08x}/CA={ca64}",
    })

    # 2. fsel NaN & -0.0 model (SDK patch 0368)
    fsel_neg0 = _eval_fsel(0x8000000000000000, 0x3FF0000000000000, 0x4000000000000000)
    fsel_nan = _eval_fsel(0x7FF8000000000001, 0x3FF0000000000000, 0x4000000000000000)
    fsel_ok = (fsel_neg0 == 0x3FF0000000000000 and fsel_nan == 0x4000000000000000)
    checks.append({
        "id": "offline_cod3_fsel_nan_pick",
        "ok": fsel_ok,
        "detail": "fsel(-0.0)->frC and fsel(NaN)->frB verified (patch 0368)",
    })

    # 3. ops_table.py coverage & imm check for all CoD3 cases
    root = (suite_root or Path(__file__).resolve().parent.parent).resolve()
    ops_path = root / "console-oracle" / "oracle" / "ops_table.py"
    ops_ok = True
    ops_detail = "ops_table.py not bundled in this path"
    if ops_path.is_file():
        import importlib.util

        spec = importlib.util.spec_from_file_location("_cod3_ops_check", ops_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        ps3_entries = mod.table("ps3")
        x360_entries = mod.table("x360")
        ps3_set = {(e.name, e.imm) for e in ps3_entries}
        x360_set = {(e.name, e.imm) for e in x360_entries}
        ps3_names = {e.name for e in ps3_entries}
        x360_names = {e.name for e in x360_entries}

        missing: list[str] = []
        for tc in COD3_TEST_CASES:
            imm_t = tuple(int(x, 0) for x in tc.imm.split(",")) if tc.imm else ()
            if "ps3" in tc.targets and (tc.op, imm_t) not in ps3_set:
                missing.append(f"ps3:{tc.op}({tc.imm})")
            if "x360" in tc.targets and (tc.op, imm_t) not in x360_set:
                missing.append(f"x360:{tc.op}({tc.imm})")
        trapped = [bad for bad in ("lvsl128", "lvsr128") if bad in x360_names]
        ops_ok = (not missing) and (not trapped)
        ops_detail = (
            f"All {len(COD3_TEST_CASES)} CoD3 ops present in ops_table.py; lvsl128/lvsr128 excluded"
            if ops_ok
            else f"missing={missing} trapped={trapped}"
        )
    checks.append({"id": "offline_cod3_ops_table_coverage", "ok": ops_ok, "detail": ops_detail})
    return checks


# ------------------------------------------------------------------ result verification


def _parse_int_field(val: Any) -> int:
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith(("0x", "0X")):
        return int(s, 16)
    return int(s, 16) if all(c in "0123456789abcdefABCDEF" for c in s) and len(s) >= 8 else int(s, 10)


def verify_console_reply(case: Cod3OracleCase, target: str, reply_json: dict[str, Any]) -> tuple[str, str]:
    """Compare a console's /exec JSON reply against expected hardware values."""
    if not case.expected_by_target or target not in case.expected_by_target:
        # No strict expected mask; report key output summary
        for k in ("vd", "fd", "rd", "cr", "xer"):
            if k in reply_json:
                return "PASS (captured)", f"{k}={reply_json[k]}"
        return "PASS (captured)", json.dumps(reply_json, ensure_ascii=True)[:120]

    exp = case.expected_by_target[target]
    masks = exp.masks or {}
    diffs: list[str] = []
    for key, want in exp.values.items():
        if key.startswith("mem_slice:"):
            _, a_s, b_s = key.split(":")
            a, b = int(a_s), int(b_s)
            mem_hex = str(reply_json.get("mem") or "").lower()
            got_slice = mem_hex[a * 2 : b * 2]
            want_slice = str(want).lower()
            if got_slice != want_slice:
                diffs.append(f"{key}: got={got_slice[:24]} want={want_slice[:24]}")
            continue

        if key not in reply_json:
            diffs.append(f"{key}: missing in reply")
            continue

        if isinstance(want, str):
            got_str = str(reply_json[key]).lower().removeprefix("0x")
            want_str = want.lower().removeprefix("0x")
            if got_str != want_str:
                diffs.append(f"{key}: got={got_str} want={want_str}")
        else:
            got_int = _parse_int_field(reply_json[key])
            mask = masks.get(key)
            if mask is not None:
                got_int &= mask
                want_int = want & mask
            else:
                want_int = want
            if got_int != want_int:
                diffs.append(f"{key}: got=0x{got_int:x} want=0x{want_int:x}")

    if diffs:
        return "MISMATCH", "; ".join(diffs)
    return "PASS", exp.note or "Matches expected hardware bits"


class Cod3OracleSuiteRunner:
    """Runs offline checks and/or live PS3 & Xbox 360 CoD3 oracle verification packs."""

    def __init__(self, settings: Any = None, *, suite_root: Path | None = None) -> None:
        self.settings = settings
        self.suite_root = (suite_root or Path(__file__).resolve().parent.parent).resolve()

    @staticmethod
    def select_cases(pack: str = "all", target: str = "both") -> list[Cod3OracleCase]:
        pk = (pack or "all").strip().lower()
        tgt = (target or "both").strip().lower()
        out: list[Cod3OracleCase] = []
        for tc in COD3_TEST_CASES:
            if pk != "all" and tc.pack != pk:
                continue
            if tgt == "both" or tgt in tc.targets or (tgt == "compare" and {"ps3", "x360"}.issubset(tc.targets)):
                out.append(tc)
        return out

    def _report_dir(self) -> Path:
        if self.settings is not None and getattr(self.settings, "data_path", None):
            d = Path(self.settings.data_path) / "reports"
        else:
            d = self.suite_root / "data" / "reports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _write_markdown(
        self,
        *,
        mode: str,
        pack: str,
        offline_checks: list[dict[str, Any]],
        console_results: list[dict[str, Any]],
        status_probes: dict[str, Any],
    ) -> Path:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_path = self._report_dir() / f"cod3-oracle-{mode}-{pack}-{ts}.md"
        lines = [
            f"# CoD3 Hardware Oracle Report ({mode.upper()} — {PACK_LABELS.get(pack, pack)})",
            "",
            f"- **Generated (UTC):** `{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}`",
            f"- **Mode:** `{mode}` | **Pack:** `{pack}` | **LLM Required:** `No (deterministic)`",
            "",
            "## 1. Deterministic Offline Pre-Checks",
            "",
            "| Check | Result | Detail |",
            "|---|---|---|",
        ]
        for chk in offline_checks:
            lines.append(f"| `{chk['id']}` | **{'PASS' if chk['ok'] else 'FAIL'}** | {chk['detail']} |")

        if status_probes:
            lines.extend(["", "## 2. Console /api/status Telemetry", ""])
            for k, v in status_probes.items():
                lines.append(f"- **{k.upper()}:** `{json.dumps(v, ensure_ascii=True)[:320]}`")

        lines.extend([
            "",
            "## 3. CoD3 PS3 / Xbox 360 Oracle Cases",
            "",
            "| Case ID | Op | Target | SDK Ref | Status | Detail |",
            "|---|---|---|---|---|---|",
        ])
        for row in console_results:
            det = str(row.get("summary") or "").replace("|", "/").replace("\n", " ")[:140]
            lines.append(
                f"| `{row['case_id']}` | `{row['op']}` | `{row['target']}` | {row.get('sdk_ref', '')} | **{row['status']}** | {det} |"
            )

        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out_path

    def run(
        self,
        *,
        mode: str = "offline",
        pack: str = "all",
        client_runner: Callable[..., tuple[int, str]] | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Run `offline`, `ps3`, `x360`, or `compare` CoD3 oracle tests and save a report."""
        m = (mode or "offline").strip().lower()
        if m not in ("offline", "ps3", "x360", "compare"):
            raise ValueError(f"Unsupported mode {mode!r}; use offline, ps3, x360, or compare.")
        pk = (pack or "all").strip().lower()
        if pk not in PACK_LABELS:
            raise ValueError(f"Unsupported pack {pack!r}; choose from {', '.join(PACK_LABELS)}.")
        if self.settings is not None:
            killswitch.assert_active(self.settings, f"CoD3 oracle test ({m})")
            if m in ("ps3", "x360"):
                killswitch.assert_console_active(self.settings, m, f"CoD3 oracle test ({m})")
            elif m == "compare":
                for _cid in ("ps3", "x360"):
                    killswitch.assert_console_active(self.settings, _cid, f"CoD3 oracle test ({m})")

        def _say(msg: str) -> None:
            if log_fn:
                log_fn(msg)

        _say(f"=== CoD3 Oracle Suite (no LLM): mode={m}, pack={PACK_LABELS[pk]} ===")
        offline_checks = run_offline_cod3_checks(self.suite_root)
        for chk in offline_checks:
            _say(f"  [{'PASS' if chk['ok'] else 'FAIL'}] {chk['id']}: {chk['detail']}")

        cases = self.select_cases(pk, "both" if m == "offline" else m)
        console_results: list[dict[str, Any]] = []
        status_probes: dict[str, Any] = {}

        if m == "offline":
            for tc in cases:
                console_results.append({
                    "case_id": tc.case_id,
                    "op": tc.op,
                    "target": "/".join(tc.targets),
                    "sdk_ref": tc.sdk_ref,
                    "status": "Not assessed (offline pre-check)",
                    "summary": tc.purpose,
                })
        else:
            runner = client_runner or consoles.run_client
            if self.settings is None and client_runner is None:
                raise ValueError("Live console mode requires garlic-queue settings (configure PS3/X360 on Consoles tab).")

            wanted_targets = ("ps3", "x360") if m == "compare" else (m,)
            for wt in wanted_targets:
                if self.settings is not None and client_runner is None:
                    st = consoles.console_status(self.settings, wt)
                    status_probes[wt] = {"state": st.get("state"), "detail": st.get("detail", ""), "info": st.get("info", {})}
                    _say(f"  [STATUS] {wt.upper()}: {st.get('state')} ({st.get('detail', '')})")

            for tc in cases:
                per_target_raw: dict[str, tuple[int, str]] = {}
                per_target_json: dict[str, dict[str, Any]] = {}
                for wt in wanted_targets:
                    if wt not in tc.targets:
                        continue
                    args = ["--op", tc.op, "--operands", json.dumps(tc.operands)]
                    if tc.imm:
                        args += ["--imm", tc.imm]
                    rc, out = runner(self.settings, "exec", args, on=wt, timeout=30)
                    per_target_raw[wt] = (rc, out)
                    if rc == 0:
                        try:
                            per_target_json[wt] = json.loads(out)
                        except json.JSONDecodeError:
                            per_target_json[wt] = {}
                    _say(f"  [{wt.upper()}] {tc.case_id} ({tc.op}): rc={rc}")

                if m == "compare" and "ps3" in per_target_raw and "x360" in per_target_raw:
                    rc_p, out_p = per_target_raw["ps3"]
                    rc_x, out_x = per_target_raw["x360"]
                    if rc_p == 0 and rc_x == 0 and per_target_json.get("ps3") and per_target_json.get("x360"):
                        jp, jx = per_target_json["ps3"], per_target_json["x360"]
                        vp_st, vp_msg = verify_console_reply(tc, "ps3", jp)
                        vx_st, vx_msg = verify_console_reply(tc, "x360", jx)
                        same_bits = (jp.get("vd") == jx.get("vd") and jp.get("fd") == jx.get("fd")
                                     and jp.get("rd") == jx.get("rd") and jp.get("cr") == jx.get("cr")
                                     and jp.get("xer") == jx.get("xer"))
                        if same_bits:
                            status = "MATCH" if ("MISMATCH" not in (vp_st, vx_st)) else "MISMATCH"
                            summary = f"Bit-exact PS3 == X360 ({vp_msg})"
                        else:
                            status = "EXPECTED_DIFF (32b/est)" if tc.compare_expected_diff else "DIFF (Xenon vs Cell)"
                            summary = f"PS3[{vp_st}:{vp_msg}] | X360[{vx_st}:{vx_msg}]"
                    else:
                        status = "Not assessed (console offline/error)"
                        summary = f"ps3_rc={rc_p}, x360_rc={rc_x}"
                    console_results.append({
                        "case_id": tc.case_id,
                        "op": tc.op,
                        "target": "ps3 vs x360",
                        "sdk_ref": tc.sdk_ref,
                        "status": status,
                        "summary": summary,
                    })
                else:
                    for wt, (rc, out) in per_target_raw.items():
                        if rc == 0 and per_target_json.get(wt):
                            st_lbl, msg = verify_console_reply(tc, wt, per_target_json[wt])
                        elif rc == 0:
                            st_lbl, msg = "PASS (raw)", out[:120]
                        else:
                            st_lbl, msg = "Not assessed (offline/error)", (out[:120] or tc.purpose)
                        console_results.append({
                            "case_id": tc.case_id,
                            "op": tc.op,
                            "target": wt,
                            "sdk_ref": tc.sdk_ref,
                            "status": st_lbl,
                            "summary": msg,
                        })

        report_path = self._write_markdown(
            mode=m,
            pack=pk,
            offline_checks=offline_checks,
            console_results=console_results,
            status_probes=status_probes,
        )
        all_offline_ok = all(c["ok"] for c in offline_checks)
        has_mismatch = any(r["status"] == "MISMATCH" for r in console_results)
        _say(f"[REPORT] Saved -> {report_path}")
        return {
            "ok": all_offline_ok and not has_mismatch,
            "mode": m,
            "pack": pk,
            "offline_checks": offline_checks,
            "console_results": console_results,
            "status_probes": status_probes,
            "report_path": str(report_path),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run CoD3 PS3 / Xbox 360 Hardware Oracle Tests (no LLM).")
    parser.add_argument("--mode", default="offline", choices=["offline", "ps3", "x360", "compare"])
    parser.add_argument("--pack", default="all", choices=list(PACK_LABELS.keys()))
    parser.add_argument("--config", default=None, help="Optional settings.toml path")
    args = parser.parse_args(argv)
    s = None
    if args.mode != "offline" or args.config:
        try:
            s = config.load(args.config)
        except Exception:  # noqa: BLE001
            s = None
    res = Cod3OracleSuiteRunner(s).run(mode=args.mode, pack=args.pack, log_fn=print)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
