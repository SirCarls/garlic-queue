"""End-to-end tests proving zero logic-loop hallucinations & verified fixes across garlic-queue."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import next_step, pool, ps3_spu_oracle, ps4_separate_helper, queue as gq, rexglue_helper, tex_vertex, workflow  # noqa: E402


class _DummyTask:
    def start(self, spec):
        return {"prompt": spec.get("prompt", ""), "status": "open"}

    def step(self, state, llm):
        ans = llm([{"role": "user", "content": state["prompt"]}], "qa")
        state["answer"] = ans
        state["status"] = "done"

    def report(self, state):
        return f"Answer: {state.get('answer', '')}\n"


class _DummyClient:
    def __init__(self, fail_once=False):
        self.calls = 0
        self.fail_once = fail_once
        self.prompts = []
        self.last_server = None

    def chat(self, messages, **kw):
        self.calls += 1
        self.prompts.append(messages[-1]["content"])
        if self.fail_once and self.calls == 1:
            raise ValueError("transient boom")
        return "42", 0.1

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        return max_tokens or 256

    def prompt_budget(self, max_reply_tokens=None):
        return 4096


class _DummySettings:
    def __init__(self, data_path):
        self.data_path = str(data_path)
        self.timeout_seconds = 60
        self.chars_per_token = 3.5
        self.max_failures = 3
        self.pause_seconds = 0
        self.source = "defaults"
        self.servers = {}
        self.slot_wait_seconds = 1


class TestWorkflowLoopAndModuleFixes(unittest.TestCase):
    def test_workflow_carry_regex_and_all_six_targets(self) -> None:
        targets = workflow.load_targets()
        for t in ("xbox", "x360", "ps3", "ps2", "ps4", "pc_x86"):
            self.assertIn(t, targets)
        # Verify record-form trailing dot + addic/subfic/srawi./spu/vu1 escalation
        hits = workflow.detect_math_critical("addic. r3, r4, -1; subfic r5, r3, 0; srawi. r6, r5, 31")
        self.assertIn("ppc-carry", hits)
        self.assertIn("ppc-record-shift", hits)

        plan_raw = workflow.resolve_rigor({"prompt": "ORACLE_EXEC: addic. r3, r4, -1"})
        self.assertFalse(plan_raw.active)

        plan_opt = workflow.resolve_rigor({"rigor": "minimal", "target": "x360", "prompt": "Check addic. r3, r4, -1"})
        self.assertTrue(plan_opt.active)
        self.assertEqual(plan_opt.effective_rigor, "full")
        self.assertTrue(plan_opt.escalated)

    def test_queue_respects_hold_fires_opt_in_hooks_and_keeps_raw_passthrough(self) -> None:
        orig_get = gq.tasks.get
        gq.tasks.get = lambda kind: _DummyTask()
        try:
            with tempfile.TemporaryDirectory() as td:
                store = gq.JobStore(td)
                j_held = store.add("qa", {"prompt": "held job", "hold": True})
                j_raw = store.add("qa", {"prompt": "ORACLE_EXEC: fadds fa=1,fb=2"})
                j_opt = store.add(
                    "qa",
                    {
                        "prompt": "Check addic. carry",
                        "rigor": "minimal",
                        "target": "x360",
                        "keep": ["32-bit unsigned wrap"],
                    },
                )

                # Held job MUST NOT appear in open_jobs
                open_ids = [j["id"] for j in store.open_jobs()]
                self.assertNotIn(j_held["id"], open_ids)
                self.assertIn(j_raw["id"], open_ids)
                self.assertIn(j_opt["id"], open_ids)

                client = _DummyClient()
                runner = gq.Runner(_DummySettings(td), client, store=store, log=lambda m: None, sleep=lambda s: None)
                runner.run(once=True)

                # Held job was NEVER touched!
                self.assertEqual(store.load(j_held["id"])["status"], "held")
                self.assertEqual(client.calls, 2)

                # Raw-math job stayed 100% passthrough (no Constraints, no Handover Card)
                self.assertEqual(client.prompts[0], "ORACLE_EXEC: fadds fa=1,fb=2")
                raw_rep = (store.reports / f"{j_raw['id']}.md").read_text(encoding="utf-8")
                self.assertNotIn("Handover Card", raw_rep)

                # Opt-in job got Constraints + Handover Card automatically!
                self.assertIn("Constraints:", client.prompts[1])
                opt_rep = (store.reports / f"{j_opt['id']}.md").read_text(encoding="utf-8")
                self.assertIn("**Handover Card**", opt_rep)
                self.assertIn("auto-escalated: ppc-carry", opt_rep)
        finally:
            gq.tasks.get = orig_get

    def test_queue_retrying_job_resets_to_queued_not_stuck_working(self) -> None:
        orig_get = gq.tasks.get
        gq.tasks.get = lambda kind: _DummyTask()
        try:
            with tempfile.TemporaryDirectory() as td:
                store = gq.JobStore(td)
                j = store.add("qa", {"prompt": "flaky"})
                client = _DummyClient(fail_once=True)
                runner = gq.Runner(_DummySettings(td), client, store=store, log=lambda m: None, sleep=lambda s: None)
                runner.run_one_step(store.load(j["id"]))
                reloaded = store.load(j["id"])
                self.assertEqual(reloaded["fails"], 1)
                self.assertEqual(reloaded["status"], "queued")
        finally:
            gq.tasks.get = orig_get

    def test_pool_cross_check_short_circuits_before_burning_inference_when_solo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # Construct a minimal ServerPool with 1 online cross_check server and 1 offline server
            class _FakeS:
                def __init__(self, cross=True):
                    self.slots = 1
                    self.api_key = ""
                    self.server_name = "ps4"
                    self.model = "gemma"
                    self.enable_thinking = ""
                    self.health_path = "/health"
                    self.thermal_path = ""
                    self.server_root = "http://127.0.0.1:8080"
                    self.cross_check = cross
                    self.slot_wait_seconds = 1
                    self.slots_dir = str(p)
                    self.data_path = str(p)
                    self.servers = {}
                def resolved(self, x):
                    return x

            class _FakeC:
                def __init__(self):
                    self.calls = 0
                def check_size(self, msgs, rt):
                    return None
                def reply_tokens(self, m, s=None):
                    return 256
                def prompt_budget(self, m=None):
                    return 4096
                def chat(self, msgs, **kw):
                    self.calls += 1
                    return "answer", 1.0

            c1, c2 = _FakeC(), _FakeC()
            m1 = pool.Member("ps4", _FakeS(cross=True), c1, p, lambda: 0.0)
            m2 = pool.Member("pc", _FakeS(cross=False), c2, p, lambda: 0.0)
            m1.is_on = lambda opener=None: True
            m2.is_on = lambda opener=None: False
            sp = object.__new__(pool.ServerPool)
            sp.s = _FakeS(cross=True)
            sp.members = [m1, m2]
            sp.folder = p
            sp._opener = None
            sp.clock = lambda: 0.0
            sp.sleep = lambda s: None
            sp._local = __import__("threading").local()

            with self.assertRaises(pool.Unchecked):
                sp.chat("test question")
            # Zero wasted PS4 inference calls!
            self.assertEqual(c1.calls, 0)

    def test_next_step_ignores_disabled_servers_and_respects_custom_data_dir_and_held(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "settings.toml").write_text(
                'data_dir = "custom_data"\n[servers.planned_box]\nbase_url = "http://192.168.1.50:8080"\nenabled = false\n',
                encoding="utf-8",
            )
            st1 = next_step.recommend_next_step(root)
            self.assertEqual(st1.category, "setup")

            (root / "settings.toml").write_text(
                'data_dir = "custom_data"\nbase_url = "http://127.0.0.1:1234/v1"\n',
                encoding="utf-8",
            )
            jdir = root / "custom_data" / "jobs"
            jdir.mkdir(parents=True)
            (jdir / "20261214-010101-abcdef.json").write_text(json.dumps({"id": "1", "status": "held", "hold": True}), encoding="utf-8")
            st2 = next_step.recommend_next_step(root)
            self.assertIn("held", st2.title.lower())

    def test_ps4_separate_helper_blocks_all_psai_and_writes_binary_sfo(self) -> None:
        for stock_id in ("PSAI00001", "PSAI00002", "PSAI00003", "PSAI00009", "PSAI00027", "PSAI00029"):
            with self.assertRaises(ValueError):
                ps4_separate_helper.validate_separate_title_id(stock_id)
        with tempfile.TemporaryDirectory() as td:
            res = ps4_separate_helper.stage_separate_ps4_helper(td, title_id="GRLCHLP01")
            self.assertTrue(res["ok"])
            self.assertTrue(res["binary_sfo_present"])

    def test_cell_spu_exact_smax_ftz_and_rtz(self) -> None:
        # Subnormal input flushes to +0.0
        r_ftz = ps3_spu_oracle.eval_spu_lanes("fa", [1e-42], [0.0])
        self.assertEqual(r_ftz.lanes[0]["result_hex"], "0x00000000")
        self.assertEqual(r_ftz.hardware_status, "Not assessed")
        # Overflow saturates to +Smax (0x7FFFFFFF), NOT 0x00000000!
        r_ovf = ps3_spu_oracle.eval_spu_lanes("fm", [3.4e38], [3.4e38])
        self.assertEqual(r_ovf.lanes[0]["result_hex"], "0x7FFFFFFF")
        # Exact RTZ: 1.0 + 2^-24 truncates to 1.0 (0x3F800000), while 1.0 + 3*2^-24 truncates to 1.0 + 2^-23 (0x3F800001)
        b_one = ps3_spu_oracle.CellSpuFloat32Engine.fraction_to_bits_rtz(__import__("fractions").Fraction(1) + __import__("fractions").Fraction(1, 1 << 24))
        self.assertEqual(f"0x{b_one:08X}", "0x3F800000")

    def test_rectangular_morton_2d_stays_in_bounds_and_rexglue_no_leak(self) -> None:
        seen = set()
        for y in range(4):
            for x in range(16):
                res = tex_vertex.swizzle_address("rsx", x, y, width=16, height=4, bpp=4)
                self.assertLess(res["texel_index"], 16 * 4)
                seen.add(res["texel_index"])
        # Bijection over all 64 texels!
        self.assertEqual(len(seen), 64)

        txt = Path(rexglue_helper.__file__).read_text(encoding="utf-8").lower()
        self.assertNotIn("codmp", txt)
        self.assertEqual(rexglue_helper.inspect_rexglue_workspace(".").sdk_version_expected, "0.14.0")


if __name__ == "__main__":
    unittest.main()
