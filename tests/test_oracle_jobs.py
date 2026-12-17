"""The Xbox 360 job set: its generator's arithmetic, the batch runner's masks/models/groups, and the unattended run."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from garlic_queue import config, console_use, oracle_batch, oracle_jobs

TOOLS = Path(__file__).resolve().parent.parent / "console-oracle" / "tools"


def tool(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


J = tool("x360_jobs")
C = tool("oracle_client")
D = J.dbl


class Arithmetic(unittest.TestCase):
    def test_mode_decides_carry_and_cr0(self):
        self.assertEqual(J.integer("addc.", (), 0xFFFFFFFF, 1, 0, 32)[2:4], (J.CA, 0x20000000))
        self.assertEqual(J.integer("addc.", (), 0xFFFFFFFF, 1, 0, 64)[2:4], (0, 0x40000000))

    def test_scalar_rounding_and_flags(self):
        third = {rn: J.scalar("fdiv", D(1.0), D(3.0), 0, rn)[0] for rn in range(4)}
        self.assertEqual(third, {0: D(1 / 3), 1: D(1 / 3), 2: D(1 / 3) + 1, 3: D(1 / 3)})
        fd, _, fpscr, _ = J.scalar("fdiv", D(1.0), D(0.0), 0, 0)
        self.assertEqual((fd, fpscr), (D(float("inf")), J.F["FX"] | J.F["ZX"] | 0x5000))
        self.assertEqual(J.scalar("fctiwz", 0, D(-2.9), 0, 0)[0], 0xFFFFFFFE)

    def test_vector_unit_flushes_denormals(self):
        self.assertEqual(J.v_add(1, 1), 0)
        self.assertEqual(J.v_add(0x80000001, 0x80000001), 0x80000000)
        self.assertEqual(J.v_to_int(0x7FC00000, 0, True), (0, False))


class Files(unittest.TestCase):
    def test_every_job_is_valid_and_the_risky_ones_are_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            made = J.make(Path(tmp))
            table = {o.key for o in J.T.table("x360")}
            for name in made:
                cases = oracle_batch.load_cases(Path(tmp) / f"{name}.jsonl")
                self.assertEqual(len(cases), made[name])
                for c in cases:
                    self.assertIn(c["op"] + "".join(f":{i}" for i in c.get("imm", [])), table)
                    self.assertEqual(bool(c.get("risky")), "-risky-" in name)
                    for field, text in c["operands"].items():
                        C.case_value(field, text)
                    if not c.get("risky"):      # what could trap stays out of the jobs that run by themselves
                        self.assertNotIn("memflags", c["operands"])
                        self.assertNotIn("vscr", c["operands"])


def fake_client(answer, stop_at=None):
    def run(settings, command, args, on=None):
        got = dict(zip(args[::2], args[1::2]))
        rows = [json.loads(line) for line in Path(got["--in"]).read_text().splitlines()]
        run.groups.append((len(rows), got["--group"]))
        rows = rows[:stop_at] if stop_at is not None else rows
        Path(got["--out"]).write_text("".join(json.dumps(answer(r)) + "\n" for r in rows))
        return (0 if stop_at is None else 1), "the console's words"
    run.groups = []
    return run


class Batch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.s = SimpleNamespace(data_path=self.tmp / "data")
        self.file = self.tmp / "cases.jsonl"

    def go(self, rows, client, chunk=10):
        self.file.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return oracle_batch.run_batch(self.s, self.file, on="x360", log=lambda t: None, run_client=client, chunk=chunk)

    def test_mask_and_models(self):
        case = {"op": "vx", "imm": 3, "operands": {}, "expect": {"cr": "0xf0000000"}, "mask": {"cr": "0xf0000000"},
                "models": {"a": {"vd": "00ff"}, "b": {"vd": "0x1"}}}
        summary, _ = self.go([case] * 3, fake_client(lambda r: {"cr": "0xf1234567", "vd": "0x00FF", "imm": r["imm"]}))
        self.assertIn("3 match, 0 different", summary)
        self.assertIn("a 3/3, b 0/3", summary)

    def test_risky_cases_go_alone_and_a_stop_names_the_case(self):
        plain, risky = {"op": "a", "operands": {}}, {"op": "b", "operands": {}, "risky": True}
        client = fake_client(lambda r: {})
        self.go([plain] * 12 + [risky] * 2, client)
        self.assertEqual(client.groups, [(10, "400"), (2, "400"), (2, "1")])
        summary, folder = self.go([plain] * 20, fake_client(lambda r: {}, stop_at=4))
        self.assertIn("5 of 20 cases run", summary)
        self.assertIn("no answer from case 5 on", summary)
        self.assertEqual(len((folder / "results.jsonl").read_text().splitlines()), 5)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["SUMMARY.txt", "results.jsonl"])

    def test_use_counts_the_cases(self):
        self.assertEqual(console_use.work_of("cases", ["--x360", "u", "--cases", "40"]), {"x360": (40, 0)})


class Set(unittest.TestCase):
    """The unattended run, with a stand-in console."""

    def setUp(self):
        self.s = config.load()
        self.s.data_dir = str(tempfile.mkdtemp())
        self.ran, self.states, self.result = [], ["online"], {}

    def test_results_reach_the_project_labeled(self):
        project, source = Path(tempfile.mkdtemp()), Path(self.s.data_dir) / "r.jsonl"
        source.write_text('{"op": "add.", "answer": {"cr": "0x1"}}\n')
        job = {"finished": True, "different": 0, "results": str(source)}
        self.s.oracle_results_dir = ""
        oracle_jobs.publish(self.s, project, {"02-cr0": job})
        self.assertEqual(list(project.iterdir()), [])
        self.s.oracle_results_dir = str(project)
        for done, mode in (({"01-mode": job, "02-cr0": job}, "32-bit"), ({"02-cr0": job}, "not confirmed"),
                           ({"01-mode": {**job, "different": 1}, "02-cr0": job}, "not confirmed")):
            oracle_jobs.publish(self.s, project, done)
            row = json.loads((project / "x360" / "results" / "02-cr0.jsonl").read_text())
            self.assertEqual((row["console"], row["op"]), ("Xbox 360", "add."))
            self.assertTrue(row["cpu_mode"].startswith(mode))
            self.assertIn("real Xbox 360", (project / "x360" / "REPORT.txt").read_text())

    def test_only_one_set_runs_at_a_time(self):
        self.assertFalse(oracle_jobs.running(self.s))
        with oracle_jobs.hold(oracle_jobs.folder_of(self.s)):
            self.assertTrue(oracle_jobs.running(self.s))
            self.assertFalse(oracle_jobs.start(self.s))
            self.assertEqual(oracle_jobs.main(["run"], load=lambda: self.s), 1)
        self.assertFalse(oracle_jobs.running(self.s))

    def test_the_command_line_reaches_the_set_with_its_own_settings(self):
        from garlic_queue import cli
        parser = cli.build_parser()
        self.assertEqual(cli.cmd_oracle(parser.parse_args(["oracle", "jobs", "stop"]), self.s), 0)
        self.assertTrue((oracle_jobs.folder_of(self.s) / "STOP").exists())
        self.assertEqual(cli.cmd_oracle(parser.parse_args(["oracle", "jobs", "nonsense"]), self.s), 2)

    def update(self, settings, log, sleep):
        self.updates = getattr(self, "updates", 0) + 1

    def jobset(self):
        def make(folder, settings):
            (folder / "jobs").mkdir(exist_ok=True)
            for n in ("01-mode", "02-cr0", "90-risky-java"):
                (folder / "jobs" / f"{n}.jsonl").write_text(n)
            return sorted((folder / "jobs").glob("*.jsonl"))

        def run_batch(settings, path, on, log, stop):
            self.ran.append(path.stem)
            different, silent = self.result.get(path.stem, (0, 0))
            return (f"Batch on Xbox 360: 9 of 9 cases run. 9 match, {different} different, 0 recorded without an "
                    f"expectation, {silent} got no answer."), path.parent
        return oracle_jobs.JobSet(load=lambda: self.s, run_batch=run_batch, make=make, sleep=lambda n: None,
                                  update=self.update,
                                  status=lambda s, w: {"state": self.states.pop(0) if len(self.states) > 1
                                                       else self.states[0]})

    def status(self):
        return json.loads((self.s.data_path / "oracle-jobs/x360/status.json").read_text())

    def test_waits_runs_all_but_risky_and_does_not_repeat(self):
        self.states = ["unset", "offline", "online"]
        self.assertEqual(self.jobset().run(), 0)
        self.assertEqual(self.ran, ["01-mode", "02-cr0"])
        self.assertEqual((self.status()["state"], self.status()["totals"]["passed"]), ("idle", 2))
        self.jobset().run()
        self.assertEqual(len(self.ran), 2)

    def test_wrong_mode_stops_everything_and_is_checked_again(self):
        self.result = {"01-mode": (9, 0)}
        self.assertEqual(self.jobset().run(), 1)
        self.assertEqual((self.ran, self.status()["state"]), (["01-mode"], "error"))
        self.result = {}
        self.assertEqual(self.jobset().run(), 0)
        self.assertEqual(self.ran, ["01-mode", "01-mode", "02-cr0"])

    def test_a_job_that_stops_the_console_is_left_after_two_tries(self):
        self.result = {"02-cr0": (0, 1)}
        self.assertEqual(self.jobset().run(), 1)
        self.assertEqual(self.ran, ["01-mode", "02-cr0", "02-cr0"])
        self.assertIn("stopped in this job each time", (self.s.data_path / "oracle-jobs/x360/REPORT.txt").read_text())

        self.result = {}
        self.assertEqual(self.jobset().run(), 0)        # the next run does only that job again
        self.assertEqual(self.ran[3:], ["02-cr0"])

    def test_turned_off_on_the_way_is_tried_again(self):
        left = iter([3, 5, 9])
        job = self.jobset()

        def run_batch(settings, path, on, log, stop):
            n = next(left) if path.stem == "02-cr0" else 9
            self.ran.append(n)
            return (f"Batch on Xbox 360: {n} of 9 cases run. {n} match, 0 different, 0 recorded without an expectation, "
                    f"{int(n < 9)} got no answer."), path.parent
        job.run_batch = run_batch
        self.assertEqual(job.run(), 0)
        self.assertEqual(self.ran, [9, 3, 5, 9])

    def test_the_program_is_updated_once_each_time_the_360_comes_on(self):
        self.states = ["offline", "rebuild", "online"]
        self.assertEqual(self.jobset().run(), 0)
        self.assertEqual(self.updates, 1)

    def test_stop_file(self):
        job = self.jobset()
        (job.folder / "STOP").touch()
        self.assertEqual(job.run(), 3)
        self.assertEqual((self.ran, self.status()["state"]), ([], "stopped"))


if __name__ == "__main__":
    unittest.main()
