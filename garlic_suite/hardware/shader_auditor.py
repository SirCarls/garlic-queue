"""Multi-Console Shader & Graphics Pipeline Auditor (Xenos R500, RSX NV40, NV2A, PS2 VU1, DX12/Vulkan)."""
from __future__ import annotations

import argparse
import json
from typing import Any


class ShaderAuditEngine:
    """Flags console-specific shader hazards before lifting to HLSL (DX11/12) or SPIR-V (Vulkan)."""

    RULES: dict[str, list[tuple[str, str]]] = {
        "xenos_r500": [
            ("vfetch", "Xenos vertex fetch supports endian/signedness format overrides — match DXGI/VkFormat exact unpack."),
            ("tfetch", "Verify unnormalized vs normalized texcoords & 16-bit endian swap on DXT1/DXT5."),
            ("memexport", "Xenos MEMEXPORT writes directly to RAM -> translate to UAV/SSBO with memory barrier."),
            ("alloc", "Track export count (position/interpolators/color) and D3D9 half-pixel center (-0.5, -0.5)."),
        ],
        "rsx_nv40": [
            ("h0", "RSX fp16 half-precision registers (H0..H31) clamp/round differently from host fp32."),
            ("txp", "Projective texture lookup — preserve w-divide precision and NPOT/Morton swizzle."),
        ],
        "ps2_vu1": [
            ("clipw", "VU1 CLIPw updates clipping flags with non-IEEE +/-FLT_MAX clamping."),
            ("xgkick", "XGKICK dispatches GIF packets from VU1 double-buffered memory -> preserve stall sync."),
        ],
        "vulkan_dx12": [
            ("gl_position", "Vulkan NDC Y is inverted vs DX12 (use negative viewport height or flip Y) and clip Z is [0,1]."),
            ("discard", "Check early-Z / depth write side effects when translating discard/clip()."),
        ],
    }

    def audit(self, target: str, source_text: str) -> dict[str, Any]:
        key = target.strip().lower()
        low = (source_text or "").lower()
        findings = []
        for token, advice in self.RULES.get(key, []) + self.RULES["vulkan_dx12"]:
            if token in low:
                findings.append({"marker": token, "advice": advice})
        return {"target": key, "findings_count": len(findings), "findings": findings}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Audit console shader snippets for DX12/Vulkan porting traps.")
    p.add_argument("--target", default="xenos_r500")
    p.add_argument("--snippet", default="vfetch r1, r0; tfetch2D r2, r1; memexport")
    a = p.parse_args()
    print(json.dumps(ShaderAuditEngine().audit(a.target, a.snippet), indent=2))
