"""Versioned Golden Boundary Corpus (spec_reference [Not assessed] vs. physical hardware_capture)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class GoldenVector:
    vector_id: str
    target: str
    op: str
    inputs: dict[str, Any]
    expected: dict[str, Any]
    provenance: str
    notes: str

    def fingerprint(self) -> str:
        blob = json.dumps({"t": self.target, "op": self.op, "in": self.inputs}, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


BUILTIN_SPEC_VECTORS: tuple[GoldenVector, ...] = (
    GoldenVector(
        "gv_x360_addc_32bit_wrap", "x360", "addc",
        {"ra": "0xFFFFFFFF", "rb": "0x00000001"},
        {"rd_u32": "0x00000000", "xer_ca": 1, "cr0_eq": 1},
        "spec_reference (Not assessed)",
        "32-bit Xenon PPC carry wraps at bit 31 -> XER[CA]=1; PS3 64-bit PPU produces 0x0000000100000000 with CA=0!",
    ),
    GoldenVector(
        "gv_ps3_addc_64bit_nowrap", "ps3", "addc",
        {"ra": "0x00000000FFFFFFFF", "rb": "0x0000000000000001"},
        {"rd_u64": "0x0000000100000000", "xer_ca": 0, "cr0_gt": 1},
        "spec_reference (Not assessed)",
        "64-bit Cell PPU carry only triggers on bit 63 overflow; never substitute PS3 for Xbox 360 carry/CR0.",
    ),
    GoldenVector(
        "gv_ps3_spu_subnormal_ftz", "ps3", "spu_fa",
        {"a_u32": "0x00000001", "b_u32": "0x3F800000"},
        {"res_u32": "0x3F800000", "ftz_applied": True},
        "spec_reference (Not assessed)",
        "Cell SPU flushes input subnormals to +0.0 before addition.",
    ),
    GoldenVector(
        "gv_ps3_spu_expff_smax", "ps3", "spu_fm",
        {"a_u32": "0x7F7FFFFF", "b_u32": "0x40000000"},
        {"res_u32": "0x7FFFFFFF", "saturated_smax": True},
        "spec_reference (Not assessed)",
        "Cell SPU has no Inf/NaN; overflow saturates to Smax (0x7FFFFFFF / 0xFFFFFFFF).",
    ),
    GoldenVector(
        "gv_ps2_r5900_overflow_clamp", "ps2", "madd.s",
        {"a_u32": "0x7F7FFFFF", "b_u32": "0x40000000", "acc_u32": "0x00000000"},
        {"res_u32": "0x7F7FFFFF", "clamped_fmax": True},
        "spec_reference (Not assessed)",
        "PS2 MIPS R5900 COP1 has no NaN/Inf and clamps overflow to +/-Fmax (0x7F7FFFFF).",
    ),
    GoldenVector(
        "gv_x86_vs_arm64_f2i_nan", "pc_x86", "cvtss2si",
        {"a": "NaN"},
        {"x86_i32": "0x80000000", "arm64_fcvtzs": "0x00000000"},
        "spec_reference (Not assessed)",
        "Intel/AMD SSE returns 0x80000000 on NaN/overflow; ARM64 FCVTZS returns 0 on NaN and INT_MAX on +overflow.",
    ),
    GoldenVector(
        "gv_sh4_fmac_nonfused", "dreamcast", "fmac",
        {"a": "0x3F800001", "b": "0x3F800001", "c": "0xBF800002"},
        {"fused_differs_from_sh4": True},
        "spec_reference (Not assessed)",
        "Hitachi SH-4 FMAC rounds after multiply before add — host FMA3 breaks bit-exact Dreamcast math.",
    ),
)


class GoldenCorpusStore:
    """Loads built-in spec vectors and optional physical hardware captures from JSON."""

    def __init__(self, store_path: str | Path = "data/golden_corpus.json") -> None:
        self.store_path = Path(store_path)
        self.hardware_vectors: list[GoldenVector] = []
        self._load()

    def _load(self) -> None:
        if self.store_path.is_file():
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            self.hardware_vectors = [GoldenVector(**v) for v in raw]

    def save_hardware_capture(self, vec: GoldenVector) -> None:
        self.hardware_vectors = [v for v in self.hardware_vectors if v.vector_id != vec.vector_id]
        self.hardware_vectors.append(vec)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps([asdict(v) for v in self.hardware_vectors], indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.store_path)

    def query(self, target: str = "", op: str = "") -> list[dict[str, Any]]:
        all_vecs = list(self.hardware_vectors) + list(BUILTIN_SPEC_VECTORS)
        out = []
        for v in all_vecs:
            if target and v.target.lower() != target.lower():
                continue
            if op and op.lower() not in v.op.lower():
                continue
            d = asdict(v)
            d["fingerprint"] = v.fingerprint()
            out.append(d)
        return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Query versioned Golden Boundary Corpus.")
    parser.add_argument("--target", default="")
    parser.add_argument("--op", default="")
    args = parser.parse_args(argv)
    print(json.dumps(GoldenCorpusStore().query(args.target, args.op), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
