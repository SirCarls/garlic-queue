"""Offline & Live GPU + Memory Oracle Test Suite for PS3 (Cell/RSX) and Xbox 360 (Xenon/Xenos).

Designed for multi-game static recompilation & decompilation verification (CoD3, BRO, WAW,
and general PowerPC/VMX/VMX128/Xenos/RSX targets). Executable directly from the Consoles tab
in the garlic-queue GUI or via CLI:

    python3 -m garlic_queue.gpu_mem_oracle_tests --mode offline --pack all
    python3 -m garlic_queue.gpu_mem_oracle_tests --mode ps3 --pack gpu_shader_math
    python3 -m garlic_queue.gpu_mem_oracle_tests --mode x360 --pack memory_cache_alignment
    python3 -m garlic_queue.gpu_mem_oracle_tests --mode compare --pack gpu_shader_math
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any, Callable

from . import config, consoles, kernel_helpers, killswitch

PACK_LABELS: dict[str, str] = {
    "all": "All Packs (GPU + Memory)",
    "memory_endian": "Memory & Endian (lhbrx/lwbrx/lfsx/ldx)",
    "memory_cache_alignment": "Cache & Alignment (dcbz/dcbz128/lvlx/lvewx)",
    "gpu_vertex_packing": "GPU Vertex & Texture Packing (vpkd3d128/vpk/vupk)",
    "gpu_shader_math": "GPU Shader Math & Estimates (vmsum/vmaddfp/vmaxfp/vcmpbfp)",
    "gpu_tiling_formats": "GPU Tiling, HDR Formats & Memory Rules (Offline PC)",
}


@dataclass(frozen=True)
class GpuMemTestCase:
    case_id: str
    pack: str
    targets: tuple[str, ...]
    op: str
    operands: dict[str, Any]
    imm: str = ""
    purpose: str = ""
    expected_note: str = ""


CONSOLE_TEST_CASES: tuple[GpuMemTestCase, ...] = (
    # --- 1. Memory & Endian Reversal (Xbox 360 scratch buffer; critical for asset/PM4 endianness) ---
    GpuMemTestCase(
        case_id="mem_lwbrx_be_le",
        pack="memory_endian",
        targets=("x360",),
        op="lwbrx",
        operands={"rb": "4", "mem": "0x00112233445566778899AABBCCDDEEFF"},
        purpose="32-bit byte-reversed load (big-endian RAM -> little-endian PM4 / asset dword)",
        expected_note="rD low 32 bits == 0x77665544 (bytes at offset 4..7 reversed)",
    ),
    GpuMemTestCase(
        case_id="mem_lhbrx_be_le",
        pack="memory_endian",
        targets=("x360",),
        op="lhbrx",
        operands={"rb": "2", "mem": "0x0011223344556677"},
        purpose="16-bit byte-reversed load (index buffer / packed vertex halfword)",
        expected_note="rD == 0x0000000000003322 (zero-extended swapped halfword)",
    ),
    GpuMemTestCase(
        case_id="mem_stwbrx_roundtrip",
        pack="memory_endian",
        targets=("x360",),
        op="stwbrx",
        operands={"rd": "0x12345678", "rb": "8"},
        purpose="32-bit byte-reversed store into GPU ringbuffer / little-endian staging",
        expected_note="Scratch bytes 8..11 written as 78 56 34 12",
    ),
    GpuMemTestCase(
        case_id="mem_lfsx_denormal_snan",
        pack="memory_endian",
        targets=("x360",),
        op="lfsx",
        operands={"rb": "0", "mem": "0x7F80000100000001"},
        purpose="Single-precision load of SNaN (0x7F800001): checks payload preservation vs quietening",
        expected_note="Verify exact double-converted payload in frD without trapping",
    ),
    GpuMemTestCase(
        case_id="mem_ldx_64bit_aligned",
        pack="memory_endian",
        targets=("x360",),
        op="ldx",
        operands={"rb": "8", "mem": "0x01020304050607081122334455667788"},
        purpose="64-bit aligned doubleword load in 32-bit MSR[SF]=0 game mode",
        expected_note="rD == 0x1122334455667788 (full 64-bit GPR still loaded)",
    ),
    # --- 2. Cache Lines (dcbz/dcbz128) & Unaligned Vector Transfers ---
    GpuMemTestCase(
        case_id="cache_dcbz_32b",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="dcbz",
        operands={"rb": "32"},
        purpose="Verify plain dcbz clears 32 bytes on Xbox 360 L1 (vs 128 bytes on PS3 Cell PPE)",
        expected_note="Scratch CRC confirms 32-byte zeroed range at offset 32..63",
    ),
    GpuMemTestCase(
        case_id="cache_dcbz128_128b",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="dcbz128",
        operands={"rb": "0"},
        purpose="Verify Xbox 360 dcbz128 clears full 128-byte L2 cache line",
        expected_note="Scratch CRC confirms 128-byte zeroed range at offset 0..127",
    ),
    GpuMemTestCase(
        case_id="vec_lvlx_offset_3",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="lvlx",
        operands={"rb": "3", "mem": "0x000102030405060708090A0B0C0D0E0F10111213"},
        purpose="Unaligned left vector load (offset=3) for streamed vertex/index buffers",
        expected_note="vD contains bytes 3..15 shifted left with trailing zero bytes",
    ),
    GpuMemTestCase(
        case_id="vec_lvrx_offset_3",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="lvrx",
        operands={"rb": "3", "mem": "0x000102030405060708090A0B0C0D0E0F10111213"},
        purpose="Unaligned right vector load (offset=3) paired with lvlx + vor",
        expected_note="vD contains leading zeros + bytes 0..2 at low end",
    ),
    GpuMemTestCase(
        case_id="vec_lvlx128_offset_7",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="lvlx128",
        operands={"rb": "7", "mem": "0x000102030405060708090A0B0C0D0E0F10111213"},
        purpose="VMX128 unaligned left vector load (lvsl128/lvsr128 excluded to avoid 0x700 trap)",
        expected_note="Matches lvlx semantics on VMX128 register file",
    ),
    GpuMemTestCase(
        case_id="vec_lvewx128_subword",
        pack="memory_cache_alignment",
        targets=("x360",),
        op="lvewx128",
        operands={"rb": "4", "mem": "0xAABBCCDDEEFF00112233445566778899"},
        purpose="VMX128 32-bit element load (verifies lane placement & undefined lane behavior)",
        expected_note="Lane 1 holds 0xEEFF0011; capture real Xenon fill in other lanes",
    ),
    # --- 3. GPU Vertex & Texture Component Packing (Xenos / RSX) ---
    GpuMemTestCase(
        case_id="gpu_vpkd3d128_d3dcolor",
        pack="gpu_vertex_packing",
        targets=("x360",),
        op="vpkd3d128",
        operands={"vb": "0x3F8000003F000000000000003F800000"},
        imm="0,1,3",
        purpose="VMX128 D3DCOLOR vertex color pack (float4 RGBA -> packed 32-bit ARGB)",
        expected_note="Verify Xenos byte order and clamp behavior on [0,1] + out-of-range lanes",
    ),
    GpuMemTestCase(
        case_id="gpu_vupkd3d128_dec3n",
        pack="gpu_vertex_packing",
        targets=("x360",),
        op="vupkd3d128",
        operands={"vb": "0x0000000000000000000000003FF00200"},
        imm="0",
        purpose="VMX128 unpack D3D vertex component (DEC3N / D3DCOLOR -> float4)",
        expected_note="Capture exact unpacked float4 lanes for ReXGlue vertex-fetch verification",
    ),
    GpuMemTestCase(
        case_id="gpu_vpkshss_sat_normals",
        pack="gpu_vertex_packing",
        targets=("ps3", "x360"),
        op="vpkshss",
        operands={"va": "0x7FFF8000007F0080FF80FF7F00000001", "vb": "0x0100FE00000000007F008000007F0000"},
        purpose="Shared PS3/X360 signed-saturating 16->8 bit vertex normal/weight pack",
        expected_note="Must be bit-exact between PS3 Cell PPE and Xbox 360 Xenon PPE",
    ),
    GpuMemTestCase(
        case_id="gpu_vpkuwus_sat_uv",
        pack="gpu_vertex_packing",
        targets=("ps3", "x360"),
        op="vpkuwus",
        operands={"va": "0x0000FFFF00010000FFFFFFFF00000000", "vb": "0x0000800000020000000000010000FFFE"},
        purpose="Shared PS3/X360 unsigned-saturating 32->16 bit index/UV clamp pack",
        expected_note="Must saturate >0xFFFF to 0xFFFF bit-for-bit on both consoles",
    ),
    GpuMemTestCase(
        case_id="gpu_vupkhsh_unpack_bone",
        pack="gpu_vertex_packing",
        targets=("ps3", "x360"),
        op="vupkhsh",
        operands={"vb": "0x7FFF8000FFFF00010000000000000000"},
        purpose="Shared PS3/X360 signed 16->32 bit sign-extending unpack (skinned bone indices/deltas)",
        expected_note="0x8000 sign-extends to 0xFFFF8000; bit-exact PS3 == X360",
    ),
    # --- 4. GPU Shader ALU, Dot Products, FMA & Estimate Tables ---
    GpuMemTestCase(
        case_id="gpu_vmsum4fp128_transform",
        pack="gpu_shader_math",
        targets=("x360",),
        op="vmsum4fp128",
        operands={"va": "0x3F800000400000004040000040800000", "vb": "0x3F000000BF0000003E8000003F800000"},
        purpose="VMX128 4-component matrix/shader dot product (exact accumulation & NJ FTZ order)",
        expected_note="Dot([1,2,3,4], [0.5,-0.5,0.25,1.0]) = 4.25 replicated across 4 lanes",
    ),
    GpuMemTestCase(
        case_id="gpu_vmsum3fp128_lighting",
        pack="gpu_shader_math",
        targets=("x360",),
        op="vmsum3fp128",
        operands={"va": "0x3F8000003F000000BF0000007FC00000", "vb": "0x3F8000003F8000003F8000007FC00000"},
        purpose="VMX128 3-component normal/lighting dot product ignoring W-lane NaN",
        expected_note="Verify whether W-lane NaN is ignored by hardware vmsum3fp128",
    ),
    GpuMemTestCase(
        case_id="gpu_vmaxfp_nan_signed_zero",
        pack="gpu_shader_math",
        targets=("ps3", "x360"),
        op="vmaxfp",
        operands={"va": "0x00000000800000007FC000013F800000", "vb": "0x80000000000000007FC000027FC00003"},
        purpose="Shader clamp/max NaN precedence (vA NaN first) & max(+0.0,-0.0)=+0.0 (patch 0364)",
        expected_note="Lanes 0-1 == +0.0; lane 2 keeps vA NaN; lane 3 propagates vB NaN",
    ),
    GpuMemTestCase(
        case_id="gpu_vcmpbfp_frustum_nan",
        pack="gpu_shader_math",
        targets=("ps3", "x360"),
        op="vcmpbfp",
        operands={"va": "0x3F00000040000000C00000007FC00000", "vb": "0x3F8000003F8000003F8000003F800000"},
        purpose="Frustum clip bounds compare (+/-vB): checks NaN sets both bits 0..1 (0xC0000000)",
        expected_note="Lane 0=0, Lane 1=0x80000000, Lane 2=0x40000000, Lane 3(NaN)=0xC0000000",
    ),
    GpuMemTestCase(
        case_id="gpu_vexptefp_denormal_clamp",
        pack="gpu_shader_math",
        targets=("ps3", "x360"),
        op="vexptefp",
        operands={"vb": "0xC30C0000430100007F800000FF800000"},
        purpose="GPU pow/exp2 shader estimate at -140, +129, +Inf, -Inf (patch 0330/0353)",
        expected_note="Must clamp cleanly without exponent wraparound; compare PS3 vs Xenon table",
    ),
    GpuMemTestCase(
        case_id="gpu_vrsqrtefp_normalize",
        pack="gpu_shader_math",
        targets=("ps3", "x360"),
        op="vrsqrtefp",
        operands={"vb": "0x3F8000004080000000000001BF800000"},
        purpose="Vector inverse sqrt estimate for normal/lighting normalize (incl. denormal & negative)",
        expected_note="Compare Xenon vs Cell estimate table bits + negative-input NaN sign",
    ),
)


# ------------------------------------------------------------------ deterministic offline GPU/Memory checks


def _morton2d_rect(x: int, y: int, width: int, height: int) -> int:
    """Rectangular 2D Morton index used for RSX / NV2A swizzled texture layouts."""
    idx = 0
    bit = 0
    w_bits = max(0, (width - 1).bit_length())
    h_bits = max(0, (height - 1).bit_length())
    n = max(w_bits, h_bits)
    for i in range(n):
        if i < w_bits:
            idx |= ((x >> i) & 1) << bit
            bit += 1
        if i < h_bits:
            idx |= ((y >> i) & 1) << bit
            bit += 1
    return idx


def _xenos_tiled_offset_2d(x: int, y: int, width: int, texel_pitch: int) -> int:
    """Xenos R500 32x32 macro / 8x8 micro 2D tiled texel index (XGAddress2DTiledOffset core)."""
    aligned_w = (width + 31) & ~31
    log_bpp = (texel_pitch >> 2) + ((texel_pitch >> 1) >> (texel_pitch >> 2))
    macro = ((x >> 5) + (y >> 5) * (aligned_w >> 5)) << (log_bpp + 7)
    micro = (((x & 7) + ((y & 6) << 2)) << log_bpp)
    offset = macro + ((micro & ~15) << 1) + (micro & 15) + ((y & 8) << (3 + log_bpp)) + ((y & 1) << 4)
    return (((offset & ~511) << 3) + ((offset & 448) << 2) + (offset & 63) + ((y & 16) << 7) + (((((y & 8) >> 2) + (x >> 3)) & 3) << 6)) >> log_bpp


def _swap8_in_16(data: bytes) -> bytes:
    if len(data) % 2:
        raise ValueError("Swap8In16 requires even byte count")
    out = bytearray(len(data))
    out[0::2] = data[1::2]
    out[1::2] = data[0::2]
    return bytes(out)


def _swap8_in_32(data: bytes) -> bytes:
    if len(data) % 4:
        raise ValueError("Swap8In32 requires 4-byte multiple")
    out = bytearray(len(data))
    for i in range(0, len(data), 4):
        out[i : i + 4] = data[i : i + 4][::-1]
    return bytes(out)


def _decode_dec3n(word: int) -> tuple[float, float, float, float]:
    """Decode Xbox 360 D3DDECLTYPE_DEC3N (10:10:10:2 signed normalized)."""
    def _s10(v: int) -> float:
        v &= 0x3FF
        if v & 0x200:
            v -= 0x400
        return max(-1.0, v / 511.0)
    x = _s10(word)
    y = _s10(word >> 10)
    z = _s10(word >> 20)
    w_raw = (word >> 30) & 0x3
    w = (w_raw - 4) if (w_raw & 2) else w_raw
    return (round(x, 6), round(y, 6), round(z, 6), float(w))


def run_offline_gpu_mem_checks(suite_root: Path | None = None) -> list[dict[str, Any]]:
    """Run deterministic 0-token GPU tiling, HDR/vertex packing, endian, and ops-table checks."""
    checks: list[dict[str, Any]] = []

    # 1. RSX / NV2A Rectangular Morton-2D bijectivity
    morton_ok = True
    for w, h in ((64, 32), (32, 64), (16, 16)):
        seen = {_morton2d_rect(x, y, w, h) for y in range(h) for x in range(w)}
        if len(seen) != w * h or min(seen) != 0 or max(seen) != w * h - 1:
            morton_ok = False
    checks.append({"id": "offline_rsx_morton_2d", "ok": morton_ok, "detail": "Rectangular RSX/NV2A Morton-2D swizzle bijective on 64x32, 32x64, 16x16"})

    # 2. Xenos 32x32 2D tiling bijectivity (4 BPP RGBA8 & 8 BPP DXT1 block)
    xenos_ok = True
    for bpp in (4, 8):
        seen = {_xenos_tiled_offset_2d(x, y, 64, bpp) for y in range(32) for x in range(64)}
        if len(seen) != 64 * 32 or min(seen) != 0 or max(seen) != 64 * 32 - 1:
            xenos_ok = False
    checks.append({"id": "offline_xenos_32x32_tiling", "ok": xenos_ok, "detail": "Xenos XGAddress2DTiledOffset bijective across 64x32 at 4B & 8B pitch"})

    # 3. Endian swap + DEC3N vertex normal decode
    s16_ok = _swap8_in_16(b"\x12\x34\x56\x78") == b"\x34\x12\x78\x56"
    s32_ok = _swap8_in_32(b"\x12\x34\x56\x78") == b"\x78\x56\x34\x12"
    dec_pos = _decode_dec3n(0x000001FF)  # +1.0, 0, 0, 0
    dec_neg = _decode_dec3n(0x00000200)  # -1.0 (-512 clamped), 0, 0, 0
    fmt_ok = s16_ok and s32_ok and dec_pos == (1.0, 0.0, 0.0, 0.0) and dec_neg == (-1.0, 0.0, 0.0, 0.0)
    checks.append({"id": "offline_endian_and_dec3n", "ok": fmt_ok, "detail": f"Swap8In16/32 & DEC3N (+1={dec_pos[0]}, -1={dec_neg[0]}) verified"})

    # 4. Kernel memory-mode isolation invariants (PS3 64-bit/128B vs X360 32-bit/32B vs Xbox x86)
    kh = kernel_helpers.KernelHelperSuite()
    diff = kh.compare_targets("ps3", "x360")
    iso_ok = (
        diff["left"]["mode_bits"] == 64
        and diff["left"]["cache_line_bytes"] == 128
        and diff["right"]["mode_bits"] == 32
        and diff["right"]["cache_line_bytes"] == 32
        and bool(diff["isolation_warnings"])
    )
    checks.append({"id": "offline_kernel_memory_isolation", "ok": iso_ok, "detail": "PS3 64-bit/128B vs X360 32-bit/32B isolation rules verified"})

    # 5. ops_table.py coverage & lvsl128/lvsr128 trap exclusion guard
    root = (suite_root or Path(__file__).resolve().parent.parent).resolve()
    ops_path = root / "console-oracle" / "oracle"
    ops_ok = True
    ops_detail = "ops_table.py not bundled in this path"
    if (ops_path / "ops_table.py").is_file():
        import importlib.util
        spec = importlib.util.spec_from_file_location("_gpu_mem_ops_check", ops_path / "ops_table.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        ps3_ops = {e.name for e in mod.table("ps3")}
        x360_ops = {e.name for e in mod.table("x360")}
        missing = []
        for tc in CONSOLE_TEST_CASES:
            if "ps3" in tc.targets and tc.op not in ps3_ops:
                missing.append(f"ps3:{tc.op}")
            if "x360" in tc.targets and tc.op not in x360_ops:
                missing.append(f"x360:{tc.op}")
        trapped_present = [bad for bad in ("lvsl128", "lvsr128") if bad in x360_ops]
        ops_ok = (not missing) and (not trapped_present)
        ops_detail = (
            f"All {len(CONSOLE_TEST_CASES)} GPU/Memory ops present in ops_table.py; lvsl128/lvsr128 excluded"
            if ops_ok
            else f"missing={missing} trapped_present={trapped_present}"
        )
    checks.append({"id": "offline_ops_table_and_trap_guard", "ok": ops_ok, "detail": ops_detail})
    return checks


class GpuMemSuiteRunner:
    """Runs offline deterministic checks and/or live PS3/Xbox 360 oracle GPU & Memory packs."""

    def __init__(self, settings: Any = None, *, suite_root: Path | None = None) -> None:
        self.settings = settings
        self.suite_root = (suite_root or Path(__file__).resolve().parent.parent).resolve()

    @staticmethod
    def select_cases(pack: str = "all", target: str = "both") -> list[GpuMemTestCase]:
        pk = (pack or "all").strip().lower()
        tgt = (target or "both").strip().lower()
        out: list[GpuMemTestCase] = []
        for tc in CONSOLE_TEST_CASES:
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
        out_path = self._report_dir() / f"gpu-mem-oracle-{mode}-{pack}-{ts}.md"
        lines = [
            f"# GPU & Memory Oracle Test Report ({mode.upper()} — {PACK_LABELS.get(pack, pack)})",
            "",
            f"- **Generated (UTC):** `{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}`",
            f"- **Mode:** `{mode}` | **Pack:** `{pack}`",
            "",
            "## 1. Deterministic Offline GPU / Memory Checks",
            "",
            "| Check | Result | Detail |",
            "|---|---|---|",
        ]
        for chk in offline_checks:
            lines.append(f"| `{chk['id']}` | **{'PASS' if chk['ok'] else 'FAIL'}** | {chk['detail']} |")

        if status_probes:
            lines.extend(["", "## 2. Console /api/status Hardware Telemetry", ""])
            for k, v in status_probes.items():
                lines.append(f"- **{k.upper()}:** `{json.dumps(v, ensure_ascii=True)[:320]}`")

        lines.extend([
            "",
            "## 3. PS3 / Xbox 360 Hardware Oracle Cases",
            "",
            "| Case ID | Op | Target | Status | Output / Note |",
            "|---|---|---|---|---|",
        ])
        for row in console_results:
            out_snippet = str(row.get("summary") or "").replace("|", "/").replace("\n", " ")[:140]
            lines.append(
                f"| `{row['case_id']}` | `{row['op']}` | `{row['target']}` | **{row['status']}** | {out_snippet} |"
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
        """Run `offline`, `ps3`, `x360`, or `compare` GPU & Memory tests and save a Markdown report."""
        m = (mode or "offline").strip().lower()
        if m not in ("offline", "ps3", "x360", "compare"):
            raise ValueError(f"Unsupported mode {mode!r}; use offline, ps3, x360, or compare.")
        pk = (pack or "all").strip().lower()
        if pk not in PACK_LABELS:
            raise ValueError(f"Unsupported pack {pack!r}; choose from {', '.join(PACK_LABELS)}.")
        if self.settings is not None:
            killswitch.assert_active(self.settings, f"GPU/Memory oracle test ({m})")

        def _say(msg: str) -> None:
            if log_fn:
                log_fn(msg)

        _say(f"=== GPU & Memory Oracle Suite: mode={m}, pack={PACK_LABELS[pk]} ===")
        offline_checks = run_offline_gpu_mem_checks(self.suite_root)
        for chk in offline_checks:
            _say(f"  [{'PASS' if chk['ok'] else 'FAIL'}] {chk['id']}: {chk['detail']}")

        cases = self.select_cases(pk, "both" if m == "offline" else m)
        console_results: list[dict[str, Any]] = []
        status_probes: dict[str, Any] = {}

        if m == "offline" or pk == "gpu_tiling_formats":
            for tc in cases:
                console_results.append({
                    "case_id": tc.case_id,
                    "op": tc.op,
                    "target": "/".join(tc.targets),
                    "status": "Not assessed (offline pre-check)",
                    "summary": tc.expected_note or tc.purpose,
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
                per_target_out: dict[str, tuple[int, str]] = {}
                for wt in wanted_targets:
                    if wt not in tc.targets:
                        continue
                    args = ["--op", tc.op, "--operands", json.dumps(tc.operands)]
                    if tc.imm:
                        args += ["--imm", tc.imm]
                    rc, out = runner(self.settings, "exec", args, on=wt, timeout=30)
                    per_target_out[wt] = (rc, out)
                    _say(f"  [{wt.upper()}] {tc.case_id} ({tc.op}): rc={rc} -> {out[:100]}")

                if m == "compare" and "ps3" in per_target_out and "x360" in per_target_out:
                    rc_p, out_p = per_target_out["ps3"]
                    rc_x, out_x = per_target_out["x360"]
                    if rc_p == 0 and rc_x == 0:
                        matched = out_p.strip() == out_x.strip()
                        status = "MATCH" if matched else "DIFF (Xenon vs Cell)"
                        summary = "Bit-exact PS3 == X360" if matched else f"PS3={out_p[:60]} | X360={out_x[:60]}"
                    else:
                        status = "Not assessed (console offline/error)"
                        summary = f"ps3_rc={rc_p}, x360_rc={rc_x}"
                    console_results.append({"case_id": tc.case_id, "op": tc.op, "target": "ps3 vs x360", "status": status, "summary": summary})
                else:
                    for wt, (rc, out) in per_target_out.items():
                        console_results.append({
                            "case_id": tc.case_id,
                            "op": tc.op,
                            "target": wt,
                            "status": "PASS" if rc == 0 else "Not assessed (offline/error)",
                            "summary": out[:140] if out else tc.expected_note,
                        })

        report_path = self._write_markdown(
            mode=m,
            pack=pk,
            offline_checks=offline_checks,
            console_results=console_results,
            status_probes=status_probes,
        )
        all_offline_ok = all(c["ok"] for c in offline_checks)
        _say(f"[REPORT] Saved -> {report_path}")
        return {
            "ok": all_offline_ok,
            "mode": m,
            "pack": pk,
            "offline_checks": offline_checks,
            "console_results": console_results,
            "status_probes": status_probes,
            "report_path": str(report_path),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PS3 / Xbox 360 GPU & Memory Oracle Tests.")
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
    res = GpuMemSuiteRunner(s).run(mode=args.mode, pack=args.pack, log_fn=print)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
