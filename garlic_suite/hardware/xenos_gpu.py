"""Console-free Xbox 360 Xenos (R500) PM4 GPU Command Buffer Decoder & DX11/DX12/Vulkan Translator.

Inspired by Xenia / Xenia Canary / ReXGlue / XenosRecomp:
- Parses big-endian PM4 Type-0 (register writes), Type-2 (NOP), and Type-3 (draw/shader/sync) packets.
- Tracks key Xenos registers (RB_SURFACE_INFO, RB_COLOR_INFO, RB_DEPTH_INFO, SQ_PROGRAM_CNTL,
  VGT_PRIMITIVE_TYPE, PA_CL_VPORT_*, PA_SC_WINDOW_SCISSOR_*).
- Converts command streams into neutral IR + DX10/11, DX12, and Vulkan host command blueprints
  WITHOUT requiring a physical Xbox 360 console.
"""
from __future__ import annotations

import argparse
import json
import struct
from dataclasses import dataclass, field, asdict
from typing import Any


PM4_TYPE3_OPCODES: dict[int, str] = {
    0x10: "PM4_NOP",
    0x15: "PM4_RECORD_TIMESTAMP",
    0x22: "PM4_DRAW_INDX",
    0x23: "PM4_DRAW_INDX_2",
    0x26: "PM4_VIZ_QUERY",
    0x27: "PM4_SET_STATE",
    0x2D: "PM4_SET_CONSTANT",
    0x2E: "PM4_LOAD_ALU_CONSTANT",
    0x2F: "PM4_IM_LOAD",
    0x30: "PM4_IM_LOAD_IMMEDIATE",
    0x33: "PM4_INVALIDATE_STATE",
    0x36: "PM4_DRAW_INDX_BIN",
    0x38: "PM4_DRAW_INDX_2_BIN",
    0x3B: "PM4_INDIRECT_BUFFER_PFD",
    0x3C: "PM4_WAIT_REG_MEM",
    0x3D: "PM4_MEM_WRITE",
    0x3F: "PM4_INDIRECT_BUFFER",
    0x43: "PM4_SURFACE_SYNC",
    0x46: "PM4_EVENT_WRITE",
    0x47: "PM4_EVENT_WRITE_SHD",
    0x48: "PM4_ME_INIT",
    0x4B: "PM4_COND_WRITE",
    0x55: "PM4_SET_SHADER_CONSTANTS",
    0x56: "PM4_SET_BIN_MASK_LO",
    0x57: "PM4_SET_BIN_MASK_HI",
    0x5A: "PM4_CONTEXT_UPDATE",
}

XENOS_REGS: dict[int, str] = {
    0x2000: "RB_SURFACE_INFO",
    0x2001: "RB_COLOR_INFO",
    0x2002: "RB_DEPTH_INFO",
    0x2003: "RB_COLOR1_INFO",
    0x2004: "RB_COLOR2_INFO",
    0x2005: "RB_COLOR3_INFO",
    0x200E: "PA_SC_WINDOW_OFFSET",
    0x200F: "PA_SC_WINDOW_SCISSOR_TL",
    0x2010: "PA_SC_WINDOW_SCISSOR_BR",
    0x2100: "PA_CL_VPORT_XSCALE",
    0x2101: "PA_CL_VPORT_XOFFSET",
    0x2102: "PA_CL_VPORT_YSCALE",
    0x2103: "PA_CL_VPORT_YOFFSET",
    0x2104: "PA_CL_VPORT_ZSCALE",
    0x2105: "PA_CL_VPORT_ZOFFSET",
    0x2180: "SQ_PROGRAM_CNTL",
    0x2181: "SQ_CONTEXT_MISC",
    0x2204: "RB_MODECONTROL",
    0x2205: "RB_COLOR_MASK",
    0x2206: "RB_BLENDCONTROL0",
    0x2208: "RB_DEPTHCONTROL",
    0x2308: "VGT_DRAW_INITIATOR",
}

VGT_PRIM_TYPES: dict[int, str] = {
    0x01: "POINTLIST",
    0x02: "LINELIST",
    0x03: "LINESTRIP",
    0x04: "TRIANGLELIST",
    0x05: "TRIANGLEFAN",
    0x06: "TRIANGLESTRIP",
    0x08: "RECTLIST",
    0x0D: "QUADLIST",
}


