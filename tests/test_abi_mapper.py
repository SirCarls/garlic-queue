"""Unit tests for garlic_queue.abi_mapper."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import abi_mapper  # noqa: E402


class TestAbiMapper(unittest.TestCase):
    def test_aliases_resolve_to_canonical_targets(self) -> None:
        self.assertEqual(abi_mapper.get_abi("og_xbox").target, "xbox")
        self.assertEqual(abi_mapper.get_abi("xbox360").target, "x360")
        self.assertEqual(abi_mapper.get_abi("cell").target, "ps3")

    def test_ps3_vs_x360_pointer_and_vr_differences(self) -> None:
        x360 = abi_mapper.get_abi("x360")
        ps3 = abi_mapper.get_abi("ps3")
        self.assertEqual(x360.pointer_bytes, 4)
        self.assertEqual(ps3.pointer_bytes, 8)
        self.assertEqual(x360.vr_args[0], "v1")
        self.assertEqual(ps3.vr_args[0], "v2")
        self.assertEqual(ps3.red_zone_bytes, 288)

    def test_map_call_arguments_ppc_and_x86(self) -> None:
        ppc_mapped = abi_mapper.map_call_arguments("x360", ["ptr", "int", "float", "vec"])
        locs = [b["location"] for b in ppc_mapped["bindings"]]
        self.assertEqual(locs, ["r3", "r4", "f1", "v1"])

        x86_thiscall = abi_mapper.map_call_arguments("xbox", ["ptr", "int"], convention="thiscall")
        self.assertEqual(x86_thiscall["registers"], [{"index": 0, "kind": "ptr", "location": "ecx"}])
        self.assertEqual(x86_thiscall["stack_bytes"], 4)

    def test_unknown_target_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            abi_mapper.get_abi("dreamcast")

    def test_x360_mixed_gpr_fpr_vr_mapping(self) -> None:
        m = abi_mapper.map_signature("x360", ["void*", "float", "__vector4", "uint32_t"], return_type="float")
        self.assertEqual(m.target, "x360")
        self.assertEqual(m.pointer_bytes, 4)
        self.assertEqual(m.params[0].location, "r3")
        self.assertEqual(m.params[1].location, "f1")
        self.assertEqual(m.params[2].location, "v1")
        self.assertEqual(m.params[3].location, "r4")
        self.assertEqual(m.return_slot, "f1")

    def test_ps3_64bit_and_vr_starts_at_v2(self) -> None:
        m = abi_mapper.map_signature("ps3", ["const char*", "double", "__vector4"], return_type="uint64_t")
        self.assertEqual(m.target, "ps3")
        self.assertEqual(m.pointer_bytes, 8)
        self.assertEqual(m.params[0].location, "r3")
        self.assertEqual(m.params[1].location, "f1")
        self.assertEqual(m.params[2].location, "v2")
        self.assertEqual(m.return_slot, "r3")

    def test_xbox_thiscall_and_stack_args(self) -> None:
        m = abi_mapper.map_signature("og_xbox", ["float", "int"], return_type="int", has_this_ptr=True)
        self.assertEqual(m.target, "xbox")
        self.assertEqual(m.calling_convention, "thiscall")
        self.assertEqual(m.params[0].location, "ECX")
        self.assertEqual(m.params[1].location, "[ESP+0x4]")

    def test_variadic_emits_varargs_warning(self) -> None:
        m = abi_mapper.map_signature("x360", ["const char*", "int"], is_variadic=True)
        self.assertTrue(any("variadic" in w.lower() or "homing" in w.lower() for w in m.warnings))


if __name__ == "__main__":
    unittest.main()
