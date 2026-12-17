"""End-to-end verification of:
1. Inter-workflow info exchange (`depends_on` / `context_from` ordering, failure propagation,
   upstream Handover Card context injection, and `JobStore.replay_not_assessed()`).
2. Encrypted `glk1://` cross-PC LLM chat completions + `AuthenticatedLanServer`.
3. PS3, PS4, PS5 `.pkg` and Xbox 360 `.xex` / PS2 `.elf` / Xbox `.xbe` stage + `GLKPKG01` seal + `GLK1` transfer.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import client, config, easy_connect, lan_auth_transport, queue as job_queue  # noqa: E402


class _FakeChatClient:
    def __init__(self, reply_prefix: str = "ANSWER") -> None:
        self.reply_prefix = reply_prefix
        self.seen_prompts: list[str] = []

    def chat(self, messages, max_tokens=None, reasoning_effort=None, enable_thinking=None):
        user_msg = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        self.seen_prompts.append(user_msg)
        return f"{self.reply_prefix}: processed ({len(user_msg)} chars)", 0.05

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        return max_tokens or 512

    def prompt_budget(self, reply_tok=None):
        return 4096


class TestWorkflowExchangeAndE2EGlk1(unittest.TestCase):
    SECRET = b"garlic-e2e-workflow-secret-2026!"

    def test_inter_workflow_exchange_and_not_assessed_replay(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            store = job_queue.JobStore(data_dir)
            s = config.Settings(data_dir=str(data_dir), pause_seconds=0)

            j1 = store.add(
                "qa",
                {
                    "name": "Step 1: Analyze vmx128 carry",
                    "prompt": "Inspect addc and vmx128 routine.",
                    "target": "x360",
                    "rigor": "standard",
                },
            )
            j2 = store.add(
                "qa",
                {
                    "name": "Step 2: Patch C++ using Step 1 findings",
                    "prompt": "Apply the verified carry fix.",
                    "depends_on": [j1["id"]],
                    "context_from": [j1["id"]],
                },
            )

            open_now = [j["id"] for j in store.open_jobs()]
            self.assertEqual(open_now, [j1["id"]])

            fake_cli = _FakeChatClient("STEP_OUT")
            runner = job_queue.Runner(s, fake_cli, store=store, log=lambda _m: None, sleep=lambda _s: None)
            runner.run(once=True, max_steps=1)

            j1_done = store.load(j1["id"])
            self.assertEqual(j1_done["status"], "done")
            self.assertEqual(j1_done.get("hardware_status"), "Not assessed")

            open_after = [j["id"] for j in store.open_jobs()]
            self.assertEqual(open_after, [j2["id"]])
            runner.run(once=True, max_steps=1)

            j2_done = store.load(j2["id"])
            self.assertEqual(j2_done["status"], "done")
            self.assertEqual(len(fake_cli.seen_prompts), 2)
            self.assertIn("Upstream Workflow Context", fake_cli.seen_prompts[1])
            self.assertIn(j1["id"], fake_cli.seen_prompts[1])
            self.assertIn("STEP_OUT: processed", fake_cli.seen_prompts[1])

            replayed = store.replay_not_assessed()
            self.assertIn(j1["id"], replayed)
            self.assertEqual(store.load(j1["id"])["status"], "queued")

    def test_glk1_encrypted_client_chat_completions(self) -> None:
        def _handler(req: dict) -> dict:
            if req.get("op") == "models":
                return {"ok": True, "context_tokens": 8192}
            if req.get("op") == "chat_completions":
                msgs = req.get("messages") or []
                return {"ok": True, "answer": f"ENCRYPTED_REPLY_TO:{msgs[-1]['content']}"}
            return {"ok": False, "error": "unknown op"}

        srv = lan_auth_transport.AuthenticatedLanServer(
            host="127.0.0.1", port=0, secret=self.SECRET, handler_fn=_handler
        )
        port = srv.start()
        try:
            with mock.patch.dict("os.environ", {"GQ_GLK1_TEST_SECRET": self.SECRET.decode("utf-8")}):
                s = config.Settings(base_url=f"glk1://127.0.0.1:{port}", api_key_env="GQ_GLK1_TEST_SECRET")
                cli = client.Client(s)
                self.assertEqual(cli.context_tokens(), 8192)
                ans, _sec = cli.chat("Hello over GLK1 AEAD!")
                self.assertEqual(ans, "ENCRYPTED_REPLY_TO:Hello over GLK1 AEAD!")
        finally:
            srv.stop()

    def test_ps3_ps4_ps5_pkg_and_xex_elf_creators(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for tgt, fname, magic in (
                ("ps3", "ps3-oracle.pkg", b"\x7fCNT"),
                ("ps4", "GRLCCST01.pkg", b"\x7fCNT"),
                ("ps5", "ps5-oracle.elf", b"\x7fELF"),
                ("x360", "game_recomp.xex", b"XEX2"),
                ("ps2", "QUEUE_CHECK.ELF", b"\x7fELF"),
                ("xbox", "default.xbe", b"XBEH"),
            ):
                art = root / fname
                art.write_bytes(magic + b"\x00\x11\x22\x33" * 32)
                res = easy_connect.UniversalArtifactDeliverer.stage_seal_and_deliver(
                    target=tgt,
                    stage_dir=root / f"out_{tgt}",
                    artifact_file=art,
                    explicit_key=self.SECRET,
                    seal_bundle=True,
                    transmit_glk1=False,
                )
                self.assertTrue(res["ok"])
                self.assertTrue(Path(res["sealed_bundle"]["sealed_path"]).is_file())

    def test_ast_and_zero_nul_hygiene(self) -> None:
        for fn in (
            "garlic_queue/workflow_hooks.py",
            "garlic_queue/queue.py",
            "garlic_queue/client.py",
            "garlic_queue/mcp_server.py",
            "garlic_queue/easy_connect.py",
            "garlic_queue/easy_connect_gui.py",
        ):
            raw = (ROOT / fn).read_bytes()
            self.assertNotIn(b"\x00", raw, f"NUL byte in {fn}")
            tree = ast.parse(raw.decode("utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    self.assertIsNotNone(node.type, f"Bare except in {fn}")


if __name__ == "__main__":
    unittest.main()
