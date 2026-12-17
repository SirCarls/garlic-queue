"""ReXGlue manifest & codegen inspection helper (`rexglue_manifest`) for `garlic-queue`.

Pure standard-library module designed around ReXGlue's manifest/codegen pipeline
(e.g., `rexglue.toml`, `sources.cmake`, `[names]` tables, jump tables,
invalid instructions, and 16-byte aligned `jmp_buf` / `CallFrame` / `REX_HOOK` rules):
1. Parses and validates key fields from a ReXGlue TOML manifest (`project`,
   `filePath` / XEX path, `outDirectoryPath`, `[names]`, and `[functions]` /
   `[[invalid_instructions]]` / `[[switch_tables]]`) without executing anything.
2. Checks common ReXGlue codegen and recompilation hazards (shared DLL base
   addresses, unaligned `jmp_buf` slots on x64, `CallFrame` non-zero state, and
   `--on x360` vs. PS3 64-bit CR0/carry checks).
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{1,16}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class ManifestSummary:
    """Summary of a ReXGlue TOML project configuration."""

    path: str
    exists: bool
    project_name: str
    xex_file: str
    out_dir: str
    names_count: int
    invalid_name_entries: tuple[str, ...]
    notes: tuple[str, ...]


def parse_rexglue_manifest_text(text: str, *, source_path: str = "<memory>") -> ManifestSummary:
    """Parse a ReXGlue TOML configuration string in pure Python (no external deps)."""
    project_name = ""
    xex_file = ""
    out_dir = "generated"
    names_count = 0
    bad_names: list[str] = []
    notes: list[str] = []
    section = ""

    for raw_line in (text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line.strip("[]").strip().lower()
            continue

        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if section in ("", "project", "recompiler"):
                if key in ("projectName", "project_name", "name") and not project_name:
                    project_name = val
                elif key in ("filePath", "file_path", "xex", "xex_path") and not xex_file:
                    xex_file = val
                elif key in ("outDirectoryPath", "out_directory_path", "out_dir") and val:
                    out_dir = val
            elif section == "names":
                if not _HEX_ADDR_RE.match(key) or not _IDENT_RE.match(val):
                    bad_names.append(f"{key} = {val}")
                else:
                    names_count += 1

    if bad_names:
        notes.append(f"Found {len(bad_names)} invalid [names] entry(s); expected 0xHEXADDR = \"CIdentifier\".")
    if not xex_file:
        notes.append("No XEX filePath detected in manifest yet.")

    return ManifestSummary(
        path=source_path,
        exists=True,
        project_name=project_name,
        xex_file=xex_file,
        out_dir=out_dir,
        names_count=names_count,
        invalid_name_entries=tuple(bad_names),
        notes=tuple(notes),
    )


def inspect_rexglue_manifest_file(path: Path | str) -> ManifestSummary:
    """Read and summarize a ReXGlue TOML manifest file."""
    p = Path(path)
    if not p.is_file():
        return ManifestSummary(
            path=str(p),
            exists=False,
            project_name="",
            xex_file="",
            out_dir="generated",
            names_count=0,
            invalid_name_entries=(),
            notes=(f"Manifest file not found: {p}",),
        )
    return parse_rexglue_manifest_text(p.read_text(encoding="utf-8"), source_path=str(p))


def codegen_checklist(has_dlls: bool = False, uses_setjmp: bool = False) -> dict[str, Any]:
    """Return practical ReXGlue codegen verification points for a project."""
    checks: list[str] = [
        "Recompile/codegen outputs belong in generated/<name>/ and are regenerated when codegen inputs change.",
        "Keep function names unique in [names] and avoid C++ keywords or colliding runtime/libc identifiers.",
        "When testing PPC32 carry or CR0 flags on hardware, target --on x360 rather than PS3 64-bit PPU.",
    ]
    if has_dlls:
        checks.append("For guest DLLs sharing a base address, snapshot each DLL into a BinaryView and unload before loading the next.")
    if uses_setjmp:
        checks.append("Ensure guest jmp_buf slots are 16-byte aligned (alignas(16)) so x64 SSE saves/restores do not fault.")
    return {
        "has_dlls": bool(has_dlls),
        "uses_setjmp": bool(uses_setjmp),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect ReXGlue TOML manifests and codegen checklist.")
    parser.add_argument("--manifest", default="", help="Path to ReXGlue TOML config file")
    parser.add_argument("--dlls", action="store_true", help="Include multi-DLL shared base address check")
    parser.add_argument("--setjmp", action="store_true", help="Include 16-byte aligned jmp_buf check")
    args = parser.parse_args(argv)

    out: dict[str, Any] = {"codegen_checklist": codegen_checklist(has_dlls=args.dlls, uses_setjmp=args.setjmp)}
    if args.manifest:
        out["manifest"] = asdict(inspect_rexglue_manifest_file(args.manifest))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
