"""Unit tests for garlic_queue.workflow_hooks and examples/workflow-job.json."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import workflow_hooks  # noqa: E402


class TestWorkflowHooks(unittest.TestCase):
    def test_raw_math_job_passes_through_untouched(self) -> None:
        raw = {
            "id": "raw-math-99",
            "prompt": "ORACLE_EXEC: fmadd f1, f2, f3, f4",
        }
        eff, plan = workflow_hooks.prepare_job(raw)
        self.assertIs(eff, raw)
        self.assertFalse(plan.active)
        self.assertEqual(
            workflow_hooks.finalize_report("0x3ff0000000000000", plan, verified=["ORACLE_EXEC"]),
            "0x3ff0000000000000",
        )

    def test_opt_in_job_sets_defaults_and_guardrails(self) -> None:
        job = {
            "id": "decomp-1",
            "target": "x360",
            "rigor": "standard",
            "prompt": "Check sub_82001000 using vmx128.",
            "keep": ["original signature"],
            "avoid": ["fast-math"],
        }
        eff, plan = workflow_hooks.prepare_job(job)
        self.assertTrue(plan.active)
        self.assertTrue(plan.escalated)
        self.assertEqual(plan.effective_rigor, "full")
        self.assertEqual(eff["tool_profile"], "x360")
        self.assertEqual(eff["oracle_flag"], "--on x360")
        self.assertTrue(eff["cross_check"])
        self.assertTrue(eff["use_hardware_oracle"])
        self.assertIn("Constraints:", eff["prompt"])
        self.assertIn("- Keep: original signature", eff["prompt"])
        self.assertIn("- Avoid: fast-math", eff["prompt"])

    def test_offline_console_stamps_not_assessed_in_report(self) -> None:
        job = {"target": "x360", "rigor": "full", "prompt": "Check carry chain."}
        _, plan = workflow_hooks.prepare_job(job)
        report = workflow_hooks.finalize_report(
            "# Result\nLooks clean.",
            plan,
            console_states={"x360": "offline", "ps3": "online"},
            verified=["match_check"],
        )
        self.assertIn("**Handover Card**", report)
        self.assertIn("- **Verified:** match_check", report)
        self.assertIn("- **Not assessed:** x360 oracle (offline)", report)
        self.assertIn("- **Human check needed:** yes", report)

    def test_x360_substituted_with_ps3_adds_32bit_cr0_warning(self) -> None:
        job = {"target": "x360", "rigor": "full", "prompt": "Check rlwinm. and addc."}
        _, plan = workflow_hooks.prepare_job(job)
        report = workflow_hooks.finalize_report(
            "# Result\nRan on PS3.",
            plan,
            console_states={"x360": "offline", "ps3": "online"},
            executed_on="ps3",
        )
        self.assertIn("ps3 oracle (substitute)", report)
        self.assertIn("x360 oracle (not run)", report)
        self.assertIn("32-bit CR0", report)

    def test_example_workflow_job_json_end_to_end(self) -> None:
        ex_path = ROOT / "examples" / "workflow-job.json"
        job = json.loads(ex_path.read_text(encoding="utf-8"))
        eff, plan = workflow_hooks.prepare_job(job)
        self.assertTrue(plan.active)
        self.assertTrue(plan.escalated)
        self.assertEqual(plan.effective_rigor, "full")
        self.assertIn("vmx128", plan.escalation_reasons)
        self.assertIn("rlwinm./rlwnm.", plan.escalation_reasons)
        report = workflow_hooks.finalize_report(
            "# Review\nAll checks complete.",
            plan,
            console_states={"x360": "online"},
            executed_on="x360",
            verified=["match_check", "cross_check"],
        )
        self.assertIn("- **Verified:** match_check, cross_check, x360 oracle", report)
        self.assertIn("- **Human check needed:** no", report)


if __name__ == "__main__":
    unittest.main()