@dataclass
class DecodedPm4Packet:
    offset_bytes: int
    packet_type: int
    opcode_name: str
    count_dwords: int
    details: dict[str, Any] = field(default_factory=dict)


class XenosCommandConverter:
    """Decodes big-endian Xbox 360 PM4 rings/IBs and emits portable DX11/DX12/Vulkan command plans."""

    def __init__(self) -> None:
        self.registers: dict[int, int] = {}
        self.shader_loads: list[dict[str, Any]] = []
        self.draws: list[dict[str, Any]] = []

    def decode_buffer(self, raw_be: bytes, *, endian: str = "big") -> list[DecodedPm4Packet]:
        if len(raw_be) % 4 != 0:
            raise ValueError(f"PM4 buffer length ({len(raw_be)}) must be a multiple of 4 bytes.")
        fmt = ">I" if endian == "big" else "<I"
        dwords = [struct.unpack_from(fmt, raw_be, i)[0] for i in range(0, len(raw_be), 4)]
        packets: list[DecodedPm4Packet] = []
        idx = 0
        while idx < len(dwords):
            hdr = dwords[idx]
            pkt_type = (hdr >> 30) & 0x3
            off_b = idx * 4

            if pkt_type == 2:
                packets.append(DecodedPm4Packet(off_b, 2, "PM4_TYPE2_NOP", 0))
                idx += 1
                continue

            if pkt_type == 0:
                count = ((hdr >> 16) & 0x3FFF) + 1
                base_reg = hdr & 0x7FFF
                one_reg = bool((hdr >> 15) & 1)
                if idx + 1 + count > len(dwords):
                    raise ValueError(f"Truncated Type-0 PM4 packet at byte {off_b} (needs {count} dwords).")
                writes = []
                for j in range(count):
                    reg = base_reg if one_reg else (base_reg + j)
                    val = dwords[idx + 1 + j]
                    self.registers[reg] = val
                    writes.append({"reg": f"0x{reg:04X}", "name": XENOS_REGS.get(reg, "UNKNOWN"), "val": f"0x{val:08X}"})
                packets.append(DecodedPm4Packet(off_b, 0, "PM4_TYPE0_REG_WRITE", count, {"writes": writes}))
                idx += 1 + count
                continue

            if pkt_type == 3:
                count = ((hdr >> 16) & 0x3FFF) + 1
                opcode = (hdr >> 8) & 0x7F
                op_name = PM4_TYPE3_OPCODES.get(opcode, f"PM4_TYPE3_0x{opcode:02X}")
                if idx + 1 + count > len(dwords):
                    raise ValueError(f"Truncated Type-3 PM4 packet {op_name} at byte {off_b}.")
                body = dwords[idx + 1 : idx + 1 + count]
                details = self._interpret_type3(opcode, op_name, body)
                packets.append(DecodedPm4Packet(off_b, 3, op_name, count, details))
                idx += 1 + count
                continue

            raise ValueError(f"Unsupported PM4 packet type {pkt_type} at byte {off_b} (header 0x{hdr:08X}).")
        return packets

    def _interpret_type3(self, opcode: int, op_name: str, body: list[int]) -> dict[str, Any]:
        if opcode in (0x22, 0x23) and len(body) >= 2:  # DRAW_INDX / DRAW_INDX_2
            initiator = body[1] if opcode == 0x22 else body[0]
            prim = VGT_PRIM_TYPES.get(initiator & 0x3F, f"PRIM_{initiator & 0x3F}")
            num_indices = body[2] if (opcode == 0x22 and len(body) > 2) else (body[1] if len(body) > 1 else 0)
            source_select = (initiator >> 6) & 0x3
            indexed = source_select == 0
            draw_info = {
                "primitive": prim,
                "num_indices": num_indices,
                "indexed": indexed,
                "needs_emulated_topology": prim in ("RECTLIST", "QUADLIST", "TRIANGLEFAN"),
                "edram_surface_info": f"0x{self.registers.get(0x2000, 0):08X}",
            }
            self.draws.append(draw_info)
            return draw_info
        if opcode in (0x2F, 0x30) and len(body) >= 2:  # IM_LOAD / IM_LOAD_IMMEDIATE
            shader_type = "vertex" if (body[0] & 0x3) == 0 else "pixel"
            info = {"shader_type": shader_type, "addr_or_words": f"0x{body[1]:08X}", "dwords": len(body)}
            self.shader_loads.append(info)
            return info
        if opcode == 0x3F and len(body) >= 2:  # INDIRECT_BUFFER
            return {"ib_guest_addr": f"0x{body[0]:08X}", "ib_dwords": body[1] & 0xFFFFF}
        if opcode == 0x2D and len(body) >= 1:  # SET_CONSTANT
            const_type = (body[0] >> 16) & 0xFF
            offset = body[0] & 0xFFFF
            return {"const_type": const_type, "offset": offset, "count_dwords": len(body) - 1}
        return {"raw_dwords": [f"0x{w:08X}" for w in body[:8]]}

    def emit_target_plan(self, target_api: str = "vulkan") -> dict[str, Any]:
        """Translates captured Xenos state + draws into DX10/DX11/DX12/Vulkan host command plans."""
        api = target_api.lower()
        if api not in ("dx10", "dx11", "dx12", "vulkan"):
            raise ValueError("target_api must be one of: dx10, dx11, dx12, vulkan")

        commands: list[dict[str, Any]] = []
        # 1. Half-pixel & clip-space Z rule (Xenos D3D9-derived -> DX10+/Vulkan)
        commands.append({
            "step": "coordinate_transform_guard",
            "api": api,
            "xenos_rule": "Xenos uses D3D9 half-pixel center (-0.5, -0.5) & [0,1] Z; optional inverted Z via PA_CL_VPORT_ZSCALE",
            "host_action": (
                "Apply -0.5/width, +0.5/height vertex shader bias; VK_EXT_depth_clip_zero_one / clip [0,1]"
                if api == "vulkan"
                else "Apply DX10+ pixel-center offset in translated HLSL vertex shader; native [0,1] depth"
            ),
        })

        for i, d in enumerate(self.draws):
            prim = d["primitive"]
            topo_note = (
                "Expand RECTLIST/QUADLIST/TRIANGLEFAN to TRIANGLELIST via index/geometry expansion"
                if d["needs_emulated_topology"]
                else f"Direct {prim} topology"
            )
            if api == "vulkan":
                call = "vkCmdDrawIndexed" if d["indexed"] else "vkCmdDraw"
            elif api == "dx12":
                call = "ID3D12GraphicsCommandList::DrawIndexedInstanced" if d["indexed"] else "ID3D12GraphicsCommandList::DrawInstanced"
            else:
                call = "ID3D11DeviceContext::DrawIndexed" if d["indexed"] else "ID3D11DeviceContext::Draw"
            commands.append({
                "draw_index": i,
                "host_call": call,
                "num_indices": d["num_indices"],
                "topology_translation": topo_note,
                "edram_resolve_note": "Track EDRAM 10 MB tile resolve into host RenderTarget/Texture before sampling",
            })

        return {
            "target_api": api,
            "console_required": False,
            "registers_tracked": len(self.registers),
            "shaders_loaded": len(self.shader_loads),
            "draws_translated": len(self.draws),
            "commands": commands,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Decode Xbox 360 Xenos PM4 commands & translate to DX11/DX12/Vulkan.")
    parser.add_argument("--api", default="dx12", choices=("dx10", "dx11", "dx12", "vulkan"))
    parser.add_argument("--demo", action="store_true", help="Run built-in synthetic PM4 stream demo")
    args = parser.parse_args(argv)
    conv = XenosCommandConverter()
    # Synthetic BE PM4 stream: Type0 write RB_SURFACE_INFO + Type3 DRAW_INDX (RECTLIST, 3 verts)
    demo_stream = struct.pack(">IIIII", 0x00002000, 0x00000500, 0xC0022200, 0x00000000, 0x00000008, ) + struct.pack(">I", 3)
    # Fix exact count for Type-3 DRAW_INDX (count=3 -> field=(3-1)=2 -> 0xC0022200 + 3 body dwords)
    pkts = conv.decode_buffer(demo_stream)
    print(json.dumps({"packets": [asdict(p) for p in pkts], "plan": conv.emit_target_plan(args.api)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
