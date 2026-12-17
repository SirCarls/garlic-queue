"""The Schedules tab: a hands-off job's status file (docs/JOB-STATUS.md) shown read-only, Stop/Start = its stop file."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from garlic_queue import config, schedules_tab as st  # noqa: E402

NOW = datetime.datetime(2026, 12, 8, 18, 40, tzinfo=datetime.timezone.utc)


def iso(minutes_ago):
    return (NOW - datetime.timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


FULL = {
    "format": 1, "name": "Decompile pipeline", "state": "running", "state_reason": "light mode: a game is running",
    "updated": iso(1), "every_seconds": 600, "schedule": "every 10 minutes", "mode": "light", "next_run": iso(-8),
    "current": {"item": "cod3 sub_8212AB40", "step": "testing the draft", "server": "legion", "since": iso(2)},
    "totals": {"done": 45, "passed": 12, "failed": 30, "skipped": 3, "remaining": 2300},
    "groups": [{"name": "cod3", "done": 40, "passed": 10, "failed": 28, "remaining": 2000}],
    "eta": iso(-60 * 24 * 12),
    "rates": [{"day": f"2026-12-{d:02d}", "server": "legion", "tried": 10, "passed": 4} for d in range(1, 10)],
    "recent": [{"when": iso(3), "item": "cod3 sub_1", "result": "failed", "reason": "test mismatch", "server": "legion"},
               {"when": iso(4), "item": "cod3 sub_2", "result": "passed"}],
    "queue_depth": 2300, "disk_free_gb": 412.5, "summary": "SUMMARY.md", "last_read": iso(600), "stop_file": "STOP",
}


class Folder(unittest.TestCase):
    def setUp(self):
        self.holder = tempfile.TemporaryDirectory()
        self.dir = Path(self.holder.name)
        self.status = self.dir / "status.json"

    def tearDown(self):
        self.holder.cleanup()

    def write(self, data):
        self.status.write_text(json.dumps(data), encoding="utf-8")


class ReadingTests(Folder):
    def test_lines_from_a_full_status(self):
        self.write(FULL)
        data, problem = st.read_status(self.status)
        self.assertIsNone(problem)
        level, words = st.state_line(data, NOW)
        self.assertEqual(level, "ok")
        self.assertIn("running: light mode", words)
        text = "\n".join(st.detail_lines(data, NOW))
        for bit in ("Now: cod3 sub_8212AB40 · testing the draft · on legion · for 2 min", "45 done",
                    "12 passed, 30 failed, 3 skipped (29% passed)", "2,300 remaining", "412 GB free",
                    "summary last read", "mode: light", "next run"):
            self.assertIn(bit, text)
        self.assertEqual(st.group_rows(data), [("cod3", "40", "10", "28", "2,000", "26%")])
        rows = st.rate_rows(data)
        self.assertEqual(len(rows), 7)                       # the last 7 days only, newest first
        self.assertEqual(rows[0][:2], ("2026-12-09", "legion"))
        self.assertEqual(rows[0][4], "40%")
        fails = st.failure_lines(data, NOW)
        self.assertEqual(len(fails), 1)                      # passed results aren't failures
        self.assertIn("cod3 sub_1 · test mismatch · on legion", fails[0])

    def test_a_job_that_stopped_writing_is_flagged(self):
        self.write(dict(FULL, updated=iso(45)))              # every 10 min: 30 min is the limit
        level, words = st.state_line(st.read_status(self.status)[0], NOW)
        self.assertEqual(level, "bad")
        self.assertIn("not updating", words)
        paused = dict(FULL, state="paused", updated=iso(600))
        self.assertEqual(st.state_line(paused, NOW)[0], "warn")      # a paused job isn't expected to write

    def test_minimal_missing_and_broken_files(self):
        self.assertIn("first status file", st.read_status(self.status)[1])
        self.status.write_text('{"name": "x", "sta', encoding="utf-8")
        self.assertIn("isn't complete JSON", st.read_status(self.status)[1])
        self.write({"name": "tiny", "state": "idle"})
        data, _ = st.read_status(self.status)
        self.assertEqual(st.detail_lines(data, NOW), [])
        self.assertEqual(st.state_line(data, NOW), ("ok", "idle"))
        self.assertEqual((st.group_rows(data), st.rate_rows(data), st.failure_lines(data)), ([], [], []))

    def test_times_with_seven_digit_fractions(self):
        self.assertIsNotNone(st.parse_time("2026-12-08T18:23:20.3872672Z"))
        self.assertIsNone(st.parse_time("soon"))


class SafetyTests(Folder):
    def test_stop_and_start_touch_only_the_named_file(self):
        self.write(FULL)
        data = st.read_status(self.status)[0]
        self.assertIn("Stop file made", st.set_stopped(self.status, data, True))
        self.assertTrue((self.dir / "STOP").is_file())
        self.assertIn("removed", st.set_stopped(self.status, data, False))
        self.assertFalse((self.dir / "STOP").exists())
        self.assertIn("nothing to remove", st.set_stopped(self.status, data, False))

    def test_paths_outside_the_folder_are_refused(self):
        outside = self.dir.parent / "victim.txt"
        for bad in ("../victim.txt", str(outside), "a/../../victim.txt", "", None, 5):
            data = dict(FULL, stop_file=bad, summary=bad)
            self.assertIsNone(st.stop_path(self.status, data), bad)
            self.assertIsNone(st.summary_path(self.status, data), bad)
            self.assertIn("can't be stopped from here", st.set_stopped(self.status, data, True))
        self.assertFalse(outside.exists())
        if hasattr(os, "symlink"):
            try:
                (self.dir / "link").symlink_to(self.dir.parent)
            except OSError:
                return
            self.assertIsNone(st.stop_path(self.status, dict(FULL, stop_file="link/victim.txt")))

    def test_summary_head(self):
        self.write(FULL)
        (self.dir / "SUMMARY.md").write_text("\n".join(f"line {i}" for i in range(100)), encoding="utf-8")
        text = st.summary_text(self.status, st.read_status(self.status)[0])
        self.assertEqual(len(text.splitlines()), st.SUMMARY_LINES)
        self.assertIn("no summary yet", st.summary_text(self.status, dict(FULL, summary="MISSING.md")))


class TestBuildTests(Folder):
    """Owner: "a clear test builds button" with "robust rules for it"."""

    def job(self, **more):
        data = dict(FULL, updated=st.stamp(), test_file="TEST-BUILD", **more)
        self.write(data)
        return data

    def test_request_withdraw_and_the_one_fixed_line(self):
        data = self.job()
        self.assertIsNone(st.test_blocked(self.status, data))
        made, words = st.request_test(self.status, data)
        self.assertTrue(made, words)
        text = (self.dir / "TEST-BUILD").read_text(encoding="utf-8")
        self.assertTrue(text.startswith(st.REQUEST_MARK))
        self.assertEqual(len(text.splitlines()), 1)
        made, words = st.request_test(self.status, data)          # one request at a time
        self.assertFalse(made)
        self.assertIn("already requested", words)
        self.assertIn("waiting for the job", st.test_line(self.status, data))
        self.assertIn("withdrawn", st.withdraw_test(self.status, data))
        self.assertFalse((self.dir / "TEST-BUILD").exists())
        self.assertIn("No test build request", st.withdraw_test(self.status, data))

    def test_withdraw_leaves_a_file_this_window_did_not_make(self):
        data = self.job()
        (self.dir / "TEST-BUILD").write_text("the job's own marker\n", encoding="utf-8")
        self.assertIn("left alone", st.withdraw_test(self.status, data))
        self.assertTrue((self.dir / "TEST-BUILD").exists())

    def test_the_button_is_off_when_it_should_be(self):
        self.assertIn("no test_file", st.test_blocked(self.status, dict(FULL, updated=st.stamp())))
        data = self.job()
        (self.dir / "STOP").write_text("x", encoding="utf-8")
        self.assertIn("press Start first", st.test_blocked(self.status, data))     # the stop file wins
        self.assertFalse(st.request_test(self.status, data)[0])
        self.assertFalse((self.dir / "TEST-BUILD").exists())
        (self.dir / "STOP").unlink()
        self.assertIn("paused", st.test_blocked(self.status, self.job(state="paused")))
        stale = dict(data, updated=iso(60 * 24))
        self.assertIn("isn't updating", st.test_blocked(self.status, stale))
        running = self.job(test={"state": "running", "started": st.stamp()})
        self.assertIn("running", st.test_blocked(self.status, running))
        import time as _t
        self.assertIn("Wait", st.test_blocked(self.status, data, last_press=_t.monotonic()))
        self.assertIsNone(st.test_blocked(self.status, data, last_press=_t.monotonic() - st.TEST_COOLDOWN - 1))

    def test_unsafe_request_files_are_refused(self):
        outside = self.dir.parent / "victim.txt"
        for bad in ("../victim.txt", str(outside), "status.json", "STOP", "SUMMARY.md", ".", "", None, 7):
            data = dict(FULL, updated=st.stamp(), test_file=bad)
            self.assertIsNone(st.test_request_path(self.status, data), bad)
            self.assertFalse(st.request_test(self.status, data)[0], bad)
        self.assertFalse(outside.exists())
        if hasattr(os, "symlink"):
            target = self.dir / "SUMMARY.md"
            target.write_text("keep me\n", encoding="utf-8")
            try:
                (self.dir / "TEST-BUILD").symlink_to(target)
                (self.dir / "STOP").symlink_to(target)
            except OSError:
                return
            data = self.job()
            self.assertIsNone(st.test_request_path(self.status, data))     # a link is never written or removed
            self.assertIsNone(st.stop_path(self.status, data))
            st.set_stopped(self.status, data, False)
            st.withdraw_test(self.status, data)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep me\n")

    def test_lines_about_test_builds(self):
        self.assertEqual(st.test_line(self.status, dict(FULL)), "")       # a job without the button says nothing
        data = self.job()
        self.assertEqual(st.test_line(self.status, data), "Test build: none yet")
        done = dict(data, test={"state": "passed", "started": iso(14), "finished": iso(10),
                                "result": "15 of 15 passed", "log": "test-builds/last.log"})
        line = st.test_line(self.status, done, NOW)
        for bit in ("last one passed", "took 4 min", "15 of 15 passed", "log: test-builds/last.log"):
            self.assertIn(bit, line)
        busy = dict(data, test={"state": "running", "started": iso(2), "step": "compiling"})
        self.assertIn("running for 2 min · compiling", st.test_line(self.status, busy, NOW))
        st.make_new(self.dir / "TEST-BUILD", st.REQUEST_MARK)
        old = datetime.datetime.now(datetime.timezone.utc).timestamp() - 3600
        os.utime(self.dir / "TEST-BUILD", (old, old))
        self.assertIn("not taken yet", st.test_line(self.status, data))

    def test_stop_is_never_overwritten(self):
        data = self.job()
        (self.dir / "STOP").write_text("the job's own reason\n", encoding="utf-8")
        self.assertIn("already stopped", st.set_stopped(self.status, data, True))
        self.assertEqual((self.dir / "STOP").read_text(encoding="utf-8"), "the job's own reason\n")


class Ran:
    """A stand-in for subprocess.run's answer."""
    def __init__(self, code, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


INSTALLABLE = dict(FULL, test_file="TEST-BUILD", install={
    "command": "bash /jobs/decomp/decomp-sched.sh install", "cron_marker": "# decomp-sched"})


class InstallTests(Folder):
    """Coordinator 12-08: the decomp scheduler waits for its cron line; show "waiting for cron install" and the
    exact command, which the window never runs."""

    def cron(self, code, out="", err="", raises=None):
        calls = []

        def run(args, **kw):
            calls.append((args, kw))
            if raises:
                raise raises
            return Ran(code, out, err)
        return run, calls

    def test_cron_check_reads_only_crontab_l(self):
        run, calls = self.cron(0, "MAILTO=\n*/10 * * * * /bin/bash '/jobs/decomp-sched.sh' tick # decomp-sched\n")
        self.assertIs(st.cron_has("# decomp-sched", run=run, which=lambda n: "/usr/bin/crontab"), True)
        self.assertEqual(calls[0][0], ["crontab", "-l"])                 # nothing else is ever run
        self.assertTrue(calls[0][1]["capture_output"] and calls[0][1]["timeout"] <= 10)

    def test_missing_commented_out_or_no_crontab_counts_as_not_installed(self):
        which = lambda n: "/usr/bin/crontab"  # noqa: E731
        run, _ = self.cron(0, "0 * * * * other-job\n")
        self.assertIs(st.cron_has("# decomp-sched", run=run, which=which), False)
        run, _ = self.cron(0, "# */10 * * * * old line # decomp-sched\n")
        self.assertIs(st.cron_has("# decomp-sched", run=run, which=which), False)
        run, _ = self.cron(1, err="no crontab for someone\n")
        self.assertIs(st.cron_has("# decomp-sched", run=run, which=which), False)

    def test_cannot_tell_without_crontab_or_on_failure(self):
        run, calls = self.cron(0, "x")
        self.assertIsNone(st.cron_has("# decomp-sched", run=run, which=lambda n: None))
        self.assertEqual(calls, [])                                       # no crontab program: nothing is run
        run, _ = self.cron(1, err="permission denied")
        self.assertIsNone(st.cron_has("# decomp-sched", run=run, which=lambda n: "/usr/bin/crontab"))
        run, _ = self.cron(0, raises=OSError("gone"))
        self.assertIsNone(st.cron_has("# decomp-sched", run=run, which=lambda n: "/usr/bin/crontab"))
        self.assertIsNone(st.cron_has("", run=run, which=lambda n: "/usr/bin/crontab"))

    def test_waiting_for_cron_install_line_and_command(self):
        stale = dict(INSTALLABLE, state="stopped", state_reason="kill switch file present", updated=iso(50))
        level, words = st.state_line(stale, NOW, installed=False)
        self.assertEqual(level, "warn")
        self.assertTrue(words.startswith("waiting for cron install"), words)
        self.assertIn("50 min", words)
        line = st.install_line(stale, False)
        self.assertIn("bash /jobs/decomp/decomp-sched.sh install", line)
        self.assertIn("never runs it", line)
        self.assertEqual(st.install_line(stale, True), "")                # installed: the line goes away
        self.assertIn("If it isn't installed yet", st.install_line(stale, None))
        self.assertEqual(st.install_line(FULL, False), "")                # names no command: nothing to show
        level, words = st.state_line(FULL, NOW, installed=True)           # installed: the job's own state again
        self.assertEqual(level, "ok")

    def test_odd_install_fields_are_dropped(self):
        self.assertEqual(st.install_info({"install": "rm -rf /"}), {})
        self.assertEqual(st.install_info({"install": {"command": ["bash", "x"], "cron_marker": 5}}), {})
        self.assertEqual(st.install_info({"install": {"command": "a\nb"}}), {})
        self.assertEqual(st.install_info({"install": {"command": "x" * 401}}), {})

    def test_test_build_is_off_until_installed(self):
        self.write(INSTALLABLE)
        why = st.test_blocked(self.status, INSTALLABLE, NOW, installed=False)
        self.assertIn("isn't installed yet", why)
        made, words = st.request_test(self.status, INSTALLABLE, NOW, installed=False)
        self.assertFalse(made)
        self.assertFalse((self.dir / "TEST-BUILD").exists())
        self.assertIsNone(st.test_blocked(self.status, INSTALLABLE, NOW, installed=True))


class LoadTests(unittest.TestCase):
    """Coordinator 12-08: count the decomp scheduler's load on the laptops: its servers, and what each answers now."""

    DATA = dict(FULL, load={"servers": ["laptop", "legion", "main"], "sender": "decomp-pipeline",
                            "max_tokens": 8000, "notes": "the Legion one request at a time"})
    TITLES = {"main": "PS4", "laptop": "laptop", "legion": "legion"}

    def test_plan_and_live_counts(self):
        now_ts = NOW.timestamp()
        activity = {
            "laptop": {"working": [{"by": "ask.py (decomp-pipeline)", "started": now_ts - 720}]},
            "legion": {"working": []},
            "main": {"working": [{"by": "ask.py (memport)", "started": now_ts - 60},
                                 {"by": "garlic-queue", "started": now_ts - 30}]},
        }
        lines = st.load_lines(self.DATA, self.TITLES, activity.get, NOW)
        self.assertEqual(lines[0], "Load: uses laptop, then legion, then PS4 · replies up to 8,000 tokens · "
                                   "the Legion one request at a time")
        self.assertEqual(lines[1], "Right now: laptop answering 1 for this job (for 12 min) · legion free · "
                                   "PS4 answering 2 for other programs")

    def test_unknown_server_and_no_activity_reader(self):
        data = dict(FULL, load={"servers": ["laptop", "bigbox"]})
        lines = st.load_lines(data, {"laptop": "laptop"}, lambda n: {}, NOW)
        self.assertEqual(lines[-1], "Right now: laptop free · bigbox isn't in your settings")
        self.assertEqual(st.load_lines(data, {"laptop": "laptop"}, None, NOW), ["Load: uses laptop, then bigbox"])
        self.assertEqual(st.load_lines(FULL, self.TITLES, lambda n: {}, NOW), [])     # names no load: nothing

    def test_without_sender_everything_counts_as_other_programs(self):
        data = dict(FULL, load={"servers": ["laptop"]})
        lines = st.load_lines(data, self.TITLES, lambda n: {"working": [{"by": "x", "started": 0}]}, NOW)
        self.assertEqual(lines[-1], "Right now: laptop answering 1 for other programs")

    def test_a_broken_activity_file_never_stops_the_panel(self):
        def boom(name):
            raise ValueError("bad file")
        lines = st.load_lines(dict(FULL, load={"servers": ["laptop"]}), self.TITLES, boom, NOW)
        self.assertEqual(lines[-1], "Right now: laptop free")


class SettingsTests(Folder):
    def test_status_files_setting_round_trip(self):
        path = self.dir / "settings.toml"
        path.write_text('base_url = "http://localhost:8080"\n\n[servers.legion]\nbase_url = "http://localhost:9"\n',
                        encoding="utf-8")
        config.set_value_in_file(path, "status_files", ["jobs/status.json", "C:\\jobs\\b.json"])
        s = config.load(str(path), environ={})
        self.assertEqual(s.status_files, ["jobs/status.json", "C:\\jobs\\b.json"])
        self.assertEqual(s.status_paths[0], self.dir / "jobs" / "status.json")
        self.assertIn("legion", s.servers)                   # the server table is untouched
        self.assertLess(path.read_text().index("status_files"), path.read_text().index("[servers.legion]"))


class WindowTests(Folder):
    def test_the_tab_builds_and_shows_a_status(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001 - no display here
            self.skipTest(f"no display: {e}")
        root.withdraw()
        widgets = []

        def _cleanup_tk():
            widgets.clear()
            try:
                root.destroy()
            except Exception:  # noqa: BLE001
                pass
            import gc
            gc.collect()

        self.addCleanup(_cleanup_tk)
        from tkinter import ttk
        from garlic_queue.gui import THEMES
        self.write(FULL)
        (self.dir / "SUMMARY.md").write_text("# Summary\nall good\n", encoding="utf-8")
        colors = dict(THEMES["light"])
        s = config.Settings(status_files=[str(self.status)])
        nb = ttk.Notebook(root)
        tab = st.build(nb, lambda: s, colors, state_of=lambda key: ("ok", "ready"))
        widgets.extend([nb, tab])
        nb.add(tab, text="Schedules")
        for _ in range(20):
            root.update()
            root.after(30)
        texts = []

        def walk(w):
            try:
                texts.append(str(w.cget("text")))
            except Exception:  # noqa: BLE001
                pass
            for c in w.winfo_children():
                walk(c)
        root.after(400, lambda: None)
        import time as _t
        end = _t.time() + 2
        while _t.time() < end and not any("Decompile pipeline" in x for x in texts):
            root.update()
            texts.clear()
            walk(root)
        self.assertTrue(any("Decompile pipeline" in x for x in texts), texts[:20])
        self.assertTrue(any("Servers: Model: ready" in x for x in texts))
        self.assertIn("Test build now", texts)
        self.assertTrue(any("no test_file" in x for x in texts))       # off, and the panel says why
        texts.clear()
        del nb, tab


if __name__ == "__main__":
    unittest.main()
