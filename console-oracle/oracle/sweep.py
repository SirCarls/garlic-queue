"""The sweep generator and hash, bit for bit as the consoles run them (oracle_common.c).

A sweep is described by (op, mode, seed, start, count, field, base operands). The console
returns one hash; this module rebuilds any case's inputs, so a mismatch can be narrowed
down and replayed with /exec-bin, and so your own emulator or recompiler can compute the
same hash for the same sweep (see `sweep_hash` and README.md).

Masks (optional) say which output bits are hashed: each word is ANDed with its mask first, so a
model that keeps only some bits (no FPSCR, CR0 but not the rest of CR, the low word of a result
the ISA defines only there) can still be compared at full speed. Missing masks are all ones,
which hashes exactly like a sweep without masks.
"""
from __future__ import annotations

from ops_table import F32_EDGE, F64_EDGE, INT_EDGE, FPU, GPR, VEC, CR, Op

M64 = (1 << 64) - 1
HASH_INIT = 0x6A09E667F3BCC908
FIELDS = ("vd", "va", "vb", "vc", "fd", "fa", "fb", "fc", "rd", "ra", "rb", "rc")
VKEYS, FKEYS, RKEYS = ("vd", "va", "vb", "vc"), ("fd", "fa", "fb", "fc"), ("rd", "ra", "rb", "rc")
MASK_KEYS = ("vd", "vscr", "fd", "fpscr", "rd", "xer", "cr")   # sent as mask_vd, mask_vscr, ...


def full_masks(masks: dict | None = None) -> dict:
    """Every mask, missing ones all ones; values may be ints or "0x..." strings."""
    out = {k: M64 for k in MASK_KEYS}
    for k, v in (masks or {}).items():
        if k not in out:
            raise ValueError(f"unknown sweep mask {k!r} (masks: {', '.join(MASK_KEYS)})")
        out[k] = (int(v, 0) if isinstance(v, str) else int(v)) & M64
    return out


def mix64(z: int) -> int:
    z &= M64
    z ^= z >> 30
    z = (z * 0xBF58476D1CE4E5B9) & M64
    z ^= z >> 27
    z = (z * 0x94D049BB133111EB) & M64
    z ^= z >> 31
    return z


def rnd(seed: int, i: int, k: int) -> int:
    return mix64(seed + i * 0x9E3779B97F4A7C15 + (k + 1) * 0xD1B54A32D192ED03)


def f32_to_f64_bits(w: int) -> int:
    """Exact float32 -> float64 widening on bit patterns (denormals normalised, NaN payloads kept)."""
    sign = (w >> 31) << 63
    e = (w >> 23) & 0xFF
    m = w & 0x7FFFFF
    if e == 0xFF:
        return sign | (0x7FF << 52) | (m << 29)
    if e == 0:
        if m == 0:
            return sign
        e = 1
        while not m & 0x800000:
            m <<= 1
            e -= 1
        m &= 0x7FFFFF
    return sign | ((e - 127 + 1023) << 52) | (m << 29)


def is_single(op: Op) -> bool:
    return bool(op.cls & FPU) and (op.word >> 26) == 59


def base_state(base: dict | None = None) -> dict:
    s = {k: 0 for k in VKEYS + FKEYS + RKEYS}
    s.update({"fpscr": 0, "vscr": 0x00010000, "xer": 0, "cr": 0})
    for k, v in (base or {}).items():
        if k in s:
            s[k] = int(v, 16) if isinstance(v, str) else int(v)
    s["fpscr"] &= 0xFFFFFF07  # exception-enable bits are always cleared (oracle_common.c)
    return s


def gen_case(op: Op, base: dict, mode: str, seed: int, index: int, field: str | None = None) -> dict:
    """Inputs of sweep case `index` (= start + i). `base` comes from base_state()."""
    s = dict(base)
    if mode == "counter":
        c = index & 0xFFFFFFFF
        f = FIELDS.index(field or "")
        if f < 4:
            v = 0
            for lane in range(4):
                v = (v << 32) | ((c * 4 + lane) & 0xFFFFFFFF)
            s[VKEYS[f]] = v
        elif f < 8:
            s[FKEYS[f - 4]] = f32_to_f64_bits(c)
        else:
            s[RKEYS[f - 8]] = c
        return s
    sel0, sel1 = rnd(seed, index, 0), rnd(seed, index, 17)

    def sel(slot: int) -> int:
        return ((sel0 >> (3 * slot)) if slot < 21 else (sel1 >> (3 * (slot - 21)))) & 7

    if op.cls & VEC:
        words = []
        for slot in range(16):
            r = rnd(seed, index, 1 + slot // 2)
            w = (r & 0xFFFFFFFF) if slot & 1 else (r >> 32)
            if sel(slot) == 0:
                w = F32_EDGE[w % len(F32_EDGE)]
            words.append(w)
        for j, k in enumerate(VKEYS):
            v = 0
            for w in words[j * 4:j * 4 + 4]:
                v = (v << 32) | w
            s[k] = v
    if op.cls & FPU:
        single = is_single(op)
        for j, k in enumerate(FKEYS):
            r = rnd(seed, index, 9 + j)
            if single:
                w = r >> 32
                if sel(16 + j) == 0:
                    w = F32_EDGE[w % len(F32_EDGE)]
                s[k] = f32_to_f64_bits(w)
            else:
                s[k] = F64_EDGE[r % len(F64_EDGE)] if sel(16 + j) == 0 else r
    if op.cls & GPR:
        for j, k in enumerate(RKEYS):
            r = rnd(seed, index, 13 + j)
            s[k] = INT_EDGE[r % len(INT_EDGE)] if sel(20 + j) == 0 else r
    return s


def feed(h: int, w: int) -> int:
    return mix64(h + (w & M64) + 0x9E3779B97F4A7C15)


def hash_case(h: int, out: dict, cls: int, masks: dict | None = None) -> int:
    """Fold one case's outputs (as /exec-bin returns them) into the running hash. `masks` from full_masks();
    a field whose mask is 0 may be missing from `out`."""
    m = masks or _ALL

    def get(k: str) -> int:
        return out[k] if m[k] else 0

    if cls & VEC:
        vd = get("vd")
        h = feed(h, (vd >> 64) & m["vd"])
        h = feed(h, vd & M64 & m["vd"])
        h = feed(h, get("vscr") & 0xFFFFFFFF & m["vscr"])
    if cls & FPU:
        h = feed(h, get("fd") & m["fd"])
        h = feed(h, get("fpscr") & 0xFFFFFFFF & m["fpscr"])
    if cls & GPR:
        h = feed(h, get("rd") & m["rd"])
        h = feed(h, get("xer") & m["xer"])
    if cls & CR:
        h = feed(h, get("cr") & m["cr"])
    return h


_ALL = full_masks()


def sweep_hash(op: Op, outputs, masks: dict | None = None) -> int:
    """The sweep hash of a sequence of output dicts, in case order (for your own model)."""
    m = full_masks(masks)
    h = HASH_INIT
    for out in outputs:
        h = hash_case(h, out, op.cls, m)
    return h
