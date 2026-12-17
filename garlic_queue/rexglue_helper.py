"""ReXGlue SDK & static recompilation helper (`rexglue_helper`) for `garlic-queue`.

Pure standard-library module (zero personal paths or project names):
1. Checks ReXGlue SDK v0.14+ toolchain expectations (Clang 18+ Linux, Clang 22+ Windows,
   AppleClang 16+ macOS, C++23, 64-bit host architecture, Vulkan vs. D3D12).
2. Summarizes `REX_HOOK`, `REX_HOOK_RAW`, `REX_STUB`, `REX_EXPORT`, and `CallFrame`
   conventions plus retired v0.13+ flat TOML keys (`headless`, `user_language`, `video_driver`).
3. Audits C++ hook snippets without touching or executing binaries.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from typing import Any


@dataclass(frozen=True)
class RexGlueCheckReport:
    """Summary of ReXGlue SDK environment & workspace readiness."""

    sdk_version_expected: str
    cpp_standard: str
    required_64bit: bool
    recommended_graphics_backend: str
    found_files: tuple[str, ...]
    missing_or_notes: tuple[str, ...]
    hook_conventions: tuple[str, ...]


_HOOK_CONVENTIONS: tuple[str, ...] = (
    "REX_HOOK(subroutine, fn): auto-marshals typed C++ parameters through HostToGuestFunction(ctx, base).",
    "REX_HOOK_RAW(name): defines a raw extern 'C' hook with direct PPCContext& ctx and uint8_t* base access.",
    "REX_STUB / REX_STUB_RETURN: logs a warning and optionally sets ctx.r3.u64 for unimplemented stubs.",
    "REX_EXPORT / REX_EXPORT_STUB: hooks/stubs and registers in global PPCFuncRegistrar table for kernel ordinals.",
    "CallFrame: stack-allocated isolated context (NOT zero-initialized); copies r1, r13, and fpscr from parent.",
    "Single rexcore invariant: link rex::runtime rather than duplicating core OBJECT libs.",
)

RETIRED_FLAT_KEYS = frozenset({"headless", "user_language", "video_driver"})


def recommended_backend_for_platform(os_name: str) -> str:
    """Return ReXGlue's default graphics backend recommendation for a host OS."""
    norm = (os_name or "").strip().lower()
    if norm in ("win32", "windows", "nt"):
        return "D3D12 (default on Windows; Vulkan optional)"
    if norm in ("darwin", "macos", "osx"):
        return "Vulkan / MoltenVK (default on non-Windows)"
    return "Vulkan (default on Linux; D3D12 is Windows-only)"


def inspect_rexglue_workspace(
    workspace_dir: Path | str,
    *,
    os_name: str = "linux",
    compiler_name: str = "",
    compiler_major: int | None = None,
    is_64bit: bool = True,
) -> RexGlueCheckReport:
    """Inspect a local directory for ReXGlue CMake/SDK/generated files and toolchain rules."""
    root = Path(workspace_dir)
    candidates = (
        "CMakeLists.txt",
        "rexglue.cmake",
        "cmake/rexglue_helpers.cmake",
        "generated/default/sources.cmake",
        "generated/sources.cmake",
    )
    found: list[str] = []
    notes: list[str] = []

    if root.is_dir():
        for rel in candidates:
            if (root / rel).is_file():
                found.append(rel)
    else:
        notes.append(f"Directory {root} does not exist yet (read-only check).")

    if not is_64bit:
        notes.append("ReXGlue requires a 64-bit host architecture (x86_64 or ARM64).")

    c_norm = (compiler_name or "").strip().lower()
    os_norm = (os_name or "linux").strip().lower()
    if c_norm and compiler_major is not None:
        if "apple" in c_norm or "darwin" in c_norm:
            if compiler_major < 16:
                notes.append(f"AppleClang {compiler_major} found; ReXGlue requires AppleClang 16+ / Xcode 16+ for C++23.")
        elif "clang" in c_norm:
            min_ver = 22 if os_norm in ("win32", "windows", "nt") else 18
            if compiler_major < min_ver:
                notes.append(f"Clang {compiler_major} found; ReXGlue requires Clang {min_ver}+ on {os_norm} for C++23.")
        else:
            notes.append(f"Compiler {compiler_name!r} detected; ReXGlue enforces a Clang toolchain.")

    if not found and root.is_dir():
        notes.append("No ReXGlue CMake/codegen files found yet in this folder; set REXSDK_DIR or run ReXGlue codegen.")

    return RexGlueCheckReport(
        sdk_version_expected="0.14.0",
        cpp_standard="C++23",
        required_64bit=True,
        recommended_graphics_backend=recommended_backend_for_platform(os_name),
        found_files=tuple(found),
        missing_or_notes=tuple(notes),
        hook_conventions=_HOOK_CONVENTIONS,
    )


_FUNC_HOOK_RE = re.compile(r"\bREX_HOOK(?:_RAW)?\s*\(\s*([A-Za-z0-9_]+)\s*\)")


def audit_hook_snippet(cpp_text: str) -> dict[str, Any]:
    """Check a candidate C++ recompilation hook snippet for common ReXGlue pitfalls."""
    hooks = _FUNC_HOOK_RE.findall(cpp_text or "")
    warnings: list[str] = []
    text = cpp_text or ""

    if not hooks:
        warnings.append("No REX_HOOK(...) or REX_HOOK_RAW(...) macro found in snippet.")
    if "CallFrame" in text and "memset" not in text:
        warnings.append("CallFrame is NOT zero-initialized; explicitly initialize any scratch fields needed.")
    if "rexcore" in text and "rex::runtime" in text:
        warnings.append("Avoid linking rexcore OBJECT libs directly alongside rex::runtime (single-rexcore-copy invariant).")
    if re.search(r"\bstd::(?:sin|cos|tan|atan2|exp|log|pow)\b", text):
        warnings.append("Host std:: math may differ from Xbox 360 PPC32 / VMX128 rounding; verify on --on x360.")

    return {
        "hooks_found": hooks,
        "hook_count": len(hooks),
        "warnings": warnings,
        "ok": len(hooks) > 0 and not any("No REX_HOOK" in w for w in warnings),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect ReXGlue SDK readiness and audit hook snippets.")
    parser.add_argument("--dir", default=".")
    parser.add_argument("--os", default="linux")
    parser.add_argument("--compiler", default="")
    parser.add_argument("--compiler-major", type=int, default=None)
    parser.add_argument("--audit-file", default="")
    args = parser.parse_args(argv)
    rep = inspect_rexglue_workspace(
        args.dir,
        os_name=args.os,
        compiler_name=args.compiler,
        compiler_major=args.compiler_major,
    )
    out: dict[str, Any] = {"workspace_report": asdict(rep)}
    if args.audit_file:
        out["snippet_audit"] = audit_hook_snippet(Path(args.audit_file).read_text(encoding="utf-8"))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
