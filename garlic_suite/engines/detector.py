"""Cross-platform Game Engine & Middleware Identifier (guides Ghidra, ReXGlue, PS2Recomp, AnyPS5)."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EngineSignature:
    engine_id: str
    display_name: str
    markers: tuple[str, ...]
    decomp_strategy: str
    recommended_tools: tuple[str, ...]


ENGINE_SIGNATURES: tuple[EngineSignature, ...] = (
    EngineSignature(
        "unreal", "Unreal Engine (UE2 / UE3 / UE4 / UE5)",
        ("FNameEntry", "UObject", "GObjects", "UnrealEngine", "UE4Game", "UPackage", "FArchive"),
        "Locate GNames/GObjects tables first; recover UClass/UProperty reflection metadata before lifting gameplay functions.",
        ("Ghidra", "ReXGlue / XenonRecomp (UE3 X360)", "AnyPS5 (UE4/5 PS5)", "FModel / UEViewer"),
    ),
    EngineSignature(
        "unity", "Unity (Mono / IL2CPP)",
        ("il2cpp_init", "global-metadata.dat", "UnityPlayer", "mono_jit_init", "UnityEngine"),
        "If IL2CPP, dump metadata with Il2CppDumper to import full C# class/method names into Ghidra before touching assembly.",
        ("Il2CppDumper", "Ghidra", "Switch2RECOMP", "AnyPS5"),
    ),
    EngineSignature(
        "havok", "Havok Middleware (Physics / Animation / Behavior)",
        ("hkWorld", "hkpRigidBody", "hkBaseObject", "Havok", "hkMemoryRouter", "hkaSkeleton"),
        "Identify Havok SDK version string & vtables early; Havok is heavily SIMD-bound (VMX128/SPU/SSE) — auto-escalate physics math to hardware oracle.",
        ("Ghidra", "XenonRecomp / ReXGlue", "ps3_spu_oracle", "x360 --on x360"),
    ),
    EngineSignature(
        "iw_idtech", "IW Engine / Treyarch / id Tech (Call of Duty / Quake)",
        ("Com_Init", "Dvar_Register", "DB_FindXAssetHeader", "G_InitGame", "FS_FOpenFileRead", "R_Init"),
        "Leverage Dvar/Asset strings & FastFile (.ff) zlib/xmemdecompress headers; ideal fit for ReXGlue + Ghidra string-xref naming.",
        ("Ghidra", "ReXGlue SDK", "XenosCommandConverter", "garlic-queue match_check"),
    ),
    EngineSignature(
        "renderware", "RenderWare (PS2 / OG Xbox / GC)",
        ("RwEngineInit", "RpWorld", "RwTexture", "RtQuat", "RenderWare"),
        "Recover RwEngineInstance globals and PS2 VIF/VU1 atomic pipelines; pair with PS2Recomp ExportPS2Functions.java.",
        ("PS2Recomp", "Ghidra", "PCSX2", "ps2_usb_batch"),
    ),
    EngineSignature(
        "goal_naughty_dog", "GOAL / Naughty Dog Engine (Jak / PS2)",
        ("jak-project", "open-goal", "dgo", "cgo", "art-group"),
        "Follow open-goal/jak-project Lisp-like GOAL custom compiler workflow rather than generic C decompiler assumptions.",
        ("open-goal/jak-project", "PCSX2", "Ghidra"),
    ),
    EngineSignature(
        "cryengine", "CryEngine / Lumberyard",
        ("CrySystem", "ICryPak", "gEnv", "Cry3DEngine", "CryPhysics"),
        "Locate SSystemGlobalEnvironment (`gEnv`) pointer to label all subsystem vtables rapidly.",
        ("Ghidra", "ReXGlue", "AnyPS5"),
    ),
    EngineSignature(
        "mt_re_engine", "Capcom MT Framework / RE Engine",
        ("MtObject", "MtPropertyList", "via.Application", "REEngine"),
        "Extract reflection property lists (`MtPropertyList` / `via::typeinfo`) to auto-name structs in Ghidra.",
        ("Ghidra", "ReXGlue", "AnyPS5", "RPCS3"),
    ),
    EngineSignature(
        "middleware_av", "Common A/V & UI Middleware (Bink / CRIWARE / FMOD / Wwise / Scaleform)",
        ("BinkOpen", "CRIWARE", "ADX", "CPK", "FMOD::System", "AK::SoundEngine", "GFxMovie"),
        "Shim or replace middleware at boundary APIs (Bink/Wwise/FMOD) rather than decompiling codecs instruction-by-instruction.",
        ("ReXGlue HLE hooks", "PS2Recomp HLE hooks", "vgmstream"),
    ),
)


class GameEngineDetector:
    """Scans bytes, string dumps, or files to detect game engines & recommend exact decomp workflows."""

    def scan_bytes(self, blob: bytes) -> list[dict[str, Any]]:
        lower_blob = blob.lower()
        matches: list[dict[str, Any]] = []
        for sig in ENGINE_SIGNATURES:
            found = [m for m in sig.markers if m.encode("ascii", errors="ignore").lower() in lower_blob]
            if found:
                matches.append({
                    "engine_id": sig.engine_id,
                    "display_name": sig.display_name,
                    "matched_markers": found,
                    "confidence": "high" if len(found) >= 2 else "medium",
                    "decomp_strategy": sig.decomp_strategy,
                    "recommended_tools": list(sig.recommended_tools),
                })
        return matches

    def scan_file(self, path: str | Path, *, max_bytes: int = 16 * 1024 * 1024) -> dict[str, Any]:
        p = Path(path)
        if not p.is_file():
            return {"ok": False, "error": f"file_not_found: {p}", "engines": []}
        with p.open("rb") as f:
            data = f.read(max_bytes)
        return {"ok": True, "file": str(p), "bytes_scanned": len(data), "engines": self.scan_bytes(data)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Identify game engines & middleware in binaries.")
    parser.add_argument("file", nargs="?", default="", help="Binary or strings file to scan")
    args = parser.parse_args(argv)
    det = GameEngineDetector()
    if args.file:
        print(json.dumps(det.scan_file(args.file), indent=2))
    else:
        print(json.dumps([asdict(s) for s in ENGINE_SIGNATURES], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
