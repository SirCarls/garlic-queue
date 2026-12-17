"""End-to-end tests for garlic-queue.sh, Dark-Mode UI overhaul, Consoles Studio & PS4 1-button FTP."""
from __future__ import annotations

import ast
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import consoles_tab, ui_overhaul  # noqa: E402


class _FakeHelper:
    def __init__(self, word: str, desc_len: int = 120) -> None:
        self.word = word
        self._desc = f"`{word}: ...` " + ("x" * max(0, desc_len - len(word) - 8))

    def describe(self) -> str:
        return self._desc


class _FakeJobStore:
    def __init__(self, root: Path) -> None:
        self.jobs = root / "jobs"
        self.jobs.mkdir(parents=True, exist_ok=True)
        self._data: dict[str, dict] = {}

    def save(self, job: dict) -> None:
        self._data[job["id"]] = dict(job)
        (self.jobs / f"{job['id']}.json").write_text(json.dumps(job), encoding="utf-8")

    def load(self, job_id: str) -> dict:
        return dict(self._data[job_id])

    def all(self) -> list[dict]:
        return [dict(v) for v in self._data.values()]


class _FakeFtp:
    uploads: dict[str, bytes] = {}

    def __enter__(self) -> "_FakeFtp":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def connect(self, host: str, port: int, timeout: float = 30.0) -> None:
        self.host, self.port = host, port

    def login(self, user: str, password: str) -> None:
        pass

    def set_pasv(self, flag: bool) -> None:
        self.pasv = flag

    def storbinary(self, cmd: str, fp: io.BufferedReader, blocksize: int = 8192) -> None:
        self.uploads[cmd.split(" ", 1)[1]] = fp.read()


