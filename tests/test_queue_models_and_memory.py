"""Tests for per-job target model switching, cross-check overrides, workflow conflict checks, and log/UI bounds."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from garlic_queue import config, dashboard_tab, handoff_workflow, pool, queue  # noqa: E402
from garlic_queue.client import LLMError  # noqa: E402


class _FakeClient:
    """In-memory stub for ServerPool / Runner tests."""

    answers: list[tuple[str, str]] = []

    def __init__(self, settings, opener=None):
        self.s = settings
        self.activity = None

    def context_tokens(self):
        return self.s.context_tokens or 8192

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        return max_tokens or self.s.max_reply_tokens

    def prompt_budget(self, max_reply_tokens=None):
        return self.context_tokens() - self.reply_tokens(max_reply_tokens)

    def check_size(self, messages, max_reply_tokens=None):
        return 10

    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        name = self.s.server_name or "main"
        text = "FINAL: 4"
        self.answers.append((name, text))
        return text, 0.2


class TargetSwitchingAndPoolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.s = config.Settings(
            base_url="http://127.0.0.1:8080",
            server_name="PS4",
            base_dir=str(self.root),
            data_dir=str(self.root / "data"),
            servers={
                "laptop": {
                    "base_url": "http://127.0.0.1:8081",
                    "model": "qwen3.5-9b",
                    "cross_check": True,
                    "context_tokens": 16384,
                },
            },
            server_order=["laptop", "main"],
        )
        _FakeClient.answers = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pool_pin_and_crosscheck_override(self) -> None:
        with mock.patch("garlic_queue.pool.Client", _FakeClient):
            p = pool.ServerPool(self.s)
            self.assertTrue(p.has_free_slot_for(100, server="laptop"))
            self.assertTrue(p.has_free_slot_for(100, server="main"))
            self.assertFalse(p.has_free_slot_for(100, server="nonexistent"))

            # Pinning laptop with cross_check=False bypasses config's cross_check=True and does not ask main.
            ans = p.chat("2+2?", server="laptop", cross_check=False)
            self.assertEqual(ans[0], "FINAL: 4")
            self.assertEqual([n for n, _ in _FakeClient.answers], ["laptop"])

            # Pinning laptop with cross_check=True still asks a second pool member to verify.
            _FakeClient.answers.clear()
            ans2 = p.chat("2+2?", server="laptop", cross_check=True)
            self.assertEqual(ans2[0], "FINAL: 4")
            self.assertEqual([n for n, _ in _FakeClient.answers], ["laptop", "PS4"])

            # Unknown server raises LLMError instead of silently routing elsewhere.
            with self.assertRaises(LLMError):
                p.chat("2+2?", server="missing")

    def test_jobstore_target_switch_and_picker(self) -> None:
        store = queue.JobStore(self.s.data_path)
        j1 = store.add("qa", {"prompt": "Question for PS4", "server": "main", "cross_check": False})
        j2 = store.add("qa", {"prompt": "Question for Laptop", "server": "laptop", "cross_check": False})
        self.assertEqual(j1.get("server"), "main")
        self.assertIs(j1.get("cross_check"), False)
        self.assertEqual(j2.get("server"), "laptop")

        # Switch j1 target server to Auto and back to laptop.
        updated = store.set_target(j1["id"], server="laptop")
        self.assertEqual(updated.get("server"), "laptop")
        cleared = store.set_target(j1["id"], server="Auto (priority order)")
        self.assertNotIn("server", cleared)

        class _SelectiveClient:
            def has_free_slot_for(self, est_tokens, server=None):
                return server in (None, "laptop")

        picked = queue.pick_next_for_client([j1, j2], None, _SelectiveClient())
        self.assertEqual(picked["id"], j2["id"])

    def test_runner_passes_server_and_crosscheck_to_pool(self) -> None:
        store = queue.JobStore(self.s.data_path)
        j = store.add("qa", {"prompt": "What is 2+2?", "server": "laptop", "cross_check": False})

        with mock.patch("garlic_queue.pool.Client", _FakeClient):
            p = pool.ServerPool(self.s)
            runner = queue.Runner(self.s, p, store=store, sleep=lambda _s: None)
            runner.run(once=True, idle_seconds=1)
        done_job = store.load(j["id"])
        self.assertEqual(done_job["status"], "done")
        self.assertEqual([n for n, _ in _FakeClient.answers], ["laptop"])

    def test_handoff_propagates_model_and_detects_conflicts(self) -> None:
        ids = handoff_workflow.queue_handoff_jobs(
            self.s,
            [{"prompt": "Analyze func_A"}],
            server="laptop",
            cross_check=False,
            priority=2,
            track="handoff",
        )
        self.assertEqual(len(ids), 1)
        store = queue.JobStore(self.s.data_path)
        job = store.load(ids[0])
        self.assertEqual(job.get("server"), "laptop")
        self.assertEqual(job.get("priority"), 2)
        self.assertEqual(job.get("track"), "handoff")
        self.assertIs(job.get("cross_check"), False)

        # Queue a conflicting job targeting an unknown server + set STOP flag -> conflict detector reports both.
        store.add("qa", {"prompt": "Bad target", "server": "ghost_box"})
        store.stop_file.write_text("stop", encoding="utf-8")
        conflicts = handoff_workflow.detect_workflow_conflicts(self.s)
        self.assertTrue(any("ghost_box" in c for c in conflicts))
        self.assertTrue(any("STOP flag" in c for c in conflicts))

        snap = dashboard_tab.dashboard_snapshot(self.s, check_live=False)
        self.assertIn("servers_list", snap)
        self.assertIn("laptop", snap["servers_list"])
        self.assertTrue(snap["conflicts"])

    def test_workflow_status_probe_is_cached(self) -> None:
        ws = self.root / "ws"
        script = ws / "dev" / "agents" / "ps4-memport" / "memport.sh"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/usr/bin/env bash\necho running pid 123\n", encoding="utf-8")
        s_ws = config.Settings(base_url="http://127.0.0.1:8080", base_dir=str(ws), data_dir=str(self.root / "data"))
        handoff_workflow._STATUS_CACHE.clear()
        with mock.patch("garlic_queue.handoff_workflow.subprocess.run") as run_mock:
            run_mock.return_value = mock.Mock(returncode=0, stdout="running pid 123\n", stderr="")
            first = handoff_workflow.list_workflows(s_ws)
            second = handoff_workflow.list_workflows(s_ws)
            self.assertEqual(run_mock.call_count, 1)
            self.assertEqual(first[0].state, "running")
            self.assertEqual(second[0].state, "running")

    def test_dashboard_snapshot_uses_bounded_zims_and_servers(self) -> None:
        cfg_file = self.root / "cfg.toml"
        cfg_file.write_text('base_url = "http://127.0.0.1:8080"\nserver_order = ["laptop", "main"]\n[servers.laptop]\nbase_url = "http://127.0.0.1:8081"\n', encoding="utf-8")
        snap = dashboard_tab.dashboard_snapshot(self.s, check_live=False)
        self.assertEqual(snap["servers_list"], ["Auto (priority order)", "laptop", "main"])

    def test_all_shipped_extended_modules_load_cleanly(self) -> None:
        from garlic_queue import modules
        text, ok = modules.report(modules=modules.load([modules.BUILTIN, modules.EXTENDED]))
        self.assertTrue(ok, text)
        for name in ("badavatar_usb_mod.py", "custom_model_porter_mod.py", "ps4_model_switch_mod.py",
                     "ps4_wiki_relay_mod.py", "native_oracle_net_mod.py", "ftp_client_mod.py",
                     "app_builder_setup_mod.py"):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
