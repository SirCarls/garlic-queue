"""DX10 / DX11 / DX12 / Vulkan Graphics API Mapping & Porting Helper."""
from __future__ import annotations

import argparse
import json
from typing import Any


FORMAT_MATRIX: dict[str, dict[str, str]] = {
    "A8R8G8B8": {"dx10_11_12": "DXGI_FORMAT_B8G8R8A8_UNORM", "vulkan": "VK_FORMAT_B8G8R8A8_UNORM", "note": "Watch big-endian swap on Xenos/RSX"},
    "D24S8": {"dx10_11_12": "DXGI_FORMAT_D24_UNORM_S8_UINT", "vulkan": "VK_FORMAT_D24_UNORM_S8_UINT", "note": "Fallback to D32_SFLOAT_S8_UINT on AMD Vulkan"},
    "DXT1": {"dx10_11_12": "DXGI_FORMAT_BC1_UNORM", "vulkan": "VK_FORMAT_BC1_RGBA_UNORM_BLOCK", "note": "16-bit endian swap per word on Xbox 360"},
    "DXT5": {"dx10_11_12": "DXGI_FORMAT_BC3_UNORM", "vulkan": "VK_FORMAT_BC3_UNORM_BLOCK", "note": "16-bit endian swap per word on Xbox 360"},
    "FLOAT16_4": {"dx10_11_12": "DXGI_FORMAT_R16G16B16A16_FLOAT", "vulkan": "VK_FORMAT_R16G16B16A16_SFLOAT", "note": "Xenos 7e3 / custom FP10 formats need shader unpack"},
    "R5G6B5": {"dx10_11_12": "DXGI_FORMAT_B5G6R5_UNORM", "vulkan": "VK_FORMAT_R5G6B5_UNORM_PACK16", "note": "Verify RB channel swizzle"},
}

API_TRANSITION_RULES: dict[str, dict[str, Any]] = {
    "vulkan_to_dx12": {
        "pipeline": "VkPipeline + VkRenderPass -> ID3D12PipelineState + D3D12 Render Passes / OMSetRenderTargets",
        "descriptors": "VkDescriptorSetLayout + VkDescriptorPool -> Root Signature + CBV_SRV_UAV / SAMPLER Descriptor Heaps",
        "barriers": "vkCmdPipelineBarrier2 -> ID3D12GraphicsCommandList7::Barrier (Enhanced Barriers) or ResourceBarrier",
        "shaders": "SPIR-V -> SPIRV-Cross / DXC -> DXIL (Shader Model 6.x)",
        "clip_y": "Vulkan Y-down (unless VK_KHR_maintenance1 negative viewport height) vs DX12 Y-up NDC",
    },
    "dx10_11_to_dx12": {
        "pipeline": "Implicit state slots (OM/RS/DSS/BS) -> Immutable PSO cache keyed by state hash",
        "memory": "Driver-managed D3D11_USAGE_DYNAMIC -> Explicit Upload Heap ring buffer + fence tracking",
        "shaders": "DXBC (SM 4.0/5.0) -> Recompile or upgrade via DXC to DXIL (SM 6.0+)",
    },
    "dx10_11_to_vulkan": {
        "pipeline": "Immediate context -> Deferred VkCommandBuffer recording + VkPipelineCache",
        "shaders": "HLSL -> DXC (`-spirv -fvk-use-dx-layout`) -> SPIR-V",
        "depth_range": "Both use [0, 1] depth range; flip viewport height via VK_KHR_maintenance1 to match DX Y-axis",
    },
}


class GraphicsApiBridge:
    def map_format(self, fmt: str) -> dict[str, str]:
        key = fmt.strip().upper()
        if key not in FORMAT_MATRIX:
            raise ValueError(f"Unknown format {fmt!r}. Supported: {sorted(FORMAT_MATRIX)}")
        return {"source": key, **FORMAT_MATRIX[key]}

    def migration_guide(self, path_key: str) -> dict[str, Any]:
        if path_key not in API_TRANSITION_RULES:
            raise ValueError(f"Unknown migration {path_key!r}. Supported: {sorted(API_TRANSITION_RULES)}")
        return {"migration": path_key, **API_TRANSITION_RULES[path_key]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DX10/11/12 & Vulkan format and migration mapper.")
    parser.add_argument("--format", dest="fmt", default="")
    parser.add_argument("--migration", default="")
    args = parser.parse_args(argv)
    bridge = GraphicsApiBridge()
    if args.fmt:
        print(json.dumps(bridge.map_format(args.fmt), indent=2))
    elif args.migration:
        print(json.dumps(bridge.migration_guide(args.migration), indent=2))
    else:
        print(json.dumps({"formats": sorted(FORMAT_MATRIX), "migrations": sorted(API_TRANSITION_RULES)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