class TestUiOverhaulAndLaunchers(unittest.TestCase):
    def test_module_budget_guard_never_silently_drops_all_helpers_on_4k(self) -> None:
        helpers = [
            _FakeHelper("WIKI_LOOKUP", 160),
            _FakeHelper("ORACLE_EXEC", 180),
            _FakeHelper("CALC", 120),
            _FakeHelper("LOGIC", 140),
        ] + [_FakeHelper(f"MOD{i}", 260) for i in range(26)]

        res_core = ui_overhaul.select_helpers_for_budget(helpers, "What is 0.1 + 0.2?", budget_chars=4000, preset="core")
        words = [h.word for h in res_core.selected]
        self.assertEqual(words, ["ORACLE_EXEC", "WIKI_LOOKUP", "CALC", "LOGIC"])
        self.assertEqual(res_core.dropped_words, ())
        self.assertEqual(res_core.warning, "")

        res_all = ui_overhaul.select_helpers_for_budget(helpers, "Check everything", budget_chars=3000, preset="all_fit")
        self.assertGreater(len(res_all.selected), 0)
        self.assertGreater(len(res_all.dropped_words), 0)
        self.assertIn("Context guard trimmed", res_all.warning)

    def test_queue_controller_hold_release_filters_and_raw_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = _FakeJobStore(Path(td))
            store.save({"id": "j1", "status": "queued", "target": "x360", "rigor": "full", "hardware_status": "Not assessed"})
            store.save({"id": "j2", "status": "queued", "prompt": "ORACLE_EXEC: fadds fa=1,fb=2"})
            store.save({"id": "j3", "status": "done", "target": "ps3", "rigor": "standard"})

            ctrl = ui_overhaul.QueueViewController(store)
            self.assertEqual(len(ctrl.load_all_cached()), 3)
            self.assertTrue(ui_overhaul.is_raw_math_passthrough(store.load("j2")))
            self.assertFalse(ui_overhaul.is_raw_math_passthrough(store.load("j1")))

            ctrl.set_hold("j1", True)
            self.assertEqual(store.load("j1")["status"], "held")
            self.assertEqual(len(ui_overhaul.filter_queue_jobs(ctrl.load_all_cached(), "Held")), 1)
            self.assertEqual(len(ui_overhaul.filter_queue_jobs(ctrl.load_all_cached(), "Not assessed")), 1)

            replayed = ctrl.replay_not_assessed()
            self.assertEqual(replayed, ["j1"])
            self.assertEqual(store.load("j1")["status"], "queued")
            self.assertFalse(store.load("j1")["hold"])

    def test_active_tab_poller_gate_and_terminal_line_cap(self) -> None:
        gate = ui_overhaul.ActiveTabPollerGate("Ask")
        self.assertTrue(gate.should_poll("ask"))
        self.assertFalse(gate.should_poll("Dashboard"))
        gate.set_active("Queue")
        self.assertTrue(gate.should_poll("Queue"))

        studio = consoles_tab.ConsoleStudioState()
        for i in range(consoles_tab.MAX_TERMINAL_LINES + 10):
            studio.append_terminal_line(f"line {i}")
        self.assertLessEqual(len(studio.terminal_lines), consoles_tab.MAX_TERMINAL_LINES)

    def test_console_studio_ps4_one_button_build_and_ftp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "pkg_out"
            out_dir.mkdir()
            pkg_file = out_dir / "GRLCCST01.pkg"
            pkg_file.write_bytes(b"\x7fCNT" + b"\x00" * 64)
            _FakeFtp.uploads.clear()

            studio = consoles_tab.ConsoleStudioState(app_root=root)
            res = studio.run_ps4_auto_build_and_ftp(
                stage_root=root / "stage",
                title_id="GRLCCST01",
                ps4_host="127.0.0.1",
                ftp_port=2121,
                out_dir=out_dir,
                deliver_ftp=True,
                dry_run_ftp=False,
                ftp_cls=_FakeFtp,
            )
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["staged"]["binary_sfo_present"])
            self.assertIn("/data/pkg/Garlic-LLM-Custom.pkg", _FakeFtp.uploads)

    def test_standalone_garlic_queue_sh_syntax_and_space_path_execution(self) -> None:
        sh_path = ROOT / "garlic-queue.sh"
        if not sh_path.is_file():
            self.skipTest("garlic-queue.sh not at repo root")
        chk = subprocess.run(["bash", "-n", str(sh_path)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        with tempfile.TemporaryDirectory(prefix="garlic space test ") as td:
            tmp = Path(td)
            app = tmp / "app dir"
            app.mkdir()
            shutil.copyfile(sh_path, app / "garlic-queue.sh")
            (app / "garlic.sh").write_text("#!/bin/sh\necho \"dir=$PWD\"\nfor a in \"$@\"; do echo \"arg=$a\"; done\n", encoding="utf-8")
            work = tmp / "work dir"
            work.mkdir()
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp)}

            r_help = subprocess.run(["bash", str(app / "garlic-queue.sh"), "--help"], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(r_help.returncode, 0, r_help.stderr)
            self.assertIn("ps4-pkg", r_help.stdout)

            r_where = subprocess.run(["bash", str(app / "garlic-queue.sh"), "where"], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(r_where.returncode, 0, r_where.stderr)
            self.assertIn("Theme default   : dark", r_where.stdout)

            r_q = subprocess.run(["bash", str(app / "garlic-queue.sh"), "queue"], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(r_q.returncode, 0, r_q.stderr)
            self.assertEqual(r_q.stdout.splitlines()[1:], ["arg=setup", "arg=--dark", "arg=--tab", "arg=Queue"])

            r_ask = subprocess.run(["bash", str(app / "garlic-queue.sh"), "ask", "2+2"], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(r_ask.returncode, 0, r_ask.stderr)
            self.assertEqual(r_ask.stdout.splitlines()[0], f"dir={work}")
            self.assertEqual(r_ask.stdout.splitlines()[1:], ["arg=ask", "arg=2+2"])

    def test_ast_hygiene_and_zero_personal_leaks(self) -> None:
        for rel in ("garlic_queue/consoles_tab.py", "garlic_queue/ui_overhaul.py", "garlic-queue.sh"):
            p = ROOT / rel
            if not p.is_file():
                continue
            txt = p.read_text(encoding="utf-8")
            import re
            self.assertIsNone(re.search(r"/mnt/[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}", txt), f"UUID mount leak in {rel}")
            self.assertIsNone(re.search(r"(?:/home/|/media/)(?!you\b|user\b|<you>)[A-Za-z0-9._-]+", txt), f"User path leak in {rel}")
            if p.suffix == ".py":
                tree = ast.parse(txt)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ExceptHandler):
                        self.assertIsNotNone(node.type, f"Bare except in {rel}")


if __name__ == "__main__":
    unittest.main()
