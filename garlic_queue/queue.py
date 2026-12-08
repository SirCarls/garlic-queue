"""The job queue: one JSON file per job in <data_dir>/jobs/, worked one model call at a time.

- Resume: each job's full state is saved after every model call, so stopping (or a reboot) loses at most the call
  in flight. Starting the runner again picks up where it left off.
- Tracks: every job has a track (default "main"). The runner takes turns between tracks (round-robin), so one long
  track can't starve the others.
- Size guard: a request bigger than the server's context window (minus the reply and a safety margin) is never
  sent; the job ends "too large" with a note, and the runner moves on.
- Stop: `garlic-queue stop` (or creating <data_dir>/STOP) makes the runner finish the call in flight and exit.
- One runner per data folder: <data_dir>/runner.lock is created atomically and holds the runner's own token and a
  heartbeat. A lock with no heartbeat for its stale time (a crashed runner) is taken over.
- Several servers ([servers.NAME], garlic_queue/pool.py): the runner works on as many jobs at once as the servers
  have slots, one per free slot, each job still one model call at a time. With one server it works as before.
- Cancel while running: `cancel` leaves a <id>.cancel marker next to the job; the runner honors it before it saves,
  so a long model call can't overwrite the cancellation.

- Answering: a question that `ask_model` (the MCP server) started but couldn't finish within the agent's wait is
  kept as a job with status "answering": the request in flight finishes it, so the answer is never lost and the
  agent fetches it with get_result. The runner leaves such a job alone until its hold runs out (a crash), then
  queues it like any other.

Job statuses: queued, working, answering, done, unsure, too large, failed, cancelled.
"""
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import tasks
from . import logs
from .client import LLMError, NoAgreement, PromptTooLarge, ServerUnavailable
from .config import REASONING_EFFORTS
from .tally import Tally

FINISHED = ("done", "unsure", "too large", "failed", "cancelled")
HEARTBEAT_SECONDS = 30


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stale_after(settings):
    """Seconds without a heartbeat after which a runner lock counts as abandoned."""
    return max(600, settings.timeout_seconds * 2)


def atomic_write(path, text):
    """Write to a unique temp file next to the target, then rename over it: readers never see half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for attempt in range(50):  # on Windows a file another program is reading can't be replaced for a moment
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.1)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


JOB_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def job_name(spec):
    """A short label so a job can be told apart in a batch: the spec's 'name', else the file or log it reads."""
    name = spec.get("name")
    if name is None:
        source = spec.get("file") or spec.get("log")
        name = os.path.basename(str(source).replace("\\", "/")) if source else ""
    if not isinstance(name, str):
        raise ValueError("'name' must be text")
    # Printable characters only: a file name with terminal control codes can't garble `list` output.
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:120]


