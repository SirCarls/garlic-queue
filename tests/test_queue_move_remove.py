"""Tests for JobStore.move / JobStore.remove and GUI jobs_snapshot ordering."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from garlic_queue import gui, queue as job_queue  # noqa: E402
from garlic_queue.config import Settings  # noqa: E402


class QueueMoveRemoveTests(unittest.TestCase):
    def test_move_up_down_top_bottom_and_pick_next(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            store = job_queue.JobStore(s.data_path)
            j1 = store.add("qa", {"prompt": "one", "name": "job1"})
            j2 = store.add("qa", {"prompt": "two", "name": "job2"})
            j3 = store.add("qa", {"prompt": "three", "name": "job3"})

            # Move j3 up once -> [j1, j3, j2]
            store.move(j3["id"], -1)
            snap = gui.jobs_snapshot(s)
            ids = [row[0] for row in snap["jobs"]]
            self.assertEqual(ids, [j1["id"], j3["id"], j2["id"]])
            self.assertEqual(job_queue.pick_next(store.open_jobs())["id"], j1["id"])

            # Move j3 to top -> [j3, j1, j2]
            store.prioritize(j3["id"])
            snap = gui.jobs_snapshot(s)
            self.assertEqual([row[0] for row in snap["jobs"]], [j3["id"], j1["id"], j2["id"]])
            self.assertEqual(job_queue.pick_next(store.open_jobs())["id"], j3["id"])

            # Move j3 down once -> [j1, j3, j2]
            store.move(j3["id"], 1)
            snap = gui.jobs_snapshot(s)
            self.assertEqual([row[0] for row in snap["jobs"]], [j1["id"], j3["id"], j2["id"]])

            # Move j1 to bottom -> [j3, j2, j1]
            store.move(j1["id"], "bottom")
            snap = gui.jobs_snapshot(s)
            self.assertEqual([row[0] for row in snap["jobs"]], [j3["id"], j2["id"], j1["id"]])

    def test_remove_deletes_job_and_refuses_answering(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            store = job_queue.JobStore(s.data_path)
            j1 = store.add("qa", {"prompt": "one", "name": "job1"})
            j2 = store.add("qa", {"prompt": "two", "name": "job2"})

            # Remove queued job j1
            store.remove(j1["id"])
            self.assertFalse(store.path_of(j1["id"]).exists())
            snap = gui.jobs_snapshot(s)
            self.assertEqual([row[0] for row in snap["jobs"]], [j2["id"]])

            # Answering job cannot be removed directly
            loaded = store.load(j2["id"])
            loaded["status"] = "answering"
            store.save(loaded)
            with self.assertRaises(ValueError):
                store.remove(j2["id"])

    def test_cod3_oracle_task_runs_in_job_queue_without_llm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            store = job_queue.JobStore(s.data_path)
            j = store.add(
                "cod3_oracle",
                {"name": "CoD3 Offline", "suite": "cod3", "mode": "offline", "pack": "cod3_32bit_cr_carry"},
            )
            runner = job_queue.Runner(s, client=object(), store=store, log=lambda _m: None)
            runner.run(once=True)
            done = store.load(j["id"])
            self.assertEqual(done["status"], "done")
            self.assertTrue(done["state"]["ok"])
            txt = gui.job_result_text(store, j["id"])
            self.assertIn("CoD3 Hardware Oracle Report", txt)

    def test_ps3_and_x360_run_in_parallel_without_same_console_collision(self) -> None:
        import threading
        import time
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            store = job_queue.JobStore(s.data_path)
            j_x1 = store.add("cod3_oracle", {"name": "X360-1", "suite": "cod3", "mode": "x360"})
            j_p1 = store.add("cod3_oracle", {"name": "PS3-1", "suite": "cod3", "mode": "ps3"})
            j_x2 = store.add("cod3_oracle", {"name": "X360-2", "suite": "cod3", "mode": "x360"})

            lock = threading.Lock()
            active: dict[str, int] = {"ps3": 0, "x360": 0}
            max_parallel_total = 0
            x360_overlap = False

            def fake_step(self_task, state, _llm):
                nonlocal max_parallel_total, x360_overlap
                mode = state["mode"]
                with lock:
                    active[mode] += 1
                    if active["x360"] > 1:
                        x360_overlap = True
                    max_parallel_total = max(max_parallel_total, active["ps3"] + active["x360"])
                time.sleep(0.08)
                with lock:
                    active[mode] -= 1
                state["status"] = "done"

            with mock.patch("garlic_queue.tasks.cod3_oracle.Cod3OracleTask.step", fake_step):
                runner = job_queue.Runner(s, client=object(), store=store, log=lambda _m: None)
                runner.run(once=True)

            self.assertFalse(x360_overlap, "Two x360 jobs collided!")
            self.assertGreaterEqual(max_parallel_total, 2, "PS3 and X360 should run in parallel!")
            for j in (j_x1, j_p1, j_x2):
                self.assertEqual(store.load(j["id"])["status"], "done")

    def test_window_runner_start_clears_stop_file(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            store = job_queue.JobStore(s.data_path)
            store.stop_file.parent.mkdir(parents=True, exist_ok=True)
            store.stop_file.write_text("stop\n", encoding="utf-8")
            self.assertTrue(store.stop_file.exists())

            wr = gui.WindowRunner(lambda: s, lambda _m: None)
            with mock.patch("garlic_queue.gui.threading.Thread") as m_thread:
                started = wr.start()
                self.assertTrue(started)
                self.assertFalse(store.stop_file.exists(), "WindowRunner.start() must clear data/STOP")
                m_thread.assert_called_once()

    def test_start_all_pending_and_rerun_workflow(self) -> None:
        import json
        from garlic_queue import handoff_workflow

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_file = root / "calls.log"
            script = root / "wf.sh"
            script.write_text(
                f"#!/usr/bin/env bash\necho \"$1\" >> {str(log_file)!r}\nexit 0\n",
                encoding="utf-8",
            )
            script.chmod(0o755)
            wf_dir = root / "wf_state"
            wf_dir.mkdir()
            status_f = wf_dir / "status.json"
            done_f = wf_dir / "done.json"

            s = Settings(
                data_dir=str(root / "data"),
                auto_jobs=[
                    {
                        "id": "wf_pending",
                        "label": "Pending WF",
                        "script": str(script),
                        "status_file": str(status_f),
                    }
                ],
            )
            # Pending workflow -> start_all_pending starts it
            msg = handoff_workflow.start_all_pending(s)
            self.assertIn("Started 1 pending workflow", msg)
            self.assertIn("start", log_file.read_text(encoding="utf-8"))

            # Mark completed via done.json -> start_all_pending skips it
            done_f.write_text(json.dumps({"ok": True}), encoding="utf-8")
            status_f.write_text(json.dumps({"state": "done"}), encoding="utf-8")
            log_file.write_text("", encoding="utf-8")
            msg2 = handoff_workflow.start_all_pending(s)
            self.assertEqual(msg2, "No pending workflows to start.")
            self.assertNotIn("start", log_file.read_text(encoding="utf-8"))

            # rerun_workflow removes done.json, invokes `again` and `start`
            msg3 = handoff_workflow.rerun_workflow(s, "wf_pending")
            self.assertIn("Started Pending WF", msg3)
            self.assertFalse(done_f.exists())
            calls = log_file.read_text(encoding="utf-8").splitlines()
            self.assertIn("again", calls)
            self.assertIn("start", calls)


if __name__ == "__main__":
    unittest.main()
