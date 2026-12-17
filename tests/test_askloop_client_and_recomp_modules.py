"""End-to-end verification for askloop budget/KV-cache/error-breaker, client LAN no-proxy,
console_ask hex parsing, hardened builtin modules, and recomp_pipeline_mod.py."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import askloop, client, console_ask  # noqa: E402


class _StubHelper:
    def __init__(self, word: str, rounds: int = 3, *, append_only: bool = False, always_err: bool = False, big_out: int = 0) -> None:
        self.word = word
        self.rounds = rounds
        self.append_only = append_only
        self.always_err = always_err
        self.big_out = big_out
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."

    def describe(self) -> str:
        return f"`{self.word}: <arg>` test helper description " + ("x" * 90)

    def prompt(self) -> str:
        return "You have a helper.\n\n" + self.describe()

    def find(self, answer: str) -> str | None:
        m = re.search(rf"(?m)^{re.escape(self.word)}:\s*(.+)$", answer or "")
        return m.group(1).strip() if m else None

    def line(self, req: str) -> str:
        return f"{self.word}: {req}"

    @staticmethod
    def label(req: str) -> str:
        return req[:80]

    def run(self, req: str, room: int | None = None) -> str:
        if self.always_err:
            return f"{self.word}_RESULT: not done: bad syntax for {req}"
        if self.big_out:
            return f"{self.word}_RESULT: " + ("A" * self.big_out)
        return f"{self.word}_RESULT: ok({req})"


def _load_isolated(path: Path):
    spec = importlib.util.spec_from_file_location("mod_" + path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestAskLoopClientAndRecompModules(unittest.TestCase):
    def test_askloop_progressive_budget_keeps_priority_helpers_instead_of_dropping_all(self) -> None:
        helpers = [
            _StubHelper("WIKI_LOOKUP"),
            _StubHelper("ORACLE_EXEC"),
            _StubHelper("CALC"),
            _StubHelper("LOGIC"),
        ] + [_StubHelper(f"EXTRA{i}") for i in range(25)]

        fitted, dropped = askloop.fit_helpers_to_budget(helpers, "What is 2+2?", budget_chars=3600)
        words = [h.word for h in fitted]
        self.assertIn("WIKI_LOOKUP", words)
        self.assertIn("ORACLE_EXEC", words)
        self.assertIn("CALC", words)
        self.assertIn("LOGIC", words)
        self.assertGreater(len(dropped), 0)

    def test_askloop_append_only_never_mutates_earlier_messages_and_breaks_error_loops(self) -> None:
        # 1. Verify append-only KV-cache invariant (no earlier message mutated)
        h = _StubHelper("WIKI_LOOKUP", rounds=3, append_only=True, big_out=900)
        snapshots: list[list[str]] = []
        turn = [0]

        def fake_chat(msgs, max_tokens=None):
            snapshots.append([m["content"] for m in msgs])
            turn[0] += 1
            if turn[0] == 1:
                return "WIKI_LOOKUP: Moon", 0.1
            if turn[0] == 2:
                return "WIKI_LOOKUP: Mars", 0.1
            return "Final answer", 0.1

        ans, _, uses = askloop.ask_with_helpers(fake_chat, "Compare Moon and Mars", [h], budget_chars=3000)
        self.assertEqual(ans, "Final answer")
        self.assertEqual(uses["WIKI_LOOKUP"], 2)
        # Every prior turn's messages must remain byte-identical prefixes of later turns!
        for i in range(len(snapshots) - 1):
            self.assertEqual(snapshots[i], snapshots[i + 1][: len(snapshots[i])])

        # 2. Verify 3-consecutive-error breaker stops runaway small-model hallucinations
        h_err = _StubHelper("CALC", rounds=10, always_err=True)
        calls = [0]

        def err_chat(msgs, max_tokens=None):
            calls[0] += 1
            if msgs[-1]["content"] == askloop.ERROR_LIMIT_NOTE:
                return "Recovered direct answer", 0.1
            return f"CALC: broken_{calls[0]}", 0.1

        ans2, _, uses2 = askloop.ask_with_helpers(err_chat, "Bad math", [h_err])
        self.assertEqual(ans2, "Recovered direct answer")
        self.assertEqual(uses2["CALC"], askloop.MAX_CONSECUTIVE_ERRORS)

    def test_client_case_insensitive_think_multimodal_size_and_lan_noproxy(self) -> None:
        self.assertEqual(client.strip_thinking("<THINK>secret</THINK> 42"), "42")
        self.assertEqual(client.strip_thinking("partial</Think> final"), "final")
        self.assertTrue(client.thinking_unfinished("<THINK>still going"))
        self.assertFalse(client.thinking_unfinished("<THINK>done</THINK> ok"))

        msgs = [{"role": "user", "content": [{"type": "text", "text": "hello"}, {"type": "text", "text": "world"}]}]
        self.assertEqual(client._message_text_chars(msgs), 10)

        self.assertTrue(client._is_private_or_loopback_url("http://192.168.1.20:8080/v1/chat/completions"))
        self.assertTrue(client._is_private_or_loopback_url("http://127.0.0.1:1234/v1"))
        self.assertTrue(client._is_private_or_loopback_url("http://localhost:11434/v1"))
        self.assertFalse(client._is_private_or_loopback_url("https://generativelanguage.googleapis.com/v1beta/openai/"))

    def test_console_ask_signed_handles_both_prefixed_and_bare_hex(self) -> None:
        self.assertEqual(console_ask._signed("0xFFFFFFFFFFFFFFFF"), -1)
        self.assertEqual(console_ask._signed("FFFFFFFFFFFFFFFF"), -1)
        self.assertEqual(console_ask._signed("0x000000000000002A"), 42)
        self.assertEqual(console_ask._signed("000000000000002A"), 42)

    def test_builtin_modules_contract_room_cap_killswitch_and_recomp_pipeline(self) -> None:
        bdir = ROOT / "garlic_queue" / "extended_modules"
        expected_files = ("device_fleet_setup.py", "console_app_builder.py", "recomp_pipeline_mod.py")
        seen_words: set[str] = set()
        seen_tools: set[str] = set()
        for fname in expected_files:
            mod = _load_isolated(bdir / fname)
            self.assertLessEqual(len(mod.NAME), 40)
            self.assertLessEqual(len(mod.ABOUT), 200)
            self.assertIsNone(mod.check(None))
            h = mod.helper(None)
            self.assertLessEqual(len(h.describe()), 400)
            self.assertLessEqual(len(h.prompt()), 800)
            self.assertNotIn(h.word, seen_words)
            seen_words.add(h.word)
            for t in mod.TOOLS:
                self.assertLessEqual(len(json.dumps(t)), 1500)
                self.assertNotIn(t["name"], seen_tools)
                seen_tools.add(t["name"])
            # Enforce room capping on run()!
            short = h.run("all", room=48)
            self.assertLessEqual(len(short), 48)

            # Fail-closed Master Killswitch on GARLIC_MASTER_OFF=1
            prev = os.environ.get("GARLIC_MASTER_OFF")
            try:
                os.environ["GARLIC_MASTER_OFF"] = "1"
                self.assertIsNotNone(mod.check(None))
                with self.assertRaises(ValueError):
                    mod.call(mod.TOOLS[0]["name"], {"target": "ps4", "device_id": "ps4_llm", "console": "ps4"})
            finally:
                if prev is None:
                    os.environ.pop("GARLIC_MASTER_OFF", None)
                else:
                    os.environ["GARLIC_MASTER_OFF"] = prev

        # Verify PS4Recomp XML patch auditor & ShadPs4Plus v1.1+ guidance
        recomp_mod = _load_isolated(bdir / "recomp_pipeline_mod.py")
        ps4_pipe = recomp_mod.call("recomp_pipeline_guide", {"target": "ps4"})
        self.assertIn("1.1+", ps4_pipe["extractor"])
        good_xml = '<Patch><Line Type="bytes" Address="0x00401000" Value="9090" /></Patch>'
        bad_xml = '<Patch><Line Type="mask_jump32" Address="0x00401000" Value="9090" /></Patch>'
        self.assertTrue(recomp_mod.call("audit_shadps4_patch_xml", {"xml_text": good_xml})["ok"])
        bad_res = recomp_mod.call("audit_shadps4_patch_xml", {"xml_text": bad_xml})
        self.assertFalse(bad_res["ok"])
        self.assertEqual(bad_res["hardware_status"], "Not assessed")

        # Standalone python3 -I --self-test
        proc = subprocess.run(
            [sys.executable, "-I", str(bdir / "recomp_pipeline_mod.py"), "--self-test"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_ast_hygiene_and_zero_personal_leaks(self) -> None:
        check_files = (
            "garlic_queue/askloop.py",
            "garlic_queue/client.py",
            "garlic_queue/console_ask.py",
            "garlic_queue/extended_modules/device_fleet_setup.py",
            "garlic_queue/extended_modules/console_app_builder.py",
            "garlic_queue/extended_modules/recomp_pipeline_mod.py",
        )
        for rel in check_files:
            p = ROOT / rel
            txt = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"/mnt/[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}", txt), f"UUID mount leak in {rel}")
            self.assertIsNone(re.search(r"(?:/home/|/media/)(?!you\b|user\b|<you>)[A-Za-z0-9._-]+", txt), f"User path leak in {rel}")
            tree = ast.parse(txt)
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    self.assertIsNotNone(node.type, f"Bare except in {rel}")


if __name__ == "__main__":
    unittest.main()
