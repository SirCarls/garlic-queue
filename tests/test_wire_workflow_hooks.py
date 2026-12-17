"""Unit tests for tools/wire_workflow_hooks.py."""
from __future__ import annotations

import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import wire_workflow_hooks  # noqa: E402


class TestWireWorkflowHooks(unittest.TestCase):
    def test_dry_run_makes_no_changes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gq = repo / "garlic_queue"
            gq.mkdir()
            (gq / "queue.py").write_text("# queue stub\n", encoding="utf-8")
            (gq / "cli.py").write_text("# cli stub\n", encoding="utf-8")

            lines = wire_workflow_hooks.wire_repo(repo, dry_run=True)
            self.assertEqual(len(lines), 2)
            self.assertTrue(all("[DRY RUN]" in ln for ln in lines))
            self.assertEqual((gq / "queue.py").read_text(encoding="utf-8"), "# queue stub\n")
            self.assertEqual((gq / "cli.py").read_text(encoding="utf-8"), "# cli stub\n")

    def test_wire_and_idempotent_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gq = repo / "garlic_queue"
            gq.mkdir()
            (gq / "queue.py").write_text("# queue stub\n", encoding="utf-8")
            (gq / "cli.py").write_text("# cli stub\n", encoding="utf-8")

            first = wire_workflow_hooks.wire_repo(repo, dry_run=False)
            self.assertTrue(all("[WIRED]" in ln for ln in first))
            self.assertIn("prepare_workflow_job", (gq / "queue.py").read_text(encoding="utf-8"))
            self.assertIn("print_next_step_hint", (gq / "cli.py").read_text(encoding="utf-8"))
            py_compile.compile(str(gq / "queue.py"), doraise=True)
            py_compile.compile(str(gq / "cli.py"), doraise=True)

            second = wire_workflow_hooks.wire_repo(repo, dry_run=False)
            self.assertTrue(all("[OK] Already wired" in ln for ln in second))


if __name__ == "__main__":
    unittest.main()
