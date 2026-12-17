"""Unit tests for garlic_queue.next_step and tools/workflow_regression.py."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import next_step  # noqa: E402
from tools import workflow_regression  # noqa: E402


class TestNextStepAdvisor(unittest.TestCase):
    def test_missing_settings_prompts_connect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            step = next_step.recommend_next_step(td)
            self.assertEqual(step.category, "setup")
            self.assertIn("Find my AI", step.action)

    def test_settings_without_servers_prompts_add_server(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "settings.toml").write_text("# empty config\n", encoding="utf-8")
            step = next_step.recommend_next_step(td)
            self.assertEqual(step.category, "setup")
            self.assertIn("Add an AI server", step.title)

    def test_pending_jobs_prioritized_over_reports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "settings.toml").write_text('[servers.ps4]\nbase_url = "http://192.168.1.50:8080/v1"\n', encoding="utf-8")
            (root / "data" / "jobs").mkdir(parents=True)
            (root / "data" / "jobs" / "j1.json").write_text('{"id": "j1", "status": "pending"}', encoding="utf-8")
            step = next_step.recommend_next_step(root)
            self.assertEqual(step.category, "queue")
            self.assertIn("1 queued job", step.title)

    def test_handover_card_human_check_surfaced(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "settings.toml").write_text('[servers.ps4]\nbase_url = "http://192.168.1.50:8080/v1"\n', encoding="utf-8")
            (root / "data" / "reports").mkdir(parents=True)
            (root / "data" / "reports" / "job1.md").write_text(
                "# Result\n\n---\n**Handover Card** (`rigor: full | target: x360`)\n- **Human check needed:** yes — offline\n",
                encoding="utf-8",
            )
            step = next_step.recommend_next_step(root)
            self.assertEqual(step.category, "review")
            self.assertIn("job1.md", step.action)

    def test_offline_console_surfaces_optional_hint_when_queue_clear(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "settings.toml").write_text('[servers.ps4]\nbase_url = "http://192.168.1.50:8080/v1"\n', encoding="utf-8")
            step = next_step.recommend_next_step(root, console_states={"x360": "offline", "ps3": "online"})
            self.assertEqual(step.category, "console")
            self.assertIn("Xbox 360", step.title)

    def test_all_clear_returns_ready(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "settings.toml").write_text('[servers.ps4]\nbase_url = "http://192.168.1.50:8080/v1"\n', encoding="utf-8")
            step = next_step.recommend_next_step(root, console_states={"x360": "online", "ps3": "online"})
            self.assertEqual(step.category, "ready")


class TestSeededRegressionRunner(unittest.TestCase):
    def test_all_seeded_cases_pass(self) -> None:
        snapshot, failures = workflow_regression.run_seeded_suite()
        self.assertEqual(failures, [])
        self.assertEqual(len(snapshot), 6)
        self.assertTrue(snapshot["raw_math_passthrough"]["prompt_unchanged"])
        self.assertTrue(snapshot["raw_math_passthrough"]["report_unchanged"])

    def test_baseline_diff_detects_drift(self) -> None:
        snapshot, failures = workflow_regression.run_seeded_suite()
        self.assertEqual(failures, [])
        self.assertEqual(workflow_regression.diff_snapshots(snapshot, snapshot), [])

        mutated = json.loads(json.dumps(snapshot))
        mutated["x360_vmx128_offline_degrade"]["effective_rigor"] = "minimal"
        diffs = workflow_regression.diff_snapshots(snapshot, mutated)
        self.assertEqual(len(diffs), 1)
        self.assertIn("x360_vmx128_offline_degrade.effective_rigor", diffs[0])


if __name__ == "__main__":
    unittest.main()
