"""Calling-convention and ABI mapper for Xbox (x86), Xbox 360 (PowerPC 32-bit), and PS3 (PowerPC 64-bit PPU).

Pure standard-library helper for local decompilation and recompilation workflows.
Helps models and tooling map register arguments, return registers, volatile vs.
non-volatile registers, stack alignment, varargs/homing slots, and PS3 64-bit vs.
Xbox 360 32-bit CR0/carry/ABI subtleties without guessing.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Sequence

from . import workflow


@dataclass(frozen=True)
class AbiSpec:
    target: str
    aliases: tuple[str, ...]
    arch: str
    pointer_bytes: int
    endian: str
    gpr_args: tuple[str, ...]
    fpr_args: tuple[str, ...]
    vr_args: tuple[str, ...]
    int_return: tuple[str, ...]
    float_return: tuple[str, ...]
    volatile_gprs: tuple[str, ...]
    nonvolatile_gprs: tuple[str, ...]
    stack_align_bytes: int
    red_zone_bytes: int
    cr0_carry_notes: str
    gotchas: tuple[str, ...]


_ABI_SPECS: tuple[AbiSpec, ...] = (
    AbiSpec(
        target="xbox",
        aliases=("og_xbox", "xbox1", "x86", "x86_32", "win32", "xbox_x86"),
        arch="x86_32_p3",
        pointer_bytes=4,
        endian="little",
        gpr_args=("stack",),
        fpr_args=("x87_st0_top",),
        vr_args=("xmm0..xmm7 (SSE1)",),
        int_return=("eax", "edx (64-bit hi:lo)"),
        float_return=("st0 (x87 top)",),
        volatile_gprs=("eax", "ecx", "edx"),
        nonvolatile_gprs=("ebx", "esi", "edi", "ebp"),
        stack_align_bytes=4,
        red_zone_bytes=0,
        cr0_carry_notes="x87 status/control words (0x027F/0x007F/0x0E7F) and EFLAGS (CF/PF/AF/ZF/SF/OF) govern 32-bit x86/x87 behavior.",
        gotchas=(
            "cdecl is default on x86; caller cleans stack unless __stdcall / __fastcall.",
            "__fastcall uses ecx, edx then stack; __thiscall passes `this` in ecx.",
            "x87 fsin/fcos/fpatan precision/range reduction differs across x87 control words and CPU generations.",
        ),
    ),
    AbiSpec(
        target="x360",
        aliases=("xbox360", "360", "xenon", "ppc32", "xbox360_ppc"),
        arch="ppc32_xenon",
        pointer_bytes=4,
        endian="big",
        gpr_args=("r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10"),
        fpr_args=("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12", "f13"),
        vr_args=("v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12"),
        int_return=("r3", "r4 (64-bit hi:lo)"),
        float_return=("f1", "v1 (vector)"),
        volatile_gprs=("r0", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11", "r12"),
        nonvolatile_gprs=("r14", "r15", "r16", "r17", "r18", "r19", "r20", "r21", "r22", "r23", "r24", "r25", "r26", "r27", "r28", "r29", "r30", "r31"),
        stack_align_bytes=16,
        red_zone_bytes=0,
        cr0_carry_notes="32-bit PowerPC (Xenon): CR0 and XER[CA] carry operate on 32-bit words; big-endian memory layout.",
        gotchas=(
            "VMX128 uses 4x32-bit lanes with big-endian element ordering and vpkd3d/vupkd3d packed formats.",
            "Non-volatile GPRs start at r14; r1 is stack pointer, r2 is SDA/TOC-style base, r13 is TLS/PCR.",
            "Verify 32-bit carry (addc/adde/subfc/subfe) directly on x360 rather than assuming 64-bit PS3 behavior.",
        ),
    ),
    AbiSpec(
        target="ps3",
        aliases=("cell", "cell_ppu", "ppu", "ppc64", "lv2"),
        arch="ppc64_cell_ppu",
        pointer_bytes=8,
        endian="big",
        gpr_args=("r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10"),
        fpr_args=("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12", "f13"),
        vr_args=("v2", "v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12", "v13", "v14", "v15", "v16", "v17", "v18", "v19"),
        int_return=("r3",),
        float_return=("f1", "v2 (vector)"),
        volatile_gprs=("r0", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11", "r12"),
        nonvolatile_gprs=("r14", "r15", "r16", "r17", "r18", "r19", "r20", "r21", "r22", "r23", "r24", "r25", "r26", "r27", "r28", "r29", "r30", "r31"),
        stack_align_bytes=16,
        red_zone_bytes=288,
        cr0_carry_notes="64-bit Cell PPU: CR0 and XER[CA] reflect 64-bit operations; do not treat PS3 carry/CR0 as identical to 32-bit Xbox 360.",
        gotchas=(
            "PS3 PPU uses 64-bit pointers (8 bytes), r2 as TOC pointer, and function descriptors (entry point + TOC).",
            "Cell SPU uses non-IEEE float semantics (flush-to-zero, round-toward-zero, no NaN/Inf) on separate local store.",
            "288-byte red zone below r1 on PPU stack; r13 is thread pointer.",
        ),
    ),
)

_ALIAS_MAP: dict[str, AbiSpec] = {}
for _spec in _ABI_SPECS:
    _ALIAS_MAP[_spec.target.lower()] = _spec
    for _al in _spec.aliases:
        _ALIAS_MAP[_al.lower()] = _spec


def get_abi(target: str) -> AbiSpec:
    """Resolve a target name or alias (e.g., 'xbox', 'x360', 'ps3', 'cell') to an AbiSpec."""
    key = (target or "").strip().lower()
    if key in _ALIAS_MAP:
        return _ALIAS_MAP[key]
    supported = ", ".join(s.target for s in _ABI_SPECS)
    raise ValueError(f"Unknown ABI target {target!r}. Supported targets: {supported}")


def list_abis() -> list[dict[str, Any]]:
    """Return all supported ABI specifications as plain dicts."""
    return [asdict(s) for s in _ABI_SPECS]


def map_call_arguments(
    target: str,
    arg_kinds: list[str],
    *,
    convention: str | None = None,
) -> dict[str, Any]:
    """Map a list of argument kinds ('int', 'ptr', 'float', 'vec') to registers/stack."""
    spec = get_abi(target)
    conv = (convention or "").strip().lower()

    if spec.target == "xbox":
        conv_norm = conv or "cdecl"
        stack_slots: list[dict[str, Any]] = []
        reg_slots: list[dict[str, Any]] = []
        fast_idx = 0
        offset = 0
        for idx, raw_kind in enumerate(arg_kinds):
            k = raw_kind.strip().lower()
            if conv_norm in ("fastcall", "thiscall") and k in ("int", "ptr") and fast_idx < (1 if conv_norm == "thiscall" else 2):
                reg = "ecx" if (conv_norm == "thiscall" and fast_idx == 0) else ("ecx" if fast_idx == 0 else "edx")
                reg_slots.append({"index": idx, "kind": k, "location": reg})
                fast_idx += 1
            else:
                size = 8 if k in ("int64", "double") else 4
                stack_slots.append({"index": idx, "kind": k, "location": f"[esp+{offset}]", "size": size})
                offset += size
        return {
            "target": spec.target,
            "arch": spec.arch,
            "convention": conv_norm,
            "registers": reg_slots,
            "stack": stack_slots,
            "stack_bytes": offset,
        }

    # PowerPC 32-bit (x360) and PowerPC 64-bit (ps3)
    gpr_i = 0
    fpr_i = 0
    vr_i = 0
    stack_i = 0
    bindings: list[dict[str, Any]] = []
    for idx, raw_kind in enumerate(arg_kinds):
        k = raw_kind.strip().lower()
        if k in ("float", "double", "f32", "f64"):
            if fpr_i < len(spec.fpr_args):
                loc = spec.fpr_args[fpr_i]
                fpr_i += 1
            else:
                loc = f"stack_arg[{stack_i}]"
                stack_i += 1
        elif k in ("vec", "vector", "vmx", "vmx128", "v128"):
            if vr_i < len(spec.vr_args):
                loc = spec.vr_args[vr_i]
                vr_i += 1
            else:
                loc = f"stack_arg[{stack_i}]"
                stack_i += 1
        else:
            if gpr_i < len(spec.gpr_args):
                loc = spec.gpr_args[gpr_i]
                gpr_i += 1
            else:
                loc = f"stack_arg[{stack_i}]"
                stack_i += 1
        bindings.append({"index": idx, "kind": k, "location": loc})

    return {
        "target": spec.target,
        "arch": spec.arch,
        "convention": conv or ("sysv_ppc64_ps3" if spec.target == "ps3" else "xenon_ppc32"),
        "bindings": bindings,
        "stack_args": stack_i,
        "cr0_carry_notes": spec.cr0_carry_notes,
    }


@dataclass(frozen=True)
class SignatureAbiSpec:
    """Signature-level calling convention summary for a normalized console target."""

    target: str
    arch: str
    pointer_bytes: int
    endian: str
    gpr_args: tuple[str, ...]
    fpr_args: tuple[str, ...]
    vr_args: tuple[str, ...]
    return_gpr: str
    return_fpr: str
    return_vr: str | None
    stack_arg_start_offset: int
    homing_slots: bool
    varargs_note: str
    carry_cr0_note: str


_SIG_ABI_SPECS: dict[str, SignatureAbiSpec] = {
    "xbox": SignatureAbiSpec(
        target="xbox",
        arch="x86_32_p3",
        pointer_bytes=4,
        endian="little",
        gpr_args=("stack_args",),
        fpr_args=("x87_st0_top_or_stack",),
        vr_args=(),
        return_gpr="EAX",
        return_fpr="ST0 (x87 top)",
        return_vr=None,
        stack_arg_start_offset=4,
        homing_slots=False,
        varargs_note="cdecl caller cleans stack; va_list walks 4-byte aligned stack slots.",
        carry_cr0_note="x86 EFLAGS CF/PF/AF/ZF/SF/OF; native x87 rounding precision (0x027F/0x007F/0x0E7F) matters.",
    ),
    "x360": SignatureAbiSpec(
        target="x360",
        arch="ppc32_xenon",
        pointer_bytes=4,
        endian="big",
        gpr_args=("r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10"),
        fpr_args=("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12", "f13"),
        vr_args=("v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8"),
        return_gpr="r3",
        return_fpr="f1",
        return_vr="v1",
        stack_arg_start_offset=0x30,
        homing_slots=True,
        varargs_note="Variadic / unprototyped calls may home register args into caller stack save/homing area.",
        carry_cr0_note="32-bit Xenon CR0 & XER[CA] carry; verify carry-producing ops (--on x360) rather than 64-bit PPU.",
    ),
    "ps3": SignatureAbiSpec(
        target="ps3",
        arch="ppc64_cell_ppu",
        pointer_bytes=8,
        endian="big",
        gpr_args=("r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10"),
        fpr_args=("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12", "f13"),
        vr_args=("v2", "v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12", "v13"),
        return_gpr="r3",
        return_fpr="f1",
        return_vr="v2",
        stack_arg_start_offset=0x70,
        homing_slots=True,
        varargs_note="64-bit ELF ABI: varargs often spill GPRs r3..r10 and FPRs f1..f13 to stack parameter/save area.",
        carry_cr0_note="64-bit Cell PPU CR0/XER[CA]; SPU single-precision flushes denormals to zero without NaN/Inf.",
    ),
}

_FLOAT_RE = re.compile(r"\b(?:float|double|f32|f64|vec_float)\b", re.IGNORECASE)
_VEC_RE = re.compile(r"\b(?:__vector4|vector\s+float|vector\s+unsigned|vmx128|v128|simde?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class MappedParam:
    """Single mapped parameter location."""

    index: int
    raw_type: str
    kind: str  # "gpr", "fpr", "vr", or "stack"
    location: str
    notes: str = ""


@dataclass(frozen=True)
class AbiMapping:
    """Mapped parameters and return slot for a target and signature."""

    target: str
    calling_convention: str
    pointer_bytes: int
    params: tuple[MappedParam, ...]
    return_slot: str
    warnings: tuple[str, ...]


def get_abi_spec(target: str) -> SignatureAbiSpec:
    """Return the `SignatureAbiSpec` for `target` (accepts aliases via `workflow.normalize_target_name`)."""
    norm = workflow.normalize_target_name(target)
    if not norm or norm not in _SIG_ABI_SPECS:
        raise ValueError(f"Unsupported ABI target {target!r}; expected one of: {', '.join(sorted(_SIG_ABI_SPECS))}")
    return _SIG_ABI_SPECS[norm]


def _classify_param(raw_type: str) -> str:
    cleaned = " ".join(raw_type.strip().split())
    if _VEC_RE.search(cleaned):
        return "vr"
    if "*" in cleaned or "&" in cleaned:
        return "gpr"
    if _FLOAT_RE.search(cleaned):
        return "fpr"
    return "gpr"


def map_signature(
    target: str,
    param_types: Sequence[str],
    *,
    return_type: str = "int",
    convention: str | None = None,
    is_variadic: bool = False,
    has_this_ptr: bool = False,
) -> AbiMapping:
    """Map a list of C/C++ parameter types onto registers/stack for `target`."""
    spec = get_abi_spec(target)
    eff_types = list(param_types)
    if has_this_ptr and spec.target != "xbox":
        eff_types = ["void*"] + eff_types

    warnings: list[str] = []
    if is_variadic:
        warnings.append(spec.varargs_note)
    if spec.target in ("x360", "ps3"):
        warnings.append(spec.carry_cr0_note)

    conv = convention
    if not conv:
        if spec.target == "xbox":
            conv = "thiscall" if has_this_ptr else "cdecl"
        elif spec.target == "x360":
            conv = "x360_ppc32"
        else:
            conv = "ps3_ppc64_svr4"

    gpr_idx = 0
    fpr_idx = 0
    vr_idx = 0
    stack_slot = 0
    mapped: list[MappedParam] = []

    for idx, raw_t in enumerate(eff_types):
        t_clean = " ".join(str(raw_t).strip().split()) or "uint32_t"
        kind = _classify_param(t_clean)

        if spec.target == "xbox":
            if has_this_ptr and idx == 0:
                reg = "ECX" if convention in (None, "thiscall") else "stack[+4]"
                mapped.append(MappedParam(idx, t_clean, "gpr" if reg == "ECX" else "stack", reg, "this pointer"))
                continue
            offset = spec.stack_arg_start_offset + stack_slot * 4
            stack_slot += 1
            mapped.append(MappedParam(idx, t_clean, "stack", f"[ESP+0x{offset:X}]", "x86 stack arg"))
            continue

        if kind == "vr":
            if vr_idx < len(spec.vr_args):
                reg = spec.vr_args[vr_idx]
                vr_idx += 1
                mapped.append(MappedParam(idx, t_clean, "vr", reg))
            else:
                off = spec.stack_arg_start_offset + stack_slot * 16
                stack_slot += 1
                mapped.append(MappedParam(idx, t_clean, "stack", f"[SP+0x{off:X}]", "VR overflow to stack"))
        elif kind == "fpr":
            if fpr_idx < len(spec.fpr_args):
                reg = spec.fpr_args[fpr_idx]
                fpr_idx += 1
                note = "spills to GPR/stack if variadic" if is_variadic else ""
                mapped.append(MappedParam(idx, t_clean, "fpr", reg, note))
            else:
                off = spec.stack_arg_start_offset + stack_slot * spec.pointer_bytes
                stack_slot += 1
                mapped.append(MappedParam(idx, t_clean, "stack", f"[SP+0x{off:X}]", "FPR overflow to stack"))
        else:
            if gpr_idx < len(spec.gpr_args):
                reg = spec.gpr_args[gpr_idx]
                gpr_idx += 1
                note = "homing slot available" if spec.homing_slots else ""
                mapped.append(MappedParam(idx, t_clean, "gpr", reg, note))
            else:
                off = spec.stack_arg_start_offset + stack_slot * spec.pointer_bytes
                stack_slot += 1
                mapped.append(MappedParam(idx, t_clean, "stack", f"[SP+0x{off:X}]", "GPR overflow to stack"))

    ret_kind = _classify_param(return_type)
    if ret_kind == "vr" and spec.return_vr:
        ret_slot = spec.return_vr
    elif ret_kind == "fpr":
        ret_slot = spec.return_fpr
    else:
        ret_slot = spec.return_gpr

    return AbiMapping(
        target=spec.target,
        calling_convention=conv,
        pointer_bytes=spec.pointer_bytes,
        params=tuple(mapped),
        return_slot=ret_slot,
        warnings=tuple(warnings),
    )


def format_mapping_compact(mapping: AbiMapping) -> str:
    """Format an `AbiMapping` into a compact text block for small LLM context."""
    lines = [
        f"ABI [{mapping.target}] conv={mapping.calling_convention} ptr={mapping.pointer_bytes}B ret={mapping.return_slot}"
    ]
    for p in mapping.params:
        extra = f" ({p.notes})" if p.notes else ""
        lines.append(f"  arg{p.index} [{p.raw_type}] -> {p.location}{extra}")
    for w in mapping.warnings:
        lines.append(f"  note: {w}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect Xbox / Xbox 360 / PS3 ABI calling conventions.")
    parser.add_argument("target", nargs="?", default="x360", help="Target console or alias (xbox, x360, ps3)")
    parser.add_argument("--target", dest="target_opt", default=None, help="Target console override")
    parser.add_argument("--args", default="", help="Comma-separated arg kinds (e.g. ptr,int,float,vec)")
    parser.add_argument("--params", nargs="*", default=None, help="C/C++ parameter types in order")
    parser.add_argument("--ret", default="int", help="Return type when using --params (default: int)")
    parser.add_argument("--convention", default=None, help="Optional convention override")
    parser.add_argument("--variadic", action="store_true", help="Mark signature as variadic (...)")
    parser.add_argument("--this-ptr", action="store_true", help="Include C++ this pointer")
    parser.add_argument("--list", action="store_true", help="List all supported targets")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.list:
        print(json.dumps(list_abis(), indent=2))
        return 0

    chosen = args.target_opt or args.target
    if args.params is not None:
        mapping = map_signature(
            chosen,
            args.params,
            return_type=args.ret,
            convention=args.convention,
            is_variadic=args.variadic,
            has_this_ptr=args.this_ptr,
        )
        print(json.dumps(asdict(mapping), indent=2) if args.json else format_mapping_compact(mapping))
        return 0

    spec = get_abi(chosen)
    payload: dict[str, Any] = {"abi": asdict(spec)}
    if args.args.strip():
        kinds = [x.strip() for x in args.args.split(",") if x.strip()]
        payload["mapped_args"] = map_call_arguments(chosen, kinds, convention=args.convention)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