class JobStore:
    def __init__(self, data_dir):
        self.root = Path(data_dir)
        self.jobs = self.root / "jobs"
        self.reports = self.root / "reports"
        self.stop_file = self.root / "STOP"
        self.lock_file = self.root / "runner.lock"

    def add(self, kind, spec, track="main", priority=0):
        task = tasks.get(kind)
        state = task.start(spec)          # validates the spec now, not hours later
        effort = spec.get("reasoning_effort")
        if effort is not None:
            effort = str(effort).strip().lower()
            if effort not in REASONING_EFFORTS:
                raise ValueError(f"reasoning_effort {effort!r} must be one of "
                                 + ", ".join(e for e in REASONING_EFFORTS if e))
        job = {"id": time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6], "kind": kind,
               "name": job_name(spec),
               "track": track or "main", "priority": int(priority), "status": "queued", "created": now(),
               "updated": now(), "fails": 0, "calls": [], "error": None, "state": state,
               "reasoning_effort": effort or None}   # None: the settings file decides
        self.save(job)
        return job

    def add_answering(self, spec, hold_seconds):
        """A qa job whose request is already in flight (see the module notes). Finish it with finish_answering."""
        job = self.add("qa", spec)
        job["status"], job["held_until"] = "answering", time.time() + hold_seconds
        self.save(job)
        return job

    def finish_answering(self, job_id, answer=None, call=None, error=None, too_large=False):
        """Stores the answer of an "answering" job (or why there is none) and writes its report. A failed request
        goes back in the queue so the runner tries it again; a cancel asked for meanwhile wins."""
        job = self.load(job_id)
        if job["status"] != "answering":
            return job                        # cancelled, or its hold ran out and the runner took it
        job.pop("held_until", None)
        if call is not None:
            job["calls"].append(call)
        if answer is not None:
            job["state"]["answer"], job["state"]["status"] = answer, "done"
            job["status"], job["error"] = "done", None
        elif too_large:
            job["status"], job["error"] = "too large", f"{error}. Split the input into smaller pieces."
        else:
            job["status"], job["error"] = "queued", f"{error}; the queue will try again"
        self.apply_cancel(job)
        self.save(job)
        if job["status"] in FINISHED:
            self.write_report(job)
        return job

    def save(self, job):
        job["updated"] = now()
        atomic_write(self.jobs / f"{job['id']}.json", json.dumps(job, indent=1))

    def path_of(self, job_id):
        # Only real job ids (20261208-071200-a1b2c3): a name like ../x must never reach outside the jobs folder.
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise KeyError(f"no job {job_id!r}: a job id looks like 20261208-071200-a1b2c3 (see: garlic-queue list)")
        return self.jobs / f"{job_id}.json"

    def load(self, job_id):
        path = self.path_of(job_id)
        if not path.is_file():
            raise KeyError(f"no job {job_id} (see: garlic-queue list --all)")
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def all(self):
        if not self.jobs.is_dir():
            return []
        out = []
        for p in sorted(self.jobs.glob("*.json")):
            try:
                with open(p, encoding="utf-8") as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                continue  # unreadable for a moment (another program has it open); seen next time
        return out

    # -- cancel markers: safe while a runner holds the job in memory
    def _cancel_marker(self, job_id):
        return self.jobs / f"{job_id}.cancel"

    def cancel_requested(self, job_id):
        return self._cancel_marker(job_id).exists()

    def apply_cancel(self, job):
        """If a cancel was asked for, mark the job cancelled. Returns True when it did."""
        if not self.cancel_requested(job["id"]):
            return False
        self._cancel_marker(job["id"]).unlink(missing_ok=True)
        if job["status"] not in FINISHED:
            job["status"], job["error"] = "cancelled", None
            return True
        return False

    def open_jobs(self):
        result = []
        for j in self.all():
            if j["status"] in FINISHED:
                continue
            if j["status"] == "answering":
                if j.get("held_until", 0) > time.time():
                    continue                  # its own request is still in flight
                j["status"] = "queued"        # whoever held it stopped: an ordinary job again
                j.pop("held_until", None)
                self.save(j)
            if self.apply_cancel(j):
                self.save(j)
                continue
            result.append(j)
        return result

    def cancel(self, job_id):
        job = self.load(job_id)
        if job["status"] in FINISHED:
            return job
        self.jobs.mkdir(parents=True, exist_ok=True)
        self._cancel_marker(job_id).write_text("cancel")
        if lock_age(self) is None:            # no runner holds jobs in memory; cancel right away
            self.apply_cancel(job)
            self.save(job)
        else:                                 # the runner applies the marker before it next saves this job
            job["status"] = "cancelling"
        return job

    def retry(self, job_id):
        job = self.load(job_id)
        if job["status"] not in FINISHED:
            raise ValueError(f"job {job_id} is {job['status']}, not finished; only finished jobs can be retried")
        self._cancel_marker(job_id).unlink(missing_ok=True)
        # The old report would otherwise be shown by `show` as if it were this run's result.
        (self.reports / f"{job_id}.md").unlink(missing_ok=True)
        job["status"], job["fails"], job["error"] = "queued", 0, None
        job["state"].pop("status", None)
        task = tasks.get(job["kind"])
        if hasattr(task, "on_retry"):
            task.on_retry(job["state"])
        self.save(job)
        return job

    def write_report(self, job):
        name = f": {job['name']}" if job.get("name") else ""
        text = (f"# Job {job['id']}{name} ({job['kind']}, track {job['track']})\n\n"
                f"Status: **{job['status']}**. Model calls: {len(job['calls'])}."
                + (f" Note: {job['error']}" if job.get("error") else "") + "\n\n")
        text += tasks.get(job["kind"]).report(job["state"])
        atomic_write(self.reports / f"{job['id']}.md", text)
        return self.reports / f"{job['id']}.md"

    def summary(self):
        counts = {}
        for j in self.all():
            counts[j["status"]] = counts.get(j["status"], 0) + 1
        return counts


