"""Unit tests for garlic_queue.workflow and garlic_queue/data/targets.tsv."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import workflow  # noqa: E402


class TestTargetsRegistry(unittest.TestCase):
    def test_loads_all_three_consoles(self) -> None:
        targets = workflow.load_targets()
        self.assertTrue({"xbox", "x360", "ps3"}.issubset(set(targets.keys())))
        self.assertEqual(set(targets.keys()), {"xbox", "x360", "ps3", "ps4", "pc_x86", "ps2"})
        self.assertEqual(targets["x360"].oracle_flag, "--on x360")
        self.assertEqual(targets["x360"].cr0_width, 32)
        self.assertEqual(targets["ps3"].cr0_width, 64)
        self.assertEqual(targets["xbox"].oracle_console, "none")

    def test_aliases_resolve(self) -> None:
        targets = workflow.load_targets()
        self.assertEqual(workflow.get_target("xbox360", targets=targets).target, "x360")
        self.assertEqual(workflow.get_target("OG_Xbox", targets=targets).target, "xbox")
        self.assertEqual(workflow.get_target("cell", targets=targets).target, "ps3")
        self.assertIsNone(workflow.get_target("unknown_console", targets=targets))


class TestRawMathAndLegacyPassthrough(unittest.TestCase):
    def test_raw_math_job_without_rigor_is_untouched(self) -> None:
        raw_math_job = {
            "id": "raw-math-001",
            "prompt": "ORACLE_EXEC: fmadd f1, f2, f3, f4 with vmx128 and 0x027F x87 cw",
        }
        self.assertTrue(workflow.is_passthrough_job(raw_math_job))

        plan = workflow.resolve_rigor(raw_math_job)
        self.assertFalse(plan.active)
        self.assertFalse(plan.escalated)
        self.assertFalse(plan.use_cross_check)
        self.assertFalse(plan.use_hardware_oracle)

        # Prompt must remain byte-for-byte identical
        self.assertEqual(
            workflow.apply_guardrails(raw_math_job["prompt"], raw_math_job),
            raw_math_job["prompt"],
        )
        # No Handover Card appended to passthrough reports
        self.assertEqual(workflow.build_handover_card(plan, verified=["ORACLE_EXEC"]), "")


class TestRigorAndEscalation(unittest.TestCase):
    def test_rigor_tiers(self) -> None:
        targets = workflow.load_targets()

        p_min = workflow.resolve_rigor({"rigor": "minimal", "prompt": "Rename menu label"}, targets=targets)
        self.assertTrue(p_min.active)
        self.assertEqual(p_min.effective_rigor, "minimal")
        self.assertFalse(p_min.use_helpers)
        self.assertFalse(p_min.use_match_check)

        p_std = workflow.resolve_rigor({"rigor": "standard", "prompt": "Clean up HUD loop"}, targets=targets)
        self.assertEqual(p_std.effective_rigor, "standard")
        self.assertTrue(p_std.use_helpers)
        self.assertTrue(p_std.use_match_check)
        self.assertFalse(p_std.use_cross_check)

        p_full = workflow.resolve_rigor({"rigor": "full", "target": "x360", "prompt": "Check physics"}, targets=targets)
        self.assertEqual(p_full.effective_rigor, "full")
        self.assertTrue(p_full.use_cross_check)
        self.assertTrue(p_full.use_hardware_oracle)

    def test_xbox_full_rigor_disables_unavailable_hardware_oracle(self) -> None:
        targets = workflow.load_targets()
        plan = workflow.resolve_rigor({"rigor": "full", "target": "xbox", "prompt": "Check x87 trig"}, targets=targets)
        self.assertEqual(plan.effective_rigor, "full")
        self.assertTrue(plan.use_cross_check)
        self.assertFalse(plan.use_hardware_oracle)

    def test_auto_escalation_on_math_and_carry_ops(self) -> None:
        targets = workflow.load_targets()
        job = {
            "rigor": "minimal",
            "target": "x360",
            "prompt": "Decompile sub_82001000 using vmx128, rlwinm., and addc carry chain",
        }
        plan = workflow.resolve_rigor(job, targets=targets)
        self.assertTrue(plan.escalated)
        self.assertEqual(plan.effective_rigor, "full")
        self.assertIn("vmx128", plan.escalation_reasons)
        self.assertIn("rlwinm./rlwnm.", plan.escalation_reasons)
        self.assertIn("ppc-carry", plan.escalation_reasons)

    def test_auto_escalate_can_be_disabled(self) -> None:
        job = {"rigor": "minimal", "auto_escalate": False, "prompt": "Check fmadd"}
        plan = workflow.resolve_rigor(job)
        self.assertFalse(plan.escalated)
        self.assertEqual(plan.effective_rigor, "minimal")

    def test_invalid_rigor_raises(self) -> None:
        with self.assertRaises(ValueError):
            workflow.resolve_rigor({"rigor": "ultra"})


class TestGuardrailsAndHandoverCards(unittest.TestCase):
    def test_guardrails_compact_and_capped(self) -> None:
        job = {
            "keep": ["original function signature", "big-endian loads"],
            "avoid": ["host std::sin", "changing struct layout"],
        }
        out = workflow.apply_guardrails("Rewrite sub_82001000.", job)
        self.assertIn("Constraints:", out)
        self.assertIn("- Keep: original function signature; big-endian loads", out)
        self.assertIn("- Avoid: host std::sin; changing struct layout", out)

    def test_offline_console_degrades_to_not_assessed(self) -> None:
        targets = workflow.load_targets()
        status, detail = workflow.assess_oracle_availability(
            targets["x360"],
            console_states={"x360": "offline", "ps3": "online"},
        )
        self.assertEqual(status, "not_assessed")
        self.assertEqual(detail, "x360 oracle (offline)")

    def test_x360_run_on_ps3_emits_32bit_cr0_carry_warning(self) -> None:
        targets = workflow.load_targets()
        status, detail = workflow.assess_oracle_availability(
            targets["x360"],
            console_states={"x360": "offline", "ps3": "online"},
            executed_on="ps3",
        )
        self.assertEqual(status, "partial")
        self.assertIn("32-bit CR0", detail)
        self.assertIn("--on x360", detail)

    def test_handover_card_format(self) -> None:
        targets = workflow.load_targets()
        plan = workflow.resolve_rigor(
            {"rigor": "standard", "target": "x360", "prompt": "Verify vmx128 dot product"},
            targets=targets,
        )
        card = workflow.build_handover_card(
            plan,
            verified=["match_check", "cross_check"],
            not_assessed=["x360 oracle (offline)"],
            notes=[targets["x360"].fallback_warning],
        )
        self.assertIn("**Handover Card**", card)
        self.assertIn("rigor: full | target: x360 | auto-escalated: vmx128", card)
        self.assertIn("- **Verified:** match_check, cross_check", card)
        self.assertIn("- **Broken / Missing:** none", card)
        self.assertIn("- **Not assessed:** x360 oracle (offline)", card)
        self.assertIn("- **Human check needed:** yes —", card)


if __name__ == "__main__":
    unittest.main()
