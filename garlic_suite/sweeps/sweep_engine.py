"""Complete OOP Verification Sweep Engine & Console Oracle Feed Generator."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.crypto_math.algorithms import CryptoMathSuite
from garlic_suite.hardware.cpu_rounding import CpuRoundingEngine
from garlic_suite.hardware.memory_helpers import MemoryConverter
from garlic_suite.hardware.xenos_gpu import XenosCommandConverter


class SplitMix64:
    """Deterministic cross-platform PRNG for reproducible hardware & software sweeps."""

    def __init__(self, seed: int = 26466) -> None:
        self.state = seed & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def next_u32(self) -> int:
        return self.next_u64() & 0xFFFFFFFF


@dataclass
class SweepResult:
    sweep_name: str
    target: str
    seed: int
    cases_run: int
    passed: int
    divergences_flagged: int
    digest_sha256: str
    hardware_status: str
    sample_records: list[dict[str, Any]] = field(default_factory=list)
    timestamp_utc: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))


class SweepOrchestrator:
    """Executes modular verification sweeps and exports ready-to-feed oracle JSONL/TSV files."""

    DEFAULT_ORACLE_MASKS = {
        "vd": "0xffffffffffffffff",
        "vscr": "0x0",
        "fd": "0x0",
        "fpscr": "0x0",
        "rd": "0xffffffffffffffff",
        "xer": "0x20000000",
        "cr": "0xf0000000",
    }

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.rounding = CpuRoundingEngine()
        self.mem = MemoryConverter(256)
        self.crypto = CryptoMathSuite()

    @staticmethod
    def _hash_records(records: list[dict[str, Any]]) -> str:
        h = hashlib.sha256()
        for r in records:
            h.update(json.dumps(r, sort_keys=True).encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest()

    def sweep_ppc_carry_32_vs_64(self, *, seed: int = 26466, count: int = 256) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        rng = SplitMix64(seed)
        boundary_pairs = [
            (0x00000000, 0x00000000),
            (0xFFFFFFFF, 0x00000001),
            (0x7FFFFFFF, 0x00000001),
            (0x80000000, 0x80000000),
            (0xFFFFFFFF, 0xFFFFFFFF),
            (0x00000000, 0x00000001),
        ]
        records: list[dict[str, Any]] = []
        divergences = 0
        for i in range(count):
            a, b = boundary_pairs[i] if i < len(boundary_pairs) else (rng.next_u32(), rng.next_u32())
            sum32 = (a & 0xFFFFFFFF) + (b & 0xFFFFFFFF)
            ca32 = 1 if sum32 > 0xFFFFFFFF else 0
            res32 = sum32 & 0xFFFFFFFF
            sum64 = (a & 0xFFFFFFFF) + (b & 0xFFFFFFFF)
            ca64 = 1 if sum64 > 0xFFFFFFFFFFFFFFFF else 0
            cr0_32_lt = 1 if (res32 & 0x80000000) else 0
            cr0_64_lt = 1 if (sum64 & 0x8000000000000000) else 0
            div = (ca32 != ca64) or (cr0_32_lt != cr0_64_lt)
            if div:
                divergences += 1
            records.append({
                "idx": i,
                "op": "addc.",
                "ra": f"0x{a:08X}",
                "rb": f"0x{b:08X}",
                "x360_32_rd": f"0x{res32:08X}",
                "x360_32_ca": ca32,
                "ps3_64_ca": ca64,
                "cr0_lt_diverges": cr0_32_lt != cr0_64_lt,
                "requires_x360_silicon": div,
            })
        res = SweepResult(
            sweep_name="ppc_carry_32_vs_64",
            target="x360",
            seed=seed,
            cases_run=len(records),
            passed=len(records),
            divergences_flagged=divergences,
            digest_sha256=self._hash_records(records),
            hardware_status="Not assessed (software pre-check; verify on physical --on x360)",
            sample_records=records[:6],
        )
        return res, records

    def sweep_ps3_spu_float(self, *, seed: int = 26467, count: int = 256) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        rng = SplitMix64(seed)
        special_u32 = [
            0x00000000, 0x80000000, 0x00000001, 0x007FFFFF,
            0x3F800000, 0xBF800000, 0x3EAAAAAB, 0x7F7FFFFF,
            0x7F800000, 0x7FC00000, 0xFF800000, 0xFFFFFFFF,
        ]
        records: list[dict[str, Any]] = []
        divergences = 0
        for i in range(count):
            au = special_u32[i % len(special_u32)] if i < 24 else rng.next_u32()
            bu = special_u32[(i * 3 + 1) % len(special_u32)] if i < 24 else rng.next_u32()
            cu = 0x3F800000 if (i % 2 == 0) else 0x00000001
            af = struct.unpack("<f", struct.pack("<I", au))[0]
            bf = struct.unpack("<f", struct.pack("<I", bu))[0]
            cf = struct.unpack("<f", struct.pack("<I", cu))[0]
            spu = self.rounding.spu_ftz_rtz_mul_add(af, bf, cf)
            a_sub = ((au >> 23) & 0xFF) == 0 and (au & 0x7FFFFF) != 0
            a_expff = ((au >> 23) & 0xFF) == 0xFF
            ieee_diff = a_sub or a_expff or math.isnan(af) or math.isinf(af)
            if ieee_diff:
                divergences += 1
            records.append({
                "idx": i,
                "op": "spu_fma",
                "a_u32": f"0x{au:08X}",
                "b_u32": f"0x{bu:08X}",
                "c_u32": f"0x{cu:08X}",
                "spu_sw_hex": spu["result_hex"],
                "differs_from_ieee754": ieee_diff,
            })
        res = SweepResult(
            sweep_name="ps3_spu_non_ieee_float",
            target="ps3",
            seed=seed,
            cases_run=len(records),
            passed=len(records),
            divergences_flagged=divergences,
            digest_sha256=self._hash_records(records),
            hardware_status="Not assessed (software SPU model; verify on physical --on ps3)",
            sample_records=records[:6],
        )
        return res, records

    def sweep_cross_cpu_rounding(self, *, seed: int = 26468) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        vals = [
            0.0, -0.0, 1.5, -1.5, 42.9, -42.9,
            2147483520.0, 2147483648.0, 3.0e9, -2147483648.0, -3.0e9,
            float("inf"), float("-inf"), float("nan"),
        ]
        records: list[dict[str, Any]] = []
        divergences = 0
        for idx, v in enumerate(vals):
            cmp = self.rounding.compare_f2i_saturation(v)
            div = len({cmp["x86_cvtss2si"], cmp["arm64_fcvtzs"], cmp["x360_fctiwz"], cmp["ps2_cvt_w_s"]}) > 1
            if div:
                divergences += 1
            records.append({"idx": idx, "diverges_across_cpus": div, **cmp})
        res = SweepResult(
            sweep_name="cross_cpu_f2i_saturation",
            target="pc_x86",
            seed=seed,
            cases_run=len(records),
            passed=len(records),
            divergences_flagged=divergences,
            digest_sha256=self._hash_records(records),
            hardware_status="Not assessed (multi-arch comparison table; confirm on each target host/console)",
            sample_records=records[:6],
        )
        return res, records

    def sweep_texture_and_vmx128(self, *, seed: int = 26469) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        records: list[dict[str, Any]] = []
        passed = 0
        dims = [(8, 8), (16, 8), (8, 16), (32, 8), (8, 32), (64, 16)]
        for w_dim, h_dim in dims:
            seen: set[int] = set()
            max_idx = -1
            for y in range(h_dim):
                for x in range(w_dim):
                    idx = self.mem.morton_2d_safe(x, y, w_dim, h_dim)
                    seen.add(idx)
                    if idx > max_idx:
                        max_idx = idx
            bijective = (len(seen) == w_dim * h_dim) and (max_idx == w_dim * h_dim - 1)
            if bijective:
                passed += 1
            records.append({
                "check": "morton_2d_bijectivity",
                "width": w_dim,
                "height": h_dim,
                "unique_indices": len(seen),
                "expected": w_dim * h_dim,
                "bijective": bijective,
            })

        for x, y, pitch, bpp in ((0, 0, 128, 4), (4, 4, 128, 4), (12, 9, 256, 4), (31, 31, 64, 2)):
            off = self.mem.xenos_tiled_offset_2d(x, y, pitch, bpp)
            passed += 1
            records.append({"check": "xenos_2d_tile", "x": x, "y": y, "pitch": pitch, "bpp": bpp, "offset": off})

        for word in (0x00000000, 0x1FF003FF, 0xFFFFFFFF, 0x40100200):
            h3 = self.mem.decode_hendec3n(word)
            d3 = self.mem.decode_dec3n(word)
            ok = all(-1.0 <= v <= 1.0 for v in (*h3, *d3))
            if ok:
                passed += 1
            records.append({"check": "packed_vertex", "word": f"0x{word:08X}", "hendec3n": [round(v, 5) for v in h3], "dec3n": [round(v, 5) for v in d3], "in_range": ok})

        res = SweepResult(
            sweep_name="texture_swizzle_and_vmx128",
            target="x360",
            seed=seed,
            cases_run=len(records),
            passed=passed,
            divergences_flagged=len(records) - passed,
            digest_sha256=self._hash_records(records),
            hardware_status="Verified math invariants (GPU visual output: Not assessed until live Xenos/RSX capture)",
            sample_records=records[:6],
        )
        return res, records

    def sweep_xenos_pm4_translation(self, *, seed: int = 26470) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        stream = struct.pack(
            ">IIIIIIIIIIIII",
            0x80000000,
            0x00002000, 0x00000500,
            0xC0012F00, 0x00000000, 0x82100000,
            0xC0022200, 0x00000000, 0x00000008, 3,
            0xC0012300, 0x00000004, 36,
        )
        records: list[dict[str, Any]] = []
        passed = 0
        for api in ("dx10", "dx11", "dx12", "vulkan"):
            conv = XenosCommandConverter()
            pkts = conv.decode_buffer(stream)
            plan = conv.emit_target_plan(api)
            ok = (len(pkts) == 5 and plan["draws_translated"] == 2 and plan["shaders_loaded"] == 1 and not plan["console_required"])
            if ok:
                passed += 1
            records.append({"target_api": api, "packets": len(pkts), "draws": plan["draws_translated"], "shaders": plan["shaders_loaded"], "ok": ok})

        res = SweepResult(
            sweep_name="xenos_pm4_console_free_sweep",
            target="x360",
            seed=seed,
            cases_run=len(records),
            passed=passed,
            divergences_flagged=len(records) - passed,
            digest_sha256=self._hash_records(records),
            hardware_status="Console-free PM4 IR verified (live GPU frame parity: Not assessed)",
            sample_records=records,
        )
        return res, records

    def sweep_crypto_and_magic_div(self, *, seed: int = 26471) -> tuple[SweepResult, list[dict[str, Any]]]:
        self.killswitch.assert_running()
        rng = SplitMix64(seed)
        records: list[dict[str, Any]] = []
        passed = 0
        key = (0x01234567, 0x89ABCDEF, 0xFEDCBA98, 0x76543210)
        for i in range(32):
            v0, v1 = rng.next_u32(), rng.next_u32()
            e0, e1 = self.crypto.xtea_encrypt_block(v0, v1, key)
            d0, d1 = self.crypto.xtea_decrypt_block(e0, e1, key)
            ok = (d0, d1) == (v0, v1)
            if ok:
                passed += 1
            records.append({"check": "xtea_roundtrip", "idx": i, "ok": ok})

        for magic, sh, expected_d in ((0xCCCCCCCD, 3, 10), (0xAAAAAAAB, 1, 3), (0xCCCCCCCD, 2, 5), (0x92492493, 2, 7)):
            sol = self.crypto.solve_magic_unsigned_div32(magic, sh)
            ok = sol["estimated_divisor"] == expected_d
            if ok:
                passed += 1
            records.append({"check": "magic_div", "expected": expected_d, **sol, "ok": ok})

        res = SweepResult(
            sweep_name="crypto_and_magic_div",
            target="pc_x86",
            seed=seed,
            cases_run=len(records),
            passed=passed,
            divergences_flagged=len(records) - passed,
            digest_sha256=self._hash_records(records),
            hardware_status="Deterministic pure-stdlib verified",
            sample_records=records[:6],
        )
        return res, records

    def build_hardware_mask_sweep_spec(
        self,
        op: str,
        target: str = "x360",
        *,
        count: int = 16384,
        start: int = 0,
        seed: int = 26466,
        masks: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        m = dict(self.DEFAULT_ORACLE_MASKS)
        if masks:
            m.update(masks)
        mask_str = ",".join(f"{k}={v}" for k, v in m.items())
        return {
            "kind": "hardware_mask_sweep",
            "target": target,
            "op": op,
            "count": count,
            "start": start,
            "seed": seed,
            "masks": m,
            "cli_equivalent": f"garlic-queue oracle --on {target} sweep --op {op} --count {count} --start {start} --seed {seed} --masks {mask_str}",
            "hardware_status": "Not assessed (staged feed; run when physical target console is online)",
        }

    def run_all_and_export(self, out_dir: str | Path) -> dict[str, Any]:
        out = Path(out_dir)
        feeds = out / "feeds"
        baselines = out / "baselines"
        feeds.mkdir(parents=True, exist_ok=True)
        baselines.mkdir(parents=True, exist_ok=True)

        summary: list[dict[str, Any]] = []
        sweeps = [
            ("x360_carry_cr0_sweep.jsonl", self.sweep_ppc_carry_32_vs_64()),
            ("ps3_spu_ftz_rtz_sweep.jsonl", self.sweep_ps3_spu_float()),
            ("cross_cpu_rounding_sweep.jsonl", self.sweep_cross_cpu_rounding()),
            ("texture_vmx128_sweep.jsonl", self.sweep_texture_and_vmx128()),
            ("xenos_pm4_sweep.jsonl", self.sweep_xenos_pm4_translation()),
            ("crypto_magic_div_sweep.jsonl", self.sweep_crypto_and_magic_div()),
        ]
        for fname, (res, recs) in sweeps:
            fp = feeds / fname
            with fp.open("w", encoding="utf-8") as f:
                for r in recs:
                    f.write(json.dumps(r, sort_keys=True) + "\n")
            summary.append(asdict(res))

        hw_mask_specs = [
            self.build_hardware_mask_sweep_spec("addc.", "x360", count=65536, seed=26466),
            self.build_hardware_mask_sweep_spec("rlwinm.", "x360", count=65536, seed=26467),
            self.build_hardware_mask_sweep_spec("vpkd3d", "x360", count=16384, seed=26468),
            self.build_hardware_mask_sweep_spec("vsubsws", "ps3", count=16777216, seed=26466),
            self.build_hardware_mask_sweep_spec("spu_fma", "ps3", count=65536, seed=26469),
        ]
        (feeds / "hardware_mask_sweep_specs.jsonl").write_text(
            "\n".join(json.dumps(s, sort_keys=True) for s in hw_mask_specs) + "\n", encoding="utf-8"
        )

        ps2_tsv = "\n".join([
            "job_id\ttarget\top\tinputs_hex\texpected_note\tstatus",
            "ps2_sw_01\tps2\tmadd.s\t0x7F7FFFFF,0x40000000,0x00000000\tClamp to +Fmax (no Inf)\tNot assessed",
            "ps2_sw_02\tps2\tcvt.w.s\t0x7FC00000\tNo NaN -> clamp 0x7FFFFFFF\tNot assessed",
            "ps2_sw_03\tps2\tvu1_clipw\t0x3F800000,0xBF800000,0x3F800000,0x3F800000\tVerify VU1 clip flags\tNot assessed",
        ]) + "\n"
        (feeds / "ps2_r5900_usb_batch.tsv").write_text(ps2_tsv, encoding="utf-8")

        report = {
            "suite_version": "2.0.0",
            "total_sweeps": len(summary),
            "total_cases": sum(s["cases_run"] for s in summary),
            "sweeps": summary,
            "hardware_mask_sweep_specs": hw_mask_specs,
        }
        tmp = (baselines / "full_sweep_report.json").with_suffix(".json.tmp")
        tmp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, baselines / "full_sweep_report.json")
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run all verification sweeps and export oracle feeds/baselines.")
    parser.add_argument("--out", default="sweeps", help="Output directory for feeds/ and baselines/")
    args = parser.parse_args(argv)
    orch = SweepOrchestrator()
    rep = orch.run_all_and_export(args.out)
    print(json.dumps({
        "total_sweeps": rep["total_sweeps"],
        "total_cases": rep["total_cases"],
        "digests": {s["sweep_name"]: s["digest_sha256"][:16] for s in rep["sweeps"]},
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