def pick_next(open_jobs, last_track=None):
    """Round-robin between tracks; inside a track, higher priority first, then oldest first."""
    by_track = {}
    for j in sorted(open_jobs, key=lambda j: (-j.get("priority", 0), j["created"], j["id"])):
        by_track.setdefault(j["track"], []).append(j)
    if not by_track:
        return None
    names = sorted(by_track)
    if last_track in names:
        i = names.index(last_track)
        names = names[i + 1:] + names[: i + 1]
    return by_track[names[0]][0]


def lock_age(store):
    """Seconds since the runner's last heartbeat, or None when there is no lock."""
    try:
        return time.time() - store.lock_file.stat().st_mtime
    except FileNotFoundError:
        return None


class RunnerLock:
    """Exactly one runner per data folder. The lock file holds this runner's random token."""

    def __init__(self, path, stale_seconds):
        self.path, self.stale = Path(path), stale_seconds
        self.token = uuid.uuid4().hex
        self.last_beat = 0.0

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age < self.stale:
                    raise RuntimeError("another runner is already working on this data folder. Stop it first with: "
                                       "garlic-queue stop") from None
                self.path.unlink(missing_ok=True)   # abandoned by a crashed runner; take it over
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.token)
            self.last_beat = time.monotonic()
            return
        raise RuntimeError("could not take the runner lock; try again")

    def owned(self):
        try:
            return self.path.read_text(encoding="utf-8").strip() == self.token
        except OSError:
            return False

    def beat(self, force=False):
        if not force and time.monotonic() - self.last_beat < HEARTBEAT_SECONDS:
            return
        if self.owned():
            try:
                os.utime(self.path)
            except OSError:
                pass
        self.last_beat = time.monotonic()

    def release(self):
        if self.owned():
            self.path.unlink(missing_ok=True)


