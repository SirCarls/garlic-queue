"""The Xbox 360's job set, run by itself from start to end: no model, nobody watching.

    garlic-queue oracle jobs start      the same as run, as a program of its own that outlives this one
    garlic-queue oracle jobs run        waits for the 360, runs every job that isn't done, writes REPORT.txt
    garlic-queue oracle jobs status     what it is doing
    garlic-queue oracle jobs stop       ends the waiting or running set; `start` goes on where it was
    garlic-queue oracle jobs again      forgets what is done, so the next run does every job again
    garlic-queue oracle jobs risky      the two jobs that may stop the console; only ever by hand

The jobs come from console-oracle/tools/x360_jobs.py and run through oracle_batch. Everything is in
<data folder>/oracle-jobs/x360/: the jobs, status.json (docs/JOB-STATUS.md), STOP (made by a Stop button), done.json and
REPORT.txt, which is the one file to read. A 360 that is off, or stops on the way, is waited for, and finished jobs aren't
repeated. Job 01 checks that the program runs in 32-bit mode, as games do; if it doesn't, nothing else is run.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, consoles, killswitch, oracle_batch, x360_update

WAIT_SECONDS = 60           # between looks for a console that isn't there
TRIES = 6                   # runs of one job at most; two that end at the same case are enough to leave it out
MODE_JOB = "01-mode"
NAME = "Xbox 360 oracle job set"
WHY = {"unset": "no address yet: enter the 360's on the Consoles tab", "offline": "the 360 isn't answering",
       "rebuild": "the 360 runs an old build of the program: build it again and copy it to the stick",
       "wrong-key": "the 360's program was built with another key: build it again and copy it to the stick",
       "kill": "garlic-queue's kill switch is on", "busy": "another program is using the 360",
       "unused": "the 360 is turned off in the settings"}


def folder_of(settings):
    return Path(settings.data_path) / "oracle-jobs" / "x360"


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path, text):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _read(path):
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def hold(folder):
    """The one running set holds this file open and locked; None when another one already does. The system lets go of it when
    the program ends, however it ends."""
    folder.mkdir(parents=True, exist_ok=True)
    handle = open(folder / "running.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def running(settings):
    handle = hold(folder_of(settings))
    if handle is None:
        return True
    handle.close()
    return False


def start(settings):
    """Starts the set as a program of its own, so it goes on after the window is closed. False when one already runs."""
    if running(settings):
        return False
    folder = folder_of(settings)
    (folder / "STOP").unlink(missing_ok=True)
    how = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" \
        else {"start_new_session": True}
    with open(folder / "run.log", "ab") as out:
        subprocess.Popen([sys.executable, "-m", "garlic_queue.oracle_jobs", "run"], stdin=subprocess.DEVNULL, stdout=out,
                         stderr=subprocess.STDOUT, cwd=str(Path(__file__).resolve().parent.parent), **how)
    return True


def stop(settings):
    folder = folder_of(settings)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "STOP").touch()


def publish(settings, folder, done):
    """Copies the report and the finished jobs to oracle_results_dir/x360/, where a project reads them. Every row says which
    console answered and in which CPU mode, so it can't be taken for a PS3's (64-bit mode, no VMX128) answer."""
    if not getattr(settings, "oracle_results_dir", ""):
        return
    top = Path(settings.resolved(settings.oracle_results_dir)) / "x360"
    (top / "results").mkdir(parents=True, exist_ok=True)
    mode = done.get(MODE_JOB, {})
    cpu = "32-bit, as games run" if mode.get("finished") and not mode.get("different") else "not confirmed: don't use CR0 or carry"
    index = {}
    for name, d in sorted(done.items()):
        source = Path(d.get("results", ""))
        if source.is_file():
            with open(source, encoding="utf-8") as rows:
                _write(top / "results" / f"{name}.jsonl", "".join(
                    json.dumps({"console": "Xbox 360", "cpu_mode": cpu, **json.loads(row)}) + "\n" for row in rows if row.strip()))
        index[name] = {k: d.get(k) for k in ("when", "finished", "different")}
    _write(top / "index.json", json.dumps({"console": "Xbox 360", "cpu_mode": cpu, "jobs": index}, indent=1))
    _write(top / "REPORT.txt", f"Answers of a real Xbox 360. CPU mode: {cpu}.\n\n" + _text(folder / "REPORT.txt"))


def _text(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def make_jobs(folder, settings):
    """Writes the job files with the generator and adds the PS3 answers saved in ps3-answers/ as a model."""
    tool = Path(consoles.oracle_folder(settings)) / "tools" / "x360_jobs.py"
    jobs = folder / "jobs"
    subprocess.run([sys.executable, "-I", str(tool), "make", str(jobs)], check=True, capture_output=True, timeout=300)
    answers = sorted((folder / "ps3-answers").glob("*.jsonl"))
    if answers:
        subprocess.run([sys.executable, "-I", str(tool), "add-ps3", str(jobs / "09-estimates.jsonl"),
                        *map(str, answers)], check=True, capture_output=True, timeout=300)
    return sorted(jobs.glob("*.jsonl"))


class JobSet:
    """One run of the set. `status` and `run_batch` can be replaced for tests."""

    def __init__(self, load=config.load, status=consoles.console_status, run_batch=oracle_batch.run_batch,
                 make=make_jobs, sleep=time.sleep, update=x360_update.send):
        self.load, self.status, self.run_batch, self.make, self.sleep = load, status, run_batch, make, sleep
        self.update, self.program_checked = update, False
        self.folder = folder_of(load())
        self.folder.mkdir(parents=True, exist_ok=True)
        self.done_file = self.folder / "done.json"
        self.total = 0

    def stopped(self):
        return (self.folder / "STOP").exists()

    def say(self, state, reason="", item=""):
        done = _read(self.done_file)
        good = sum(1 for d in done.values() if d.get("finished") and not d.get("different"))
        left = max(0, self.total - len(done))
        _write(self.folder / "status.json", json.dumps({
            "format": 1, "name": NAME, "title": NAME, "state": state, "state_reason": reason, "updated": _now(),
            "every_seconds": WAIT_SECONDS, "mode": "scripts only, no model", "stop_file": "STOP",
            "summary": f"{len(done)} of {self.total} jobs done. {reason}".strip(),
            "current": {"item": item, "server": "Xbox 360", "since": _now()} if item else {},
            "totals": {"done": len(done), "passed": good, "failed": len(done) - good, "skipped": 0, "remaining": left},
        }, indent=1))

    def report(self, note=""):
        done = _read(self.done_file)
        lines = [f"{NAME}, {_now()}", note] if note else [f"{NAME}, {_now()}"]
        for name, d in sorted(done.items()):
            lines += ["", f"== {name}", *d.get("summary", "").splitlines()]
        _write(self.folder / "REPORT.txt", "\n".join(lines) + "\n")
        try:
            publish(self.load(), self.folder, done)
        except OSError as e:            # a full or missing project folder doesn't stop the jobs
            print(f"Couldn't copy the results to oracle_results_dir: {e}", file=sys.stderr, flush=True)

    def wait(self, item):
        """Waits for the 360. False when stopped. The settings are read again each time: the address may be new."""
        while not self.stopped():
            settings = self.load()
            state = "kill" if killswitch.is_console_engaged(settings, "x360") else \
                self.status(settings, "x360").get("state", "offline")
            if state not in ("online", "rebuild", "busy"):
                self.program_checked = False        # turned off or restarted: the stick's version may run next
            elif state != "busy" and not self.program_checked:
                self.program_checked = True         # one try each time it comes on
                try:
                    self.update(settings, log=lambda text: self.say("running", text, item), sleep=self.sleep)
                except x360_update.UpdateError as e:
                    self.say("waiting", str(e), item)
                state = self.status(settings, "x360").get("state", "offline")
            if state == "online":
                return settings
            self.say("waiting", WHY.get(state, f"the 360's status is \"{state}\""), item)
            self.pause()
        return None

    def pause(self):
        for _ in range(WAIT_SECONDS):
            if self.stopped():
                return
            self.sleep(1)

    def run(self, risky=False):
        """Returns 0 done, 1 something to look at, 3 stopped."""
        if not risky and self.stopped():
            self.say("stopped", "stopped by you")
            return 3
        # Wait first: the jobs are then made by the newest generator, not by the one from when the waiting began.
        if self.wait("") is None:
            self.say("stopped", "stopped by you")
            return 3
        jobs = [p for p in self.make(self.folder, self.load()) if ("-risky-" in p.name) == risky]
        self.total = len(jobs)
        stop = threading.Event()
        for path in jobs:
            name, digest = path.stem, hashlib.sha256(path.read_bytes()).hexdigest()
            done = _read(self.done_file)
            if not risky and done.get(name, {}).get("hash") == digest:
                continue
            ended = []              # how many cases each run of this job got through
            for _ in range(TRIES):
                settings = self.wait(name)
                if settings is None:
                    self.say("stopped", "stopped by you")
                    return 3

                def log(text):
                    self.say("running", text, name)
                    if self.stopped() or killswitch.is_console_engaged(settings, "x360"):
                        stop.set()
                log("started")
                summary, folder = self.run_batch(settings, path, on="x360", log=log, stop=stop)
                if stop.is_set():
                    self.say("stopped", "stopped by you")
                    return 3
                first = summary.splitlines()[0]
                counts = {k: int(n) for n, k in re.findall(r"(\d+) (match|different|got no answer)", first)}
                if not counts.get("got no answer"):
                    break
                ran = int((re.search(r"(\d+) of \d+ cases run", first) or [0, 0])[1])
                if ran in ended:
                    break               # the same case again: it is that case, not somebody turning the console off
                ended.append(ran)
                self.pause()
            finished = not counts.get("got no answer")
            done = _read(self.done_file)
            # Without a hash a job is run again next time: one that was cut short always is.
            done[name] = {"hash": digest if finished else "", "when": _now(), "finished": finished, "different": counts.get("different", 0),
                          "results": str(folder / "results.jsonl"),
                          "summary": ("" if finished else "The console stopped in this job each time it was tried.\n") + summary}
            _write(self.done_file, json.dumps(done, indent=1))
            self.report()
            if name == MODE_JOB and (counts.get("different") or not finished):
                note = "Nothing else was run: the program doesn't run in 32-bit mode, so its CR0 and carry aren't a game's." \
                    if finished else "Nothing else was run: the mode check got no answer."
                done[name]["hash"] = ""         # so that a corrected program gets the check again
                _write(self.done_file, json.dumps(done, indent=1))
                self.report(note)
                self.say("error", note)
                return 1
        done = _read(self.done_file)
        wrong = sum(d.get("different", 0) for d in done.values())
        cut = sum(1 for d in done.values() if not d.get("finished"))
        self.say("idle", f"all jobs run; {wrong} answers differ from what was expected"
                 + (f"; {cut} jobs were cut short" if cut else "") + "; see REPORT.txt")
        return 1 if wrong or cut else 0


def main(argv, load=config.load):
    command = argv[0] if argv else "status"
    folder = folder_of(load())
    if command in ("run", "risky"):
        held = hold(folder)
        if held is None:
            print("The job set is already running. `garlic-queue oracle jobs status` says what it is doing.")
            return 1
        with held:
            if command == "run":
                return JobSet(load=load).run()
            print("These cases may stop the 360; turn it off and on afterwards, and start the program again.", flush=True)
            return JobSet(load=load).run(risky=True)
    if command == "stop":
        stop(load())
        print("It stops within a minute. `garlic-queue oracle jobs start` goes on where it was.")
        return 0
    if command == "start":
        print("Started. It waits for the 360 by itself." if start(load()) else "The job set is already running.")
        return 0
    if command == "again":
        (folder / "done.json").unlink(missing_ok=True)
        print("The next run does every job again.")
        return 0
    if command == "status":
        got = _read(folder / "status.json")
        state = got.get("state", "never started")
        if state in ("running", "waiting") and not running(load()):
            state = "not running"
        print(f"{state}: {got.get('summary', '')}\nReport: {folder / 'REPORT.txt'}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
