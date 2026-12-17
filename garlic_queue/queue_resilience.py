"""Crash-safe persistence, PID-aware runner locks, job leases, and startup recovery for garlic-queue."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import time
from typing import Any, Callable, Mapping

FINISHED = ("done", "unsure", "too large", "failed", "cancelled")
ACTIVE_TRANSIENT = ("answering", "working", "cancelling")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class AtomicJsonStore:
    @staticmethod
    def write_text(path: Path, text: str, *, keep_backup: bool = True) -> None:
        path = Path(path)
        if path.is_symlink():
            raise RuntimeError(f"Refusing to write through symlink: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)

        if keep_backup and path.is_file() and not path.is_symlink():
            bak = path.with_name(path.name + ".bak")
            try:
                bak_tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.bak.tmp")
                bak_tmp.write_bytes(path.read_bytes())
                os.replace(bak_tmp, bak)
            except OSError:
                pass

        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            for attempt in range(50):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == 49:
                        raise
                    time.sleep(0.05)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    @classmethod
    def read_json_with_recovery(cls, path: Path) -> tuple[dict[str, Any] | None, bool]:
        path = Path(path)
        try:
            return json.loads(path.read_text(encoding="utf-8")), False
        except (OSError, ValueError):
            bak = path.with_name(path.name + ".bak")
            if bak.is_file() and not bak.is_symlink():
                try:
                    data = json.loads(bak.read_text(encoding="utf-8"))
                    cls.write_text(path, json.dumps(data, indent=1), keep_backup=False)
                    return data, True
                except (OSError, ValueError):
                    return None, False
            return None, False


class ProcessAwareRunnerLock:
    def __init__(self, path: str | Path, stale_seconds: int = 600) -> None:
        self.path = Path(path)
        self.stale = max(30, int(stale_seconds))
        self.token = secrets.token_hex(12)
        self.host = socket.gethostname()
        self.pid = os.getpid()
        self.last_beat = 0.0

    def _read_holder(self) -> dict[str, Any] | None:
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            if raw.startswith("{"):
                return json.loads(raw)
            return {"token": raw, "pid": 0, "host": ""}
        except (OSError, ValueError):
            return None

    def _is_stale_or_dead(self) -> bool:
        try:
            age = time.time() - self.path.stat().st_mtime
        except FileNotFoundError:
            return True
        if age >= self.stale:
            return True
        holder = self._read_holder()
        if holder and holder.get("host") == self.host and isinstance(holder.get("pid"), int):
            if holder["pid"] > 0 and not pid_is_alive(holder["pid"]):
                return True
        return False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"token": self.token, "pid": self.pid, "host": self.host, "started": utc_now()}
        )
        for _ in range(3):
            try:
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(self.path, flags, 0o600)
            except FileExistsError:
                if not self._is_stale_or_dead():
                    raise RuntimeError(
                        "another live runner is working on this data folder. Stop it first with: garlic-queue stop"
                    ) from None
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            self.last_beat = time.monotonic()
            return
        raise RuntimeError("could not take the runner lock; try again")

    def owned(self) -> bool:
        holder = self._read_holder()
        return bool(holder and holder.get("token") == self.token)

    def beat(self, force: bool = False, *, heartbeat_seconds: int = 30) -> None:
        if not force and (time.monotonic() - self.last_beat) < heartbeat_seconds:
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


@dataclass
class RecoveryReport:
    requeued_orphans: list[str]
    cancelled_orphans: list[str]
    restored_from_backup: list[str]
    cyclic_failed: list[str]


class QueueRecoveryManager:
    @staticmethod
    def acquire_lease(job: dict[str, Any], owner_token: str, lease_seconds: int) -> None:
        now_ts = time.time()
        job["status"] = "answering"
        job["lease_owner"] = owner_token
        job["lease_until"] = now_ts + max(30, int(lease_seconds))
        job["held_until"] = job["lease_until"]
        job["attempt_id"] = secrets.token_hex(6)
        job["checkpoint_seq"] = int(job.get("checkpoint_seq") or 0) + 1

    @staticmethod
    def renew_lease(job: dict[str, Any], owner_token: str, lease_seconds: int) -> None:
        if job.get("lease_owner") == owner_token and job.get("status") == "answering":
            job["lease_until"] = time.time() + max(30, int(lease_seconds))
            job["held_until"] = job["lease_until"]

    @staticmethod
    def release_lease(job: dict[str, Any]) -> None:
        job.pop("lease_owner", None)
        job.pop("lease_until", None)
        job.pop("held_until", None)

    @classmethod
    def recover_on_startup(
        cls,
        store: Any,
        *,
        current_owner: str = "",
        log: Callable[[str], None] = lambda _m: None,
    ) -> RecoveryReport:
        requeued: list[str] = []
        cancelled: list[str] = []
        restored: list[str] = []
        cyclic: list[str] = []
        now_ts = time.time()

        if store.jobs.is_dir():
            for p in sorted(store.jobs.glob("*.json")):
                _, was_restored = AtomicJsonStore.read_json_with_recovery(p)
                if was_restored:
                    restored.append(p.stem)
                    log(f"{utc_now()} recovered corrupt job file {p.name} from backup")

        all_jobs = store.all()
        by_id = {j["id"]: j for j in all_jobs}

        for job in all_jobs:
            st = job.get("status")
            if st not in ACTIVE_TRANSIENT:
                continue
            lease_owner = job.get("lease_owner")
            lease_until = float(job.get("lease_until") or job.get("held_until") or 0.0)
            if lease_owner and lease_owner != current_owner and lease_until > now_ts:
                continue
            cls.release_lease(job)
            if st == "cancelling" or store.cancel_requested(job["id"]):
                store.apply_cancel(job)
                job["status"] = "cancelled"
                store.save(job)
                cancelled.append(job["id"])
            else:
                job["status"] = "queued"
                job["resumed_count"] = int(job.get("resumed_count") or 0) + 1
                job["error"] = "recovered after interrupted run; resuming from last checkpoint"
                store.save(job)
                requeued.append(job["id"])

        for job in all_jobs:
            if job.get("status") in FINISHED:
                continue
            if cls._has_dep_cycle(job["id"], by_id):
                job["status"] = "failed"
                job["error"] = "circular depends_on dependency detected"
                store.save(job)
                store.write_report(job)
                cyclic.append(job["id"])

        return RecoveryReport(requeued, cancelled, restored, cyclic)

    @staticmethod
    def _has_dep_cycle(start_id: str, by_id: Mapping[str, dict[str, Any]]) -> bool:
        visited: set[str] = set()
        stack = list((by_id.get(start_id) or {}).get("depends_on") or ())
        while stack:
            cur = stack.pop()
            if cur == start_id:
                return True
            if cur in visited:
                continue
            visited.add(cur)
            node = by_id.get(cur)
            if node:
                stack.extend(node.get("depends_on") or ())
        return False