class Runner:
    def __init__(self, settings, client, store=None, log=print, sleep=time.sleep):
        self.s, self.client = settings, client
        self.store = store or JobStore(settings.data_path)
        self.tally = Tally(settings.data_path)
        self.sleep = sleep
        runner_log = logs.get("runner")

        def log_both(message):
            runner_log.info(message)
            log(message)
        self.log = log_both
        self.last_track = None
        self.lock = None
        self.unavailable = 0          # server-unavailable steps in a row; drives the wait before trying again
        self.retry_after = None       # seconds the server itself asked us to wait (Retry-After), if it said

    def _count(self, topic, result, seconds):
        """Tally a call; a tally problem is logged but never throws away a model's answer."""
        try:
            return self.tally.add("queue", topic, result, seconds)
        except (OSError, TimeoutError) as e:
            self.log(f"{now()} could not write the tally ({type(e).__name__}); continuing")
            return None

    def _llm_for(self, job):
        def llm(messages, topic, max_tokens=None):
            try:
                # Log triage only sums up lines: no thinking (on a slow server it's minutes saved), unless the job
                # asks for some. Everything else follows the job's or the settings' choice.
                quick = job["kind"] == "log_triage" and not job.get("reasoning_effort")
                answer, seconds = self.client.chat(messages, max_tokens=max_tokens,
                                                   reasoning_effort=job.get("reasoning_effort"),
                                                   enable_thinking="off" if quick else None)
            except (PromptTooLarge, ServerUnavailable):
                raise                       # no model call happened: nothing to tally
            except LLMError:
                job["calls"].append(self._count(topic, "no answer", 0.0))
                raise
            member = getattr(self.client, "last_server", None)
            if member is not None and member.name != "main":
                topic = f"{topic} [{member.title}]"     # which server answered, when there are several
            job["calls"].append(self._count(topic, "answered", seconds))
            return answer

        def room_chars(max_tokens=None):
            """About how many characters one request may hold on this server (all its messages together), so a
            task can shrink what it sends instead of failing. Leaves room for the per-message overhead."""
            return max(0, int((self.client.prompt_budget(max_tokens) - 24) * self.s.chars_per_token))
        llm.room_chars = room_chars
        llm.settings = self.s               # for tasks whose model may use helpers (qa with consoles)
        return llm

    MAX_UNAVAILABLE_ONCE = 8      # with the waits below: about 25 minutes without a server

    def run_one_step(self, job):
        """One model call for one job. Returns True when no server could take it (the job keeps its place)."""
        task = tasks.get(job["kind"])
        job["status"] = "working"
        unavailable = False
        try:
            task.step(job["state"], self._llm_for(job))
            job["error"], job["fails"] = None, 0
            self.unavailable = 0
        except PromptTooLarge as e:
            job["status"], job["error"] = "too large", f"{e}. Split the input into smaller pieces and add them again."
        except ServerUnavailable as e:
            # Not the job's fault: it keeps its place and its failure count, and the runner waits (see run).
            self.unavailable += 1
            self.retry_after = e.retry_after
            job["status"], job["error"] = "queued", f"waiting for the server: {e}"
            unavailable = True
        except NoAgreement as e:
            # The servers' answers differ (cross_check): asking again gives the same split, so it's not retried.
            job["status"], job["error"] = "failed", f"{e}. Settle it another way (a calculator, a test, a person)."
        except Exception as e:  # noqa: BLE001 - one bad job must never stop the runner
            job["fails"] += 1
            job["error"] = str(e) if isinstance(e, (LLMError, ValueError)) else f"{type(e).__name__}: {e}"
            if job["fails"] >= self.s.max_failures:
                job["status"] = "failed"
        state_status = job["state"].get("status")
        if state_status in FINISHED and job["status"] != "too large":
            job["status"] = state_status
        self.store.apply_cancel(job)  # a cancel asked for during the call wins
        try:
            self.store.save(job)
            if job["status"] in FINISHED:
                path = self.store.write_report(job)
                self.log(f"{now()} {job['id']} {job['status']} -> {path}")
        except OSError as e:
            # e.g. an antivirus scanner holding the file on Windows; the job is retried from its last save
            self.log(f"{now()} could not save job {job['id']} ({type(e).__name__}); will try again")
            self.sleep(2)
        return unavailable

    def workers(self):
        """Jobs worked on at once: the servers' slots when there are several servers (a pool), else 1."""
        return max(1, getattr(self.client, "total_slots", 1)) if getattr(self.client, "members", None) else 1

    def run(self, once=False, idle_seconds=30, max_steps=0):
        """once: exit when the queue is empty. max_steps: stop after this many model calls (0 = no limit)."""
        self.lock = RunnerLock(self.store.lock_file, stale_seconds=stale_after(self.s))
        self.lock.acquire()                         # first the lock, so a refused second runner touches nothing
        self.store.stop_file.unlink(missing_ok=True)  # an old stop request from before this run
        if self.workers() > 1:
            try:
                return self._run_parallel(self.workers(), once, idle_seconds, max_steps)
            finally:
                self.lock.release()
        steps = 0
        try:
            while True:
                if self.store.stop_file.exists():
                    self.store.stop_file.unlink(missing_ok=True)
                    self.log(f"{now()} stop requested; exiting")
                    return steps
                job = pick_next(self.store.open_jobs(), self.last_track)
                if job is None:
                    if once:
                        return steps
                    self._wait(idle_seconds)
                    continue
                self.last_track = job["track"]
                self.lock.beat(force=True)
                self.run_one_step(job)
                steps += 1
                self.lock.beat(force=True)
                if max_steps and steps >= max_steps:
                    return steps
                if self.unavailable:
                    # 15 s, 30 s, 60 s ... up to 10 minutes between tries, so an overnight queue survives a server
                    # restart or a closed app. `--once` gives up after about 25 minutes of no server.
                    if once and self.unavailable >= self.MAX_UNAVAILABLE_ONCE:
                        self.log(f"{now()} the server has been unavailable {self.unavailable} times in a row; "
                                 "stopping (jobs keep their place: run again when the server is back)")
                        return steps
                    # A server that says how long to wait (Retry-After: a busy queue, a model loading) is believed.
                    wait = self.retry_after or min(600, 15 * 2 ** (self.unavailable - 1))
                    self.log(f"{now()} server unavailable; trying again in {wait} s")
                    self._wait(wait)
                else:
                    self._wait(self.s.pause_seconds)
        finally:
            self.lock.release()

    def _run_parallel(self, count, once, idle_seconds, max_steps):
        """`count` workers, each taking the next job no other worker has, so every free server slot is busy. The
        pool sends each call to a free server; this thread keeps the runner lock's heartbeat going."""
        guard, stop = threading.Lock(), threading.Event()
        busy, steps = set(), [0]

        def stop_asked():
            if self.store.stop_file.exists():
                if not stop.is_set():
                    self.log(f"{now()} stop requested; exiting after the calls in flight")
                stop.set()
            return stop.is_set()

        def worker():
            unavailable = 0
            while not stop_asked():
                with guard:
                    job = pick_next([j for j in self.store.open_jobs() if j["id"] not in busy], self.last_track)
                    if job is not None:
                        busy.add(job["id"])
                        self.last_track = job["track"]
                    elif once and not busy:
                        stop.set()
                if job is None:
                    stop.wait(idle_seconds if not once else 0.2)
                    continue
                try:
                    was_unavailable = self.run_one_step(job)
                finally:
                    with guard:
                        busy.discard(job["id"])
                        steps[0] += 1
                        if max_steps and steps[0] >= max_steps:
                            stop.set()
                if was_unavailable:
                    unavailable += 1
                    if once and unavailable >= self.MAX_UNAVAILABLE_ONCE:
                        self.log(f"{now()} no server has been free {unavailable} times in a row; stopping this "
                                 "worker (jobs keep their place)")
                        return
                    wait = self.retry_after or min(600, 15 * 2 ** (unavailable - 1))
                    self.log(f"{now()} no server free; this worker tries again in {wait} s")
                    stop.wait(wait)
                else:
                    unavailable = 0
                    stop.wait(self.s.pause_seconds)

        self.log(f"{now()} {count} workers: one job per free server slot")
        threads = [threading.Thread(target=worker, name=f"garlic-queue-worker-{i + 1}", daemon=True)
                   for i in range(count)]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            if self.lock:
                self.lock.beat()
            stop_asked()
            for t in threads:
                t.join(timeout=0.5)
        if self.store.stop_file.exists():
            self.store.stop_file.unlink(missing_ok=True)
        return steps[0]

    def _wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.store.stop_file.exists():
            if self.lock:
                self.lock.beat()
            self.sleep(min(1.0, max(0.0, end - time.monotonic())))
