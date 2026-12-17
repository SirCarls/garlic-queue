"""The job queue: one JSON file per job in <data_dir>/jobs/, worked automatically in priority order.

- Resume: each job's full state is saved after every model call, so stopping (or a reboot) loses at most the call
  in flight. Starting the runner again picks up where it left off.
- Inter-Workflow Info Exchange (`depends_on` / `context_from`):
  Jobs can depend on and consume verified outputs + Handover Cards from earlier jobs (`depends_on`,
  `context_from`). `open_jobs()` waits until upstream dependencies finish, fails cleanly if an
  upstream dependency fails/cancels (no infinite stall), and injects compact upstream findings once.
- User-Driven Hold / Release: held jobs (`hold=True` or `status == "held"`) are NEVER dispatched by Runner until
  explicitly released, while raw-math jobs omitting `rigor`/`keep`/`avoid`/`context_from` stay 100% passthrough.
- Opt-In Workflow Hooks: jobs specifying `rigor`, `keep`, or `avoid` automatically apply compact guardrails once,
  record `verified_steps` / `executed_on` / `hardware_status`, and append a Handover Card footer to
  `data/reports/<id>.md` on completion so `replay_not_assessed()` can re-run unverified hardware items.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid

from . import config, killswitch, logs, tasks, workflow_hooks
from .client import KillswitchError, LLMError, NoAgreement, PromptTooLarge, ServerUnavailable
from .config import REASONING_EFFORTS
from .pool import make_client
from .tally import Tally

FINISHED = ("done", "unsure", "too large", "failed", "cancelled")
HEARTBEAT_SECONDS = 30


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stale_after(settings) -> int:
    return max(600, settings.timeout_seconds * 2)


def atomic_write(path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for attempt in range(50):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


JOB_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def job_name(spec) -> str:
    name = spec.get("name")
    if name is None:
        source = spec.get("file") or spec.get("log")
        name = os.path.basename(str(source).replace("\\", "/")) if source else ""
    if not isinstance(name, str):
        raise ValueError("'name' must be text")
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:120]


def _normalize_id_list(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        items = [tok.strip() for tok in raw.split(",") if tok.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(tok).strip() for tok in raw if str(tok).strip()]
    else:
        raise ValueError("depends_on / context_from must be a list of job IDs")
    out: list[str] = []
    for jid in items:
        if not JOB_ID.fullmatch(jid):
            raise ValueError(f"invalid upstream job ID {jid!r}")
        if jid not in out:
            out.append(jid)
    return out


def _estimate_job_tokens(job, chars_per_token: float = 3.5) -> int:
    state = job.get("state") or {}
    chars = 0
    for k in ("prompt", "system", "goal", "original", "draft"):
        val = state.get(k)
        if isinstance(val, str):
            chars += len(val)
    return int(chars / max(1.0, float(chars_per_token or 3.5))) + 64


class JobStore:
    def __init__(self, data_dir) -> None:
        self.root = Path(data_dir)
        self.jobs = self.root / "jobs"
        self.reports = self.root / "reports"
        self.stop_file = self.root / "STOP"
        self.lock_file = self.root / "runner.lock"

    def add(self, kind, spec, track="main", priority=0):
        task = tasks.get(kind)
        state = task.start(spec)
        effort = spec.get("reasoning_effort")
        if effort is not None:
            effort = str(effort).strip().lower()
            if effort not in REASONING_EFFORTS:
                raise ValueError(
                    f"reasoning_effort {effort!r} must be one of "
                    + ", ".join(e for e in REASONING_EFFORTS if e)
                )
        deps = _normalize_id_list(spec.get("depends_on"))
        ctx_from = _normalize_id_list(spec.get("context_from"))
        for cid in ctx_from:
            if cid not in deps:
                deps.append(cid)

        job = {
            "id": time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6],
            "kind": kind,
            "name": job_name(spec),
            "track": track or "main",
            "priority": int(spec.get("priority", 0) if not priority and spec.get("priority") is not None else priority),
            "status": "held" if spec.get("hold") else "queued",
            "hold": bool(spec.get("hold", False)),
            "created": now(),
            "created_ns": time.time_ns(),
            "updated": now(),
            "fails": 0,
            "calls": [],
            "error": None,
            "state": state,
            "reasoning_effort": effort or None,
        }
        srv = spec.get("server")
        if isinstance(srv, str) and srv.strip() and srv.strip().lower() not in ("auto", "auto (priority order)"):
            job["server"] = srv.strip()
        if spec.get("cross_check") is not None:
            job["cross_check"] = bool(spec.get("cross_check"))
        if deps:
            job["depends_on"] = deps
        if ctx_from:
            job["context_from"] = ctx_from
        for opt_key in ("rigor", "target", "keep", "avoid", "auto_escalate", "strict_oracle", "console_states"):
            if opt_key in spec and spec[opt_key] is not None:
                job[opt_key] = spec[opt_key]
        self.save(job)
        return job

    def set_target(self, job_id, server=None, cross_check=None):
        """Update target AI server and/or cross-check setting for a queued, held, or failed job."""
        job = self.load(job_id)
        if job["status"] in ("working", "answering"):
            raise ValueError(f"job {job_id} is currently {job['status']}; wait until this step finishes")
        srv = str(server or "").strip()
        if not srv or srv.lower() in ("auto", "auto (priority order)"):
            job.pop("server", None)
        else:
            job["server"] = srv
        if cross_check is None:
            job.pop("cross_check", None)
        else:
            job["cross_check"] = bool(cross_check)
        self.save(job)
        return job

    def add_answering(self, spec, hold_seconds):
        job = self.add("qa", spec)
        job["status"], job["held_until"] = "answering", time.time() + hold_seconds
        self.save(job)
        return job

    def finish_answering(self, job_id, answer=None, call=None, error=None, too_large=False):
        job = self.load(job_id)
        if job["status"] != "answering":
            return job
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

    def set_hold(self, job_id: str, hold: bool):
        job = self.load(job_id)
        if job["status"] in FINISHED or job["status"] == "answering":
            raise ValueError(f"job {job_id} is {job['status']} and cannot be held/released")
        job["hold"] = bool(hold)
        job["status"] = "held" if hold else "queued"
        self.save(job)
        return job

    def replay_not_assessed(self) -> list[str]:
        """Re-queue opted-in jobs stamped Not assessed (never alters raw-math passthrough jobs)."""
        replayed: list[str] = []
        for job in self.all():
            if not any(job.get(k) for k in ("rigor", "keep", "avoid")):
                continue
            hw = str(job.get("hardware_status", "")).lower()
            err = str(job.get("error", "")).lower()
            na_list = job.get("not_assessed") or []
            if hw == "not assessed" or "not assessed" in err or bool(na_list):
                job["hold"] = False
                job["status"] = "queued"
                job["error"] = None
                job.pop("hardware_status", None)
                job.pop("not_assessed", None)
                job["state"].pop("status", None)
                self.save(job)
                replayed.append(job["id"])
        return replayed

    def upstream_records_for(self, job) -> list[dict]:
        """Gather compact output + Handover Card metadata from completed upstream jobs."""
        ids = _normalize_id_list(job.get("context_from") or job.get("depends_on"))
        records: list[dict] = []
        for uid in ids:
            try:
                up = self.load(uid)
            except KeyError:
                continue
            st = up.get("state") or {}
            if up.get("kind") == "review":
                out_text = st.get("draft") or ""
            elif up.get("kind") == "triage":
                out_text = f"Verdict: {st.get('verdict', 'unknown')}\n{st.get('summary') or ''}"
            else:
                out_text = st.get("answer") or ""
            records.append(
                {
                    "id": up["id"],
                    "name": up.get("name") or up.get("kind"),
                    "kind": up.get("kind"),
                    "status": up.get("status"),
                    "hardware_status": up.get("hardware_status") or "",
                    "output": str(out_text).strip(),
                }
            )
        return records

    def save(self, job) -> None:
        job["updated"] = now()
        atomic_write(self.jobs / f"{job['id']}.json", json.dumps(job, indent=1))

    def path_of(self, job_id) -> Path:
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
                continue
        out.sort(key=lambda j: (int(j.get("created_ns") or 0), str(j.get("id") or "")))
        return out

    def _cancel_marker(self, job_id) -> Path:
        return self.jobs / f"{job_id}.cancel"

    def cancel_requested(self, job_id) -> bool:
        return self._cancel_marker(job_id).exists()

    def apply_cancel(self, job) -> bool:
        if not self.cancel_requested(job["id"]):
            return False
        self._cancel_marker(job["id"]).unlink(missing_ok=True)
        if job["status"] not in FINISHED:
            job["status"], job["error"] = "cancelled", None
        return True

    def open_jobs(self, *, exclude_ids: set[str] | frozenset[str] = frozenset()):
        all_list = self.all()
        by_id = {j["id"]: j for j in all_list}
        result = []
        for j in all_list:
            if j["id"] in exclude_ids:
                continue
            if j["status"] in FINISHED:
                continue
            if j.get("hold") or j["status"] == "held":
                if self.apply_cancel(j):
                    self.save(j)
                continue
            if j["status"] == "answering":
                if j.get("held_until", 0) > time.time():
                    continue
                j["status"] = "queued"
                j.pop("held_until", None)
                self.save(j)
            if self.apply_cancel(j):
                self.save(j)
                continue

            # Dependency gate for multi-step workflows
            deps = j.get("depends_on") or []
            if deps:
                blocked = False
                failed_dep = None
                for did in deps:
                    up = by_id.get(did)
                    if up is None:
                        failed_dep = f"missing upstream job {did}"
                        break
                    ust = up.get("status")
                    if ust in ("failed", "cancelled", "too large"):
                        failed_dep = f"upstream job {did} ended {ust}"
                        break
                    if ust not in FINISHED:
                        blocked = True
                        break
                if failed_dep:
                    j["status"] = "failed"
                    j["error"] = failed_dep
                    self.save(j)
                    self.write_report(j)
                    continue
                if blocked:
                    continue

            result.append(j)
        return result

    def prioritize(self, job_id):
        return self.move(job_id, "top")

    def move(self, job_id: str, direction: int | str):
        """Reorder an open (non-finished) job: direction in (-1, 1, 'up', 'down', 'top', 'bottom')."""
        job = self.load(job_id)
        if job["status"] in FINISHED:
            raise ValueError(f"job {job_id} is already {job['status']}")
        open_list = [j for j in self.all() if j["status"] not in FINISHED]
        open_list.sort(key=lambda j: (-int(j.get("priority", 0)), int(j.get("created_ns") or 0), str(j.get("id") or "")))
        idx = next((k for k, j in enumerate(open_list) if j["id"] == job_id), None)
        if idx is None:
            return job
        if direction in ("top",):
            new_idx = 0
        elif direction in ("bottom",):
            new_idx = len(open_list) - 1
        elif direction in ("up", -1):
            new_idx = max(0, idx - 1)
        elif direction in ("down", 1):
            new_idx = min(len(open_list) - 1, idx + 1)
        else:
            raise ValueError(f"unknown move direction {direction!r}")
        if new_idx != idx:
            item = open_list.pop(idx)
            open_list.insert(new_idx, item)
        total = len(open_list)
        for rank, item in enumerate(open_list):
            new_prio = total - rank
            if int(item.get("priority", 0)) != new_prio:
                item["priority"] = new_prio
                self.save(item)
        return self.load(job_id)

    def remove(self, job_id: str) -> None:
        """Delete a job (and its cancel marker / report) from the queue. Refuses active 'answering' jobs."""
        job = self.load(job_id)
        if job["status"] == "answering":
            raise ValueError(f"job {job_id} is currently answering; cancel it first")
        self._cancel_marker(job_id).unlink(missing_ok=True)
        (self.reports / f"{job_id}.md").unlink(missing_ok=True)
        self.path_of(job_id).unlink(missing_ok=True)

    def cancel(self, job_id):
        job = self.load(job_id)
        if job["status"] in FINISHED:
            return job
        self.jobs.mkdir(parents=True, exist_ok=True)
        self._cancel_marker(job_id).write_text("cancel")
        if lock_age(self) is None:
            self.apply_cancel(job)
            self.save(job)
        else:
            job["status"] = "cancelling"
        return job

    def retry(self, job_id):
        job = self.load(job_id)
        if job["status"] not in FINISHED:
            raise ValueError(f"job {job_id} is {job['status']}, not finished; only finished jobs can be retried")
        self._cancel_marker(job_id).unlink(missing_ok=True)
        (self.reports / f"{job_id}.md").unlink(missing_ok=True)
        job["hold"] = False
        job["status"], job["fails"], job["error"] = "queued", 0, None
        job.pop("hardware_status", None)
        job.pop("not_assessed", None)
        job["state"].pop("status", None)
        task = tasks.get(job["kind"])
        if hasattr(task, "on_retry"):
            task.on_retry(job["state"])
        self.save(job)
        return job

    def write_report(self, job) -> Path:
        name = f": {job['name']}" if job.get("name") else ""
        text = (
            f"# Job {job['id']}{name} ({job['kind']}, track {job['track']})\n\n"
            f"Status: **{job['status']}**. Model calls: {len(job['calls'])}."
            + (f" Note: {job['error']}" if job.get("error") else "")
            + "\n\n"
        )
        text += tasks.get(job["kind"]).report(job["state"])
        _, plan = workflow_hooks.prepare_job(job)
        if plan.active:
            outcomes = workflow_hooks.extract_step_outcomes(job)
            meta_out: dict = {}
            text = workflow_hooks.finalize_report(
                text,
                plan,
                console_states=job.get("console_states"),
                executed_on=outcomes["executed_on"],
                verified=outcomes["verified_steps"],
                broken=job.get("broken_steps"),
                out_meta=meta_out,
            )
            if meta_out:
                job["hardware_status"] = meta_out.get("hardware_status")
                job["not_assessed"] = meta_out.get("not_assessed", [])
                job["verified_steps"] = meta_out.get("verified_steps", [])
                self.save(job)
        atomic_write(self.reports / f"{job['id']}.md", text)
        return self.reports / f"{job['id']}.md"

    def summary(self):
        counts = {}
        for j in self.all():
            counts[j["status"]] = counts.get(j["status"], 0) + 1
        return counts


def _job_consoles(job) -> set[str]:
    """Return the console hardware resources ('ps3', 'x360', or explicit unit_id like 'ps3_2') required by a job."""
    if job.get("kind") != "cod3_oracle":
        return set()
    st = job.get("state") or {}
    pinned = str(st.get("console_id") or "").strip().lower()
    if pinned:
        return {pinned}
    mode = str(st.get("mode") or "").strip().lower()
    if mode == "ps3":
        return {"ps3"}
    if mode == "x360":
        return {"x360"}
    if mode in ("compare", "both"):
        return {"ps3", "x360"}
    return set()


def _assign_job_consoles(settings, job, *, busy_consoles: set[str], killed_consoles: set[str]) -> set[str] | None:
    """Resolve concrete console unit IDs for `job` across multi-instance fleets, or None if no free unit exists."""
    reqs = _job_consoles(job)
    if not reqs:
        return set()
    from . import consoles
    fl = consoles.ConsoleFleet(settings)
    pinned = bool(str((job.get("state") or {}).get("console_id") or "").strip())
    assigned: set[str] = set()
    temp_busy = set(busy_consoles)
    for req in sorted(reqs):
        picked = fl.pick_unit(req, busy=temp_busy, killed=killed_consoles, exact_only=pinned)
        if picked is None:
            return None
        assigned.add(picked)
        temp_busy.add(picked)
    return assigned


def pick_next(open_jobs, last_track=None):
    if not open_jobs:
        return None
    top_priority = max(int(j.get("priority", 0)) for j in open_jobs)
    tier = [j for j in open_jobs if int(j.get("priority", 0)) == top_priority]
    by_track = {}
    for j in sorted(tier, key=lambda j: (j["created"], int(j.get("created_ns") or 0), j["id"])):
        by_track.setdefault(j["track"], []).append(j)
    names = sorted(by_track)
    if last_track in names:
        i = names.index(last_track)
        names = names[i + 1 :] + names[: i + 1]
    return by_track[names[0]][0]


def _slot_fits(client, est_tokens, server=None):
    fn = getattr(client, "has_free_slot_for", None)
    if fn is None:
        return True
    try:
        return fn(est_tokens, server=server)
    except TypeError:
        return fn(est_tokens)


def pick_next_for_client(open_jobs, last_track, client, chars_per_token=3.5):
    if not open_jobs:
        return None
    if hasattr(client, "has_free_slot_for"):
        fitting = [j for j in open_jobs if _slot_fits(client, _estimate_job_tokens(j, chars_per_token), server=j.get("server"))]
        if fitting:
            return pick_next(fitting, last_track)
    return pick_next(open_jobs, last_track)


def lock_age(store):
    try:
        return time.time() - store.lock_file.stat().st_mtime
    except FileNotFoundError:
        return None


class RunnerLock:
    def __init__(self, path, stale_seconds) -> None:
        self.path, self.stale = Path(path), stale_seconds
        self.token = uuid.uuid4().hex
        self.last_beat = 0.0

    def acquire(self) -> None:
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
                    raise RuntimeError(
                        "another runner is already working on this data folder. Stop it first with: "
                        "garlic-queue stop"
                    ) from None
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.token)
            self.last_beat = time.monotonic()
            return
        raise RuntimeError("could not take the runner lock; try again")

    def owned(self) -> bool:
        try:
            return self.path.read_text(encoding="utf-8").strip() == self.token
        except OSError:
            return False

    def beat(self, force: bool = False) -> None:
        if not force and time.monotonic() - self.last_beat < HEARTBEAT_SECONDS:
            return
        if self.owned():
            try:
                os.utime(self.path)
            except OSError:
                pass
            self.last_beat = time.monotonic()

    def release(self) -> None:
        if self.owned():
            self.path.unlink(missing_ok=True)


class Runner:
    def __init__(self, settings, client, store=None, log=print, sleep=time.sleep) -> None:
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
        self.unavailable = 0
        self.retry_after = None
        self._state_lock = threading.Lock()
        self._reload_lock = threading.Lock()
        self._config_mtime = self._current_config_mtime()

    def _current_config_mtime(self):
        src = getattr(self.s, "source", "")
        if not src or src == "defaults":
            return None
        try:
            return Path(src).stat().st_mtime_ns
        except OSError:
            return None

    def _maybe_reload_settings(self) -> None:
        mtime = self._current_config_mtime()
        if mtime is None or mtime == self._config_mtime:
            return
        with self._reload_lock:
            mtime = self._current_config_mtime()
            if mtime is None or mtime == self._config_mtime:
                return
            try:
                fresh = config.load(self.s.source)
                if getattr(self.client, "members", None) is not None or fresh.servers:
                    new_client = make_client(fresh)
                    self.s = fresh
                    self.client = new_client
                    self._config_mtime = mtime
                    self.log(f"{now()} reloaded updated settings (priority: {', '.join(config.ordered_server_names(fresh))})")
                else:
                    self._config_mtime = mtime
            except Exception as e:  # noqa: BLE001
                self._config_mtime = mtime
                self.log(f"{now()} skipped live settings reload ({type(e).__name__}: {e})")

    def _count(self, topic, result, seconds):
        try:
            return self.tally.add("queue", topic, result, seconds)
        except (OSError, TimeoutError) as e:
            self.log(f"{now()} could not write the tally ({type(e).__name__}); continuing")
            return None

    def _llm_for(self, job):
        client = self.client
        settings = self.s
        target_srv = job.get("server")
        cross_opt = job.get("cross_check")

        def llm(messages, topic, max_tokens=None):
            try:
                quick = job["kind"] in ("triage", "log_triage") and not job.get("reasoning_effort")
                extra = {}
                if hasattr(client, "members"):
                    if target_srv is not None:
                        extra["server"] = target_srv
                    if cross_opt is not None:
                        extra["cross_check"] = cross_opt
                elif target_srv and target_srv != "main":
                    raise LLMError(f"target AI {target_srv!r} is not configured in this single-server setup")
                answer, seconds = client.chat(
                    messages,
                    max_tokens=max_tokens,
                    reasoning_effort=job.get("reasoning_effort"),
                    enable_thinking="off" if quick else None,
                    **extra,
                )
            except (PromptTooLarge, ServerUnavailable):
                raise
            except LLMError:
                job["calls"].append(self._count(topic, "no answer", 0.0))
                raise
            member = getattr(client, "last_server", None)
            if member is not None and member.name != "main":
                topic = f"{topic} [{member.title}]"
            job["calls"].append(self._count(topic, "answered", seconds))
            return answer

        def room_chars(max_tokens=None):
            reply_tok = client.reply_tokens(max_tokens) if hasattr(client, "reply_tokens") else max_tokens
            return max(0, int((client.prompt_budget(reply_tok) - 24) * settings.chars_per_token))

        llm.room_chars = room_chars
        llm.settings = settings
        return llm

    MAX_UNAVAILABLE_ONCE = 8

    def _apply_opt_in_workflow_once(self, job) -> None:
        """Apply compact keep/avoid guardrails & upstream context ONCE for opted-in jobs."""
        if job.get("_workflow_prepared"):
            return
        upstream = self.store.upstream_records_for(job)
        eff, plan = workflow_hooks.prepare_job(job, upstream_records=upstream)
        if not plan.active and not (job.get("keep") or job.get("avoid") or upstream):
            return
        state = job.get("state")
        if isinstance(state, dict):
            ex_block = workflow_hooks.format_upstream_exchange(upstream)
            for field in ("prompt", "question"):
                if isinstance(state.get(field), str) and state[field].strip():
                    updated_text = state[field]
                    if ex_block and ex_block not in updated_text:
                        updated_text = f"{ex_block}\n\n{updated_text}"
                    updated_text = workflow_hooks.workflow.apply_guardrails(updated_text, job)
                    state[field] = updated_text
                    break
            if plan.use_helpers and job.get("kind") == "qa" and not state.get("modules"):
                state["modules"] = True
            if plan.use_hardware_oracle and job.get("kind") == "qa" and not state.get("consoles"):
                state["consoles"] = True
        for k in ("tool_profile", "oracle_flag", "use_helpers", "match_check", "cross_check", "use_hardware_oracle"):
            if k in eff:
                job.setdefault(k, eff[k])
        job["_workflow_prepared"] = True

    def run_one_step(self, job):
        task = tasks.get(job["kind"])
        self._apply_opt_in_workflow_once(job)
        job["status"] = "answering"
        try:
            self.store.save(job)
        except OSError:
            pass
        unavailable = False
        step_retry_after = None
        try:
            task.step(job["state"], self._llm_for(job))
            job["error"], job["fails"] = None, 0
            with self._state_lock:
                self.unavailable = 0
                self.retry_after = None
        except PromptTooLarge as e:
            job["status"], job["error"] = "too large", f"{e}. Split the input into smaller pieces and add them again."
        except ServerUnavailable as e:
            with self._state_lock:
                self.unavailable += 1
                self.retry_after = e.retry_after
                step_retry_after = e.retry_after
            job["status"], job["error"] = "queued", f"waiting for the server: {e}"
            unavailable = True
        except NoAgreement as e:
            job["status"], job["error"] = "failed", f"{e}. Settle it another way (a calculator, a test, a person)."
        except Exception as e:  # noqa: BLE001
            job["fails"] += 1
            job["error"] = str(e) if isinstance(e, (LLMError, ValueError)) else f"{type(e).__name__}: {e}"
            if job["fails"] >= self.s.max_failures:
                job["status"] = "failed"
            else:
                job["status"] = "queued"
        state_status = job["state"].get("status")
        if state_status in FINISHED and job["status"] != "too large":
            job["status"] = state_status
        elif job["status"] == "answering":
            job["status"] = "working"
        self.store.apply_cancel(job)
        try:
            self.store.save(job)
            if job["status"] in FINISHED:
                path = self.store.write_report(job)
                self.log(f"{now()} {job['id']} {job['status']} -> {path}")
        except OSError as e:
            self.log(f"{now()} could not save job {job['id']} ({type(e).__name__}); will try again")
            self.sleep(2)
        return unavailable, step_retry_after

    def workers(self) -> int:
        base = max(1, getattr(self.client, "total_slots", 1)) if getattr(self.client, "members", None) else 1
        if any(j.get("kind") == "cod3_oracle" for j in self.store.open_jobs()):
            from . import consoles
            n_units = len(consoles.ConsoleFleet(self.s).units(enabled_only=True))
            return max(3, base, n_units + 1)
        return base

    def run(self, once=False, idle_seconds=30, max_steps=0):
        if killswitch.is_engaged(self.s):
            self.log(f"{now()} Master Killswitch ON ({killswitch.reason(self.s)}); refusing to start queue")
            return 0
        self.lock = RunnerLock(self.store.lock_file, stale_seconds=stale_after(self.s))
        self.lock.acquire()
        self.store.stop_file.unlink(missing_ok=True)
        if self.workers() > 1:
            try:
                return self._run_parallel(self.workers(), once, idle_seconds, max_steps)
            finally:
                self.lock.release()
        steps = 0
        try:
            while True:
                if killswitch.is_engaged(self.s):
                    self.log(f"{now()} Master Killswitch ON ({killswitch.reason(self.s)}); exiting cleanly")
                    return steps
                if self.store.stop_file.exists():
                    self.store.stop_file.unlink(missing_ok=True)
                    self.log(f"{now()} stop requested; exiting")
                    return steps
                self._maybe_reload_settings()
                killed_cids = set(killswitch.engaged_consoles(self.s))
                open_cands = []
                cand_assign: dict[str, set[str]] = {}
                for j in self.store.open_jobs():
                    asgn = _assign_job_consoles(self.s, j, busy_consoles=set(), killed_consoles=killed_cids)
                    if asgn is not None:
                        open_cands.append(j)
                        cand_assign[j["id"]] = asgn
                job = pick_next_for_client(open_cands, self.last_track, self.client, self.s.chars_per_token)
                if job is not None:
                    asgn = cand_assign.get(job["id"], set())
                    if len(asgn) == 1 and isinstance(job.get("state"), dict):
                        job["state"]["assigned_console_id"] = next(iter(asgn))
                if job is None:
                    if once:
                        return steps
                    self._wait(idle_seconds)
                    continue
                self.last_track = job["track"]
                self.lock.beat(force=True)
                was_unavailable, step_retry_after = self.run_one_step(job)
                steps += 1
                self.lock.beat(force=True)
                if max_steps and steps >= max_steps:
                    return steps
                if was_unavailable:
                    with self._state_lock:
                        unavail_cnt = self.unavailable
                    if once and unavail_cnt >= self.MAX_UNAVAILABLE_ONCE:
                        self.log(
                            f"{now()} the server has been unavailable {unavail_cnt} times in a row; "
                            "stopping (jobs keep their place: run again when the server is back)"
                        )
                        return steps
                    wait = step_retry_after or min(600, 15 * 2 ** (unavail_cnt - 1))
                    self.log(f"{now()} server unavailable; trying again in {wait} s")
                    self._wait(wait)
                else:
                    self._wait(self.s.pause_seconds)
        finally:
            self.lock.release()

    def _run_parallel(self, count, once, idle_seconds, max_steps):
        guard, stop, wake = threading.Lock(), threading.Event(), threading.Event()
        busy, busy_consoles, steps = set(), set(), [0]

        def stop_asked():
            if killswitch.is_engaged(self.s) or self.store.stop_file.exists():
                if not stop.is_set():
                    why = killswitch.reason(self.s) if killswitch.is_engaged(self.s) else "stop requested"
                    self.log(f"{now()} {why}; exiting after the calls in flight")
                stop.set()
                wake.set()
            return stop.is_set()

        def worker():
            unavailable = 0
            while not stop_asked():
                self._maybe_reload_settings()
                assigned_units: set[str] = set()
                with guard:
                    killed_cids = set(killswitch.engaged_consoles(self.s))
                    candidates = []
                    cand_assign: dict[str, set[str]] = {}
                    for j in self.store.open_jobs(exclude_ids=busy):
                        if j["id"] in busy:
                            continue
                        asgn = _assign_job_consoles(self.s, j, busy_consoles=busy_consoles, killed_consoles=killed_cids)
                        if asgn is not None:
                            candidates.append(j)
                            cand_assign[j["id"]] = asgn
                    job = pick_next_for_client(candidates, self.last_track, self.client, self.s.chars_per_token)
                    if job is not None:
                        assigned_units = cand_assign.get(job["id"], set())
                        if len(assigned_units) == 1 and isinstance(job.get("state"), dict):
                            job["state"]["assigned_console_id"] = next(iter(assigned_units))
                        busy.add(job["id"])
                        busy_consoles.update(assigned_units)
                        self.last_track = job["track"]
                    elif once and not busy:
                        stop.set()
                        wake.set()
                if job is None:
                    wake.wait(min(idle_seconds, 2.0) if not once else 0.2)
                    wake.clear()
                    continue
                try:
                    was_unavailable, step_retry_after = self.run_one_step(job)
                finally:
                    with guard:
                        busy.discard(job["id"])
                        busy_consoles.difference_update(assigned_units)
                        wake.set()
                steps[0] += 1
                if max_steps and steps[0] >= max_steps:
                    stop.set()
                    wake.set()
                if was_unavailable:
                    unavailable += 1
                    if once and unavailable >= self.MAX_UNAVAILABLE_ONCE:
                        self.log(
                            f"{now()} no server has been free {unavailable} times in a row; stopping this "
                            "worker (jobs keep their place)"
                        )
                        return
                    wait = step_retry_after or min(600, 15 * 2 ** (unavailable - 1))
                    self.log(f"{now()} no server free; this worker tries again in {wait} s")
                    stop.wait(wait)
                else:
                    unavailable = 0
                    stop.wait(self.s.pause_seconds)

        self.log(f"{now()} {count} workers: one job per free server slot")
        threads = [
            threading.Thread(target=worker, name=f"garlic-queue-worker-{i + 1}", daemon=True)
            for i in range(count)
        ]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            if self.lock:
                self.lock.beat()
            stop_asked()
            for t in threads:
                t.join(timeout=0.5)
        if self.store.stop_file.exists() and not killswitch.is_engaged(self.s):
            self.store.stop_file.unlink(missing_ok=True)
        return steps[0]

    def _wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.store.stop_file.exists() and not killswitch.is_engaged(self.s):
            if self.lock:
                self.lock.beat()
            self.sleep(min(1.0, max(0.0, end - time.monotonic())))


# --- garlic-queue opt-in workflow hooks ---
def prepare_workflow_job(job, *, upstream_records=None):
    return workflow_hooks.prepare_job(job, upstream_records=upstream_records)


def finalize_workflow_report(
    report_text,
    plan,
    *,
    console_states=None,
    executed_on=None,
    verified=None,
    broken=None,
    not_assessed=None,
    notes=None,
    human_check_needed=None,
):
    return workflow_hooks.finalize_report(
        report_text,
        plan,
        console_states=console_states,
        executed_on=executed_on,
        verified=verified,
        broken=broken,
        not_assessed=not_assessed,
        notes=notes,
        human_check_needed=human_check_needed,
    )


def push_queue_files(job_store, paths, *, default_server=None):
    """Load one or more JSON job/queue files and push every job into `job_store`.

    Each JSON file may be:
      - a single job object: {"kind": "qa", "prompt": "..."}
      - a JSON array of job objects: [{...}, {...}]
      - a queue bundle object: {"track": "...", "priority": 0, "jobs": [{...}, ...]}
    """
    added = []
    for raw_path in paths:
        path = Path(raw_path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        bundle_track = "main"
        bundle_priority = 0
        bundle_server = None
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
            items = payload["jobs"]
            bundle_track = str(payload.get("track") or "main")
            bundle_priority = int(payload.get("priority") or 0)
            bundle_server = payload.get("server")
        elif isinstance(payload, dict):
            items = [payload]
        else:
            raise ValueError(f"{path.name}: expected a JSON object or list of jobs")

        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"{path.name} item #{idx + 1}: expected a JSON object")
            spec = dict(item)
            kind = str(spec.pop("kind", "") or ("qa" if "prompt" in spec else "")).strip()
            if not kind:
                raise ValueError(f"{path.name} item #{idx + 1}: missing 'kind'")
            track = str(spec.pop("track", bundle_track) or "main")
            priority = int(spec.pop("priority", bundle_priority) or 0)
            if not spec.get("server"):
                if bundle_server:
                    spec["server"] = bundle_server
                elif default_server:
                    spec["server"] = default_server
            added.append(job_store.add(kind, spec, track=track, priority=priority))
    return added

