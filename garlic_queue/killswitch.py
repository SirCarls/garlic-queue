"""Unified, fail-closed, OOP Emergency Master Killswitch for Garlic Queue & Garlic Suite.

Standard-library only (Python 3.11+). Drop-in replacement for both:
  - garlic_queue/killswitch.py (module-level functions + KillswitchEngaged)
  - garlic_suite/core/killswitch.py (MasterKillSwitch + scrub_bytes + CLI)
"""
from __future__ import annotations

import argparse
import ctypes
import functools
import gc
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Protocol, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

TRUTHY_ENV_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on", "stop"})
DEFAULT_ENV_VARS: tuple[str, ...] = ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF")
MAX_SENTINEL_READ_BYTES = 16_384


def scrub_bytes(buf: bytearray) -> None:
    """Best-effort in-place zeroing of mutable secret byte buffers."""
    for i in range(len(buf)):
        buf[i] = 0


def default_user_sentinel_path() -> Path:
    """Cross-platform user-level SUITE_OFF.flag location."""
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "garlic-queue" / "SUITE_OFF.flag"
    return Path.home() / ".config" / "garlic-queue" / "SUITE_OFF.flag"


class KillswitchEngaged(RuntimeError):
    """Raised whenever an operation is attempted while Master Killswitch is engaged."""

    def __init__(self, message: str, *, status: KillswitchStatus | None = None) -> None:
        super().__init__(message)
        self.status = status


class KillswitchState(str, Enum):
    ARMED = "ok"
    ENGAGED = "kill"


@dataclass(frozen=True)
class TriggerMatch:
    """Single active trigger explaining why the killswitch is engaged."""
    kind: str
    source: str
    reason: str = ""


@dataclass(frozen=True)
class KillswitchStatus:
    """Immutable snapshot of the killswitch state."""
    engaged: bool
    state: KillswitchState
    reason: str
    triggers: tuple[TriggerMatch, ...]
    sentinel_files: dict[str, str] = field(default_factory=dict)
    hook_errors: tuple[str, ...] = ()

    @property
    def sources(self) -> list[str]:
        return [t.source for t in self.triggers]

    def to_dict(self) -> dict[str, Any]:
        """Backwards-compatible dict matching garlic_queue.killswitch.status()."""
        out: dict[str, Any] = {
            "engaged": self.engaged,
            "state": self.state.value,
            "reason": self.reason if self.engaged else "",
            "sources": self.sources,
            "master_off_file": self.sentinel_files.get("master_off", ""),
            "suite_off_file": self.sentinel_files.get("suite_off", ""),
            "suite_master_file": self.sentinel_files.get("suite_master", ""),
            "user_off_file": self.sentinel_files.get("user_off", ""),
            "portable_off_file": self.sentinel_files.get("portable_off", ""),
        }
        if self.hook_errors:
            out["hook_errors"] = list(self.hook_errors)
        return out


class KillswitchSource(Protocol):
    """Contract for any pluggable killswitch trigger source."""
    name: str

    def check(self) -> TriggerMatch | None: ...
    def engage(self, payload_text: str, reason: str) -> None: ...
    def clear(self) -> bool: ...


class LocalLatchSource:
    """Thread-safe in-process latch with a threading.Event for cooperative cancellation."""

    def __init__(self) -> None:
        self.name = "local"
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._reason = ""

    @property
    def event(self) -> threading.Event:
        return self._event

    def check(self) -> TriggerMatch | None:
        if not self._event.is_set():
            return None
        with self._lock:
            why = self._reason or "In-process killswitch engaged"
        return TriggerMatch(kind="local", source="local:in_process", reason=why)

    def engage(self, payload_text: str, reason: str) -> None:
        with self._lock:
            if not self._event.is_set() or not self._reason:
                self._reason = reason
            self._event.set()

    def clear(self) -> bool:
        with self._lock:
            was_set = self._event.is_set()
            self._reason = ""
            self._event.clear()
            return was_set


class EnvVarSource:
    """Read-only trigger watching a single environment variable."""

    def __init__(self, var_name: str, truthy: frozenset[str] = TRUTHY_ENV_VALUES) -> None:
        self.name = f"env:{var_name}"
        self.var_name = var_name
        self._truthy = truthy

    def check(self) -> TriggerMatch | None:
        val = os.environ.get(self.var_name, "").strip().lower()
        if val in self._truthy:
            return TriggerMatch(
                kind="env",
                source=self.name,
                reason=f"Environment variable {self.var_name}={val} is set",
            )
        return None

    def engage(self, payload_text: str, reason: str) -> None:
        return None

    def clear(self) -> bool:
        return False


class FileSentinelSource:
    """Symlink-safe, 0600, fsync'd, Windows-retry atomic sentinel file."""

    def __init__(
        self,
        key: str,
        path: Path,
        *,
        write_on_engage: bool = True,
        clear_on_reset: bool = True,
        ignore_io_errors: bool = False,
        static_content: str | None = None,
    ) -> None:
        self.name = key
        self.path = path
        self.write_on_engage = write_on_engage
        self.clear_on_reset = clear_on_reset
        self.ignore_io_errors = ignore_io_errors
        self.static_content = static_content

    @staticmethod
    def atomic_write_0600(path: Path, text: str) -> None:
        if path.is_symlink():
            raise RuntimeError(f"Refusing to write killswitch sentinel through symlink: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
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
            for attempt in range(15):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == 14:
                        raise
                    time.sleep(0.03)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _read_reason(self) -> str:
        try:
            flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(self.path, flags)
            with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.read(MAX_SENTINEL_READ_BYTES).strip()
        except OSError:
            return f"Stop flag present ({self.path.name})"
        if raw.startswith("{"):
            try:
                data = json.loads(raw)
                why = str(data.get("reason") or "").strip()
                if why:
                    return why
            except ValueError:
                pass
        if raw:
            return raw.splitlines()[0][:160]
        return f"Stop flag present ({self.path.name})"

    def check(self) -> TriggerMatch | None:
        try:
            if not self.path.is_file() or self.path.is_symlink():
                return None
        except OSError:
            return None
        return TriggerMatch(kind="file", source=str(self.path), reason=self._read_reason())

    def engage(self, payload_text: str, reason: str) -> None:
        if not self.write_on_engage:
            return
        body = self.static_content if self.static_content is not None else payload_text
        try:
            self.atomic_write_0600(self.path, body)
        except OSError:
            if not self.ignore_io_errors:
                raise

    def clear(self) -> bool:
        if not self.clear_on_reset:
            return False
        try:
            if self.path.is_file() and not self.path.is_symlink():
                self.path.unlink(missing_ok=True)
                return True
        except OSError:
            if not self.ignore_io_errors:
                raise
        return False


class ShutdownHookRegistry:
    """Thread-safe, deduplicated shutdown hook registry that fires once per trip."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._hooks: list[Callable[[], None]] = []
        self._tripped = False

    def register(self, fn: Callable[[], None]) -> None:
        with self._lock:
            if fn not in self._hooks:
                self._hooks.append(fn)

    def unregister(self, fn: Callable[[], None]) -> bool:
        with self._lock:
            try:
                self._hooks.remove(fn)
                return True
            except ValueError:
                return False

    def fire_once(self) -> tuple[str, ...]:
        with self._lock:
            if self._tripped:
                return ()
            self._tripped = True
            snapshot = list(self._hooks)
        errors: list[str] = []
        for fn in snapshot:
            try:
                fn()
            except Exception as exc:
                errors.append(f"{getattr(fn, '__name__', repr(fn))}: {exc}")
        return tuple(errors)

    def rearm(self) -> None:
        with self._lock:
            self._tripped = False


def _abort_handle(handle: Any) -> None:
    """Best-effort immediate teardown of an active HTTP response, FTP client, socket, subprocess, or callable."""
    if handle is None:
        return
    try:
        # 1. subprocess.Popen-like process
        if hasattr(handle, "terminate") and hasattr(handle, "poll"):
            if handle.poll() is None:
                try:
                    handle.terminate()
                except OSError:
                    pass
                try:
                    handle.wait(timeout=1.0)
                except Exception:  # noqa: BLE001
                    try:
                        handle.kill()
                    except OSError:
                        pass
            return
        # 2. ftplib.FTP-like client: shut down underlying socket first so a blocked STOR/connect breaks immediately
        sock = getattr(handle, "sock", None)
        if sock is not None and hasattr(sock, "close"):
            try:
                if hasattr(sock, "shutdown"):
                    sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        # 3. urllib / http.client response: close raw socket if accessible
        fp = getattr(handle, "fp", None)
        raw = getattr(fp, "raw", None) if fp is not None else None
        raw_sock = getattr(raw, "_sock", None) if raw is not None else None
        if raw_sock is not None and hasattr(raw_sock, "close"):
            try:
                if hasattr(raw_sock, "shutdown"):
                    raw_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                raw_sock.close()
            except OSError:
                pass
        # 4. Plain socket
        if isinstance(handle, socket.socket):
            try:
                handle.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                handle.close()
            except OSError:
                pass
            return
        # 5. Generic close / abort / cancel methods
        for meth in ("close", "abort", "cancel"):
            fn = getattr(handle, meth, None)
            if callable(fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
                return
        # 6. Plain callable
        if callable(handle):
            handle()
    except Exception:  # noqa: BLE001
        pass


class ActiveTransferRegistry:
    """Process-wide thread-safe tracker for active HTTP, FTP, socket, and subprocess handles."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active: dict[int, tuple[Any, str, str, str]] = {}

    def register(self, handle: Any, *, label: str = "", kind: str = "io", console_id: str = "") -> int:
        token = id(handle)
        cid = str(console_id or "").strip().lower()
        with self._lock:
            self._active[token] = (handle, str(label or ""), str(kind or "io"), cid)
        return token

    def unregister(self, handle_or_token: Any) -> None:
        token = handle_or_token if isinstance(handle_or_token, int) else id(handle_or_token)
        with self._lock:
            self._active.pop(token, None)

    def count(self, console_id: str = "") -> int:
        cid = str(console_id or "").strip().lower()
        with self._lock:
            if not cid:
                return len(self._active)
            return sum(1 for _h, _l, _k, c in self._active.values() if c == cid)

    def abort_console(self, console_id: str) -> int:
        cid = str(console_id or "").strip().lower()
        if not cid:
            return 0
        matched: list[Any] = []
        with self._lock:
            for tok, (handle, _label, _kind, c) in list(self._active.items()):
                if c == cid:
                    matched.append(handle)
                    self._active.pop(tok, None)
        for handle in matched:
            _abort_handle(handle)
        return len(matched)

    def abort_all(self) -> int:
        with self._lock:
            items = list(self._active.values())
            self._active.clear()
        aborted = 0
        for handle, _label, _kind, _cid in items:
            _abort_handle(handle)
            aborted += 1
        return aborted


_TRANSFERS = ActiveTransferRegistry()
_MEM_LOCK = threading.RLock()
_MEM_RELEASERS: list[Callable[[], None]] = []


def register_transfer(handle: Any, *, label: str = "", kind: str = "io", console_id: str = "") -> int:
    """Register an active HTTP, FTP, socket, or subprocess handle so Killswitch can abort it immediately."""
    return _TRANSFERS.register(handle, label=label, kind=kind, console_id=console_id)


def unregister_transfer(handle_or_token: Any) -> None:
    """Unregister a completed transfer handle."""
    _TRANSFERS.unregister(handle_or_token)


def active_transfer_count(console_id: str = "") -> int:
    """Return number of currently tracked active transfers (optionally filtered to one console)."""
    return _TRANSFERS.count(console_id=console_id)


def abort_console_transfers(console_id: str) -> int:
    """Immediately close/terminate all tracked HTTP, FTP, socket, and subprocess transfers for one console."""
    return _TRANSFERS.abort_console(console_id)


def abort_all_transfers() -> int:
    """Immediately close/terminate all tracked HTTP, FTP, socket, and subprocess transfers."""
    return _TRANSFERS.abort_all()


@contextmanager
def track_transfer(
    handle: Any,
    *,
    label: str = "",
    kind: str = "io",
    settings: Any = None,
    console_id: str = "",
) -> Iterator[Any]:
    """Track an active transfer handle for the duration of a block, failing closed if Killswitch is already ON."""
    if console_id:
        assert_console_active(settings, console_id, label or f"{kind} transfer")
    elif settings is not None:
        assert_active(settings, label or f"{kind} transfer")
    elif is_engaged(None):
        assert_active(None, label or f"{kind} transfer")
    token = register_transfer(handle, label=label, kind=kind, console_id=console_id)
    try:
        yield handle
    finally:
        unregister_transfer(token)


def register_memory_releaser(fn: Callable[[], None]) -> None:
    """Register a cache/buffer cleanup callback invoked when Killswitch engages."""
    with _MEM_LOCK:
        if fn not in _MEM_RELEASERS:
            _MEM_RELEASERS.append(fn)


def release_memory() -> dict[str, Any]:
    """Clear registered in-memory caches, run full GC, and return freed heap pages to the OS."""
    with _MEM_LOCK:
        callbacks = list(_MEM_RELEASERS)
    released = 0
    for fn in callbacks:
        try:
            fn()
            released += 1
        except Exception:  # noqa: BLE001
            pass
    collected = 0
    for gen in (0, 1, 2):
        try:
            collected += gc.collect(gen)
        except Exception:  # noqa: BLE001
            pass
    trimmed = False
    if os.name == "posix":
        try:
            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim.argtypes = [ctypes.c_size_t]
            libc.malloc_trim.restype = ctypes.c_int
            trimmed = bool(libc.malloc_trim(0))
        except Exception:  # noqa: BLE001
            trimmed = False
    elif os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            proc = k32.GetCurrentProcess()
            trimmed = bool(k32.SetProcessWorkingSetSize(proc, ctypes.c_size_t(-1), ctypes.c_size_t(-1)))
        except Exception:  # noqa: BLE001
            trimmed = False
    return {
        "released_caches": released,
        "gc_collected": collected,
        "malloc_trimmed": trimmed,
    }


class MasterKillSwitch:
    """Coordinates an atomic, thread-safe, cross-process Master OFF switch."""

    _SHARED_LOCK = threading.RLock()
    _SHARED_INSTANCES: dict[tuple[Path, Path | None], MasterKillSwitch] = {}

    def __init__(
        self,
        suite_root: str | Path | None = None,
        filename: str = "GARLIC_MASTER_OFF",
        *,
        data_dir: str | Path | None = None,
        user_sentinel_path: str | Path | None = None,
        env_vars: Iterable[str] = DEFAULT_ENV_VARS,
    ) -> None:
        self._lock = threading.RLock()
        self.suite_root = (
            Path(suite_root).resolve()
            if suite_root is not None
            else Path(__file__).resolve().parent.parent
        )
        self.data_dir = Path(data_dir).resolve() if data_dir is not None else None
        self.sentinel_path = self.suite_root / filename
        self.compat_root_flag = self.suite_root / "SUITE_OFF.flag"
        self.portable_flag = self.suite_root / ".garlic_portable" / "state" / "SUITE_OFF.flag"
        self.user_sentinel_path = (
            Path(user_sentinel_path).expanduser().resolve()
            if user_sentinel_path is not None
            else default_user_sentinel_path()
        )

        self._local = LocalLatchSource()
        self._hooks = ShutdownHookRegistry()
        self._env_sources: list[EnvVarSource] = [EnvVarSource(v) for v in env_vars]
        self._file_sources: dict[str, FileSentinelSource] = {}

        if self.data_dir is not None:
            self._file_sources["master_off"] = FileSentinelSource(
                "master_off", self.data_dir / "MASTER_OFF"
            )
            self._queue_stop = FileSentinelSource(
                "queue_stop", self.data_dir / "STOP", static_content="killswitch\n"
            )
        else:
            self._queue_stop = None

        self._file_sources["suite_off"] = FileSentinelSource("suite_off", self.compat_root_flag)
        self._file_sources["suite_master"] = FileSentinelSource("suite_master", self.sentinel_path)
        self._file_sources["portable_off"] = FileSentinelSource(
            "portable_off",
            self.portable_flag,
            write_on_engage=False,
            clear_on_reset=True,
            ignore_io_errors=True,
        )
        self._file_sources["user_off"] = FileSentinelSource(
            "user_off",
            self.user_sentinel_path,
            write_on_engage=False,
            clear_on_reset=False,
            ignore_io_errors=True,
        )

    @classmethod
    def shared(
        cls,
        suite_root: str | Path | None = None,
        *,
        data_dir: str | Path | None = None,
    ) -> MasterKillSwitch:
        root = Path(suite_root).resolve() if suite_root is not None else Path(__file__).resolve().parent.parent
        ddir = Path(data_dir).resolve() if data_dir is not None else None
        key = (root, ddir)
        with cls._SHARED_LOCK:
            inst = cls._SHARED_INSTANCES.get(key)
            if inst is None:
                inst = cls(suite_root=root, data_dir=ddir)
                cls._SHARED_INSTANCES[key] = inst
            return inst

    @classmethod
    def from_settings(cls, settings: Any = None, *, include_user_flag: bool = False) -> MasterKillSwitch:
        data_path: Path | None = None
        home_path: Path | None = None
        if settings is not None:
            if getattr(settings, "data_path", None) is not None:
                data_path = Path(settings.data_path)
            if getattr(settings, "base_dir", ""):
                home_path = Path(settings.base_dir)
        try:
            from . import config  # type: ignore[import-not-found]
            if data_path is None:
                data_path = Path(config.default_data_path())
            if home_path is None and config.app_home() is not None:
                home_path = Path(config.app_home())
        except (ImportError, AttributeError):
            pass
        resolved_home = home_path if home_path is not None else Path(__file__).resolve().parent.parent
        user_flag = default_user_sentinel_path() if include_user_flag else (resolved_home / "SUITE_OFF.flag")
        return cls(suite_root=resolved_home, data_dir=data_path, user_sentinel_path=user_flag)

    @property
    def stop_event(self) -> threading.Event:
        return self._local.event

    def register_shutdown_hook(self, fn: Callable[[], None]) -> None:
        self._hooks.register(fn)

    def unregister_shutdown_hook(self, fn: Callable[[], None]) -> bool:
        return self._hooks.unregister(fn)

    def install_signal_handlers(self, *, chain_previous: bool = False) -> None:
        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            prev = signal.getsignal(sig)

            def _make_handler(previous: Any) -> Callable[[int, Any], None]:
                def _handler(signum: int, frame: Any) -> None:
                    self._local.engage("", f"signal_{signum}")
                    self.engage(reason=f"signal_{signum}", write_sentinel=True)
                    if chain_previous and callable(previous):
                        previous(signum, frame)
                return _handler

            try:
                signal.signal(sig, _make_handler(prev))
            except (ValueError, OSError):
                pass

    def _all_check_sources(self) -> list[KillswitchSource]:
        return [self._local, *self._env_sources, *self._file_sources.values()]

    def active_triggers(self) -> tuple[TriggerMatch, ...]:
        matches: list[TriggerMatch] = []
        seen_sources: set[str] = set()
        for src in self._all_check_sources():
            hit = src.check()
            if hit is not None and hit.source not in seen_sources:
                seen_sources.add(hit.source)
                matches.append(hit)
        return tuple(matches)

    def is_engaged(self) -> bool:
        return bool(self.active_triggers())

    is_off = is_engaged

    def reason(self) -> str:
        triggers = self.active_triggers()
        return triggers[0].reason if triggers else ""

    def status(self, *, hook_errors: tuple[str, ...] = ()) -> KillswitchStatus:
        triggers = self.active_triggers()
        engaged = bool(triggers)
        return KillswitchStatus(
            engaged=engaged,
            state=KillswitchState.ENGAGED if engaged else KillswitchState.ARMED,
            reason=triggers[0].reason if engaged else "",
            triggers=triggers,
            sentinel_files={k: str(v.path) for k, v in self._file_sources.items()},
            hook_errors=hook_errors,
        )

    def engage(
        self,
        reason: str = "Master Killswitch engaged by user",
        write_sentinel: bool = True,
        *,
        by: str = "user",
        sync_user_flag: bool = False,
        extra_stop_files: Iterable[str | Path] = (),
    ) -> dict[str, Any]:
        clean_reason = str(reason or "Master Killswitch engaged").strip()[:200]
        payload = {
            "status": "OFF",
            "active_off": True,
            "reason": clean_reason,
            "by": str(by or "user")[:64],
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "updated_unix": time.time(),
        }
        serialized = json.dumps(payload, indent=2) + "\n"

        with self._lock:
            self._local.engage(serialized, clean_reason)
            if write_sentinel:
                for key, src in self._file_sources.items():
                    if key == "user_off":
                        if sync_user_flag:
                            FileSentinelSource(
                                "user_off", src.path, write_on_engage=True, ignore_io_errors=True
                            ).engage(serialized, clean_reason)
                        continue
                    src.engage(serialized, clean_reason)
                if self._queue_stop is not None:
                    self._queue_stop.engage(serialized, clean_reason)
                for extra in extra_stop_files:
                    FileSentinelSource(
                        "extra", Path(extra), ignore_io_errors=True, static_content="stop\n"
                    ).engage(serialized, clean_reason)

        aborted_transfers = abort_all_transfers()
        hook_errors = self._hooks.fire_once()
        mem_info = release_memory()
        st = self.status(hook_errors=hook_errors).to_dict()
        st.update({
            "status": "OFF",
            "active_off": True,
            "aborted_transfers": aborted_transfers,
            "memory_released": mem_info,
        })
        return st

    def reset(
        self,
        *,
        clear_user_flag: bool = False,
        extra_stop_files: Iterable[str | Path] = (),
    ) -> dict[str, Any]:
        removed: list[str] = []
        with self._lock:
            self._local.clear()
            self._hooks.rearm()
            for key, src in self._file_sources.items():
                if key == "user_off" and not clear_user_flag:
                    continue
                target = (
                    FileSentinelSource("user_off", src.path, clear_on_reset=True, ignore_io_errors=True)
                    if key == "user_off"
                    else src
                )
                if target.clear():
                    removed.append(str(src.path))
            if self._queue_stop is not None and self._queue_stop.clear():
                removed.append(str(self._queue_stop.path))
            for extra in extra_stop_files:
                extra_src = FileSentinelSource("extra", Path(extra), ignore_io_errors=True)
                if extra_src.clear():
                    removed.append(str(extra_src.path))

        st = self.status().to_dict()
        st.update({
            "status": "ARMED_READY" if not st["engaged"] else "OFF",
            "sentinel_removed": bool(removed),
            "removed": removed,
        })
        return st

    clear = reset

    def assert_active(self, action: str = "continue") -> None:
        st = self.status()
        if st.engaged:
            why = st.reason or "Master Killswitch is ON"
            raise KillswitchEngaged(
                f"Master Killswitch is ON - refused to {action} ({why}). "
                "Turn the Killswitch off from the Dashboard tab or run `garlic-queue killswitch off`.",
                status=st,
            )

    def assert_running(self) -> None:
        self.assert_active("run suite service")

    @contextmanager
    def guarded(self, action: str = "continue") -> Iterator[MasterKillSwitch]:
        self.assert_active(action)
        yield self

    def guard(self, action: str | None = None) -> Callable[[F], F]:
        def _decorator(fn: F) -> F:
            label = action or fn.__name__

            @functools.wraps(fn)
            def _wrapped(*args: Any, **kwargs: Any) -> Any:
                self.assert_active(label)
                return fn(*args, **kwargs)

            return _wrapped  # type: ignore[return-value]
        return _decorator


def sentinel_paths(settings: Any = None) -> tuple[Path, Path, Path]:
    ks = MasterKillSwitch.from_settings(settings)
    master = ks._file_sources.get("master_off")
    master_p = master.path if master is not None else (ks.suite_root / "MASTER_OFF")
    return master_p, ks.compat_root_flag, ks.sentinel_path


def active_sources(settings: Any = None) -> list[str]:
    return MasterKillSwitch.from_settings(settings).status().sources


def is_engaged(settings: Any = None) -> bool:
    return MasterKillSwitch.from_settings(settings).is_engaged()


def reason(settings: Any = None) -> str:
    return MasterKillSwitch.from_settings(settings).reason()


def status(settings: Any = None) -> dict[str, Any]:
    return MasterKillSwitch.from_settings(settings).status().to_dict()


def engage(
    settings: Any = None,
    *,
    why: str = "Master Killswitch engaged by user",
    by: str = "user",
    extra_stop_files: Iterable[str | Path] = (),
) -> dict[str, Any]:
    return MasterKillSwitch.from_settings(settings).engage(
        reason=why, by=by, extra_stop_files=extra_stop_files
    )


def clear(
    settings: Any = None,
    *,
    extra_stop_files: Iterable[str | Path] = (),
) -> dict[str, Any]:
    return MasterKillSwitch.from_settings(settings).reset(extra_stop_files=extra_stop_files)


def toggle(
    settings: Any = None,
    *,
    enabled: bool,
    why: str = "Master Killswitch toggled by user",
    by: str = "user",
    extra_stop_files: Iterable[str | Path] = (),
) -> dict[str, Any]:
    """Persistent toggle: enabled=True engages (persists sentinels, aborts transfers, frees RAM); False clears."""
    if enabled:
        return engage(settings, why=why, by=by, extra_stop_files=extra_stop_files)
    return clear(settings, extra_stop_files=extra_stop_files)


def assert_active(settings: Any = None, action: str = "continue") -> None:
    MasterKillSwitch.from_settings(settings).assert_active(action)


_SAFE_CONSOLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


def normalize_console_id(console_id: str) -> str:
    """Validate and normalize a console identifier for safe sentinel filenames."""
    cid = str(console_id or "").strip().lower()
    if not _SAFE_CONSOLE_ID_RE.fullmatch(cid):
        raise ValueError(f"Invalid console_id for killswitch: {console_id!r}")
    return cid


class ConsoleKillSwitch:
    """OOP per-console persistent Killswitch with fail-closed hierarchy under MasterKillSwitch.

    Persists across launches in `<data_dir>/console_killswitches/<console_id>.off`.
    Engaging aborts ONLY HTTP/FTP/TCP/subprocess transfers tagged for `console_id` and releases RAM,
    leaving other consoles and AI servers undisturbed.
    """

    def __init__(
        self,
        console_id: str,
        *,
        data_dir: str | Path,
        master: MasterKillSwitch | None = None,
    ) -> None:
        self.console_id = normalize_console_id(console_id)
        self.data_dir = Path(data_dir).resolve()
        self._master = master
        self._lock = threading.RLock()
        self.sentinel_path = self.data_dir / "console_killswitches" / f"{self.console_id}.off"
        self._file = FileSentinelSource(f"console:{self.console_id}", self.sentinel_path)
        self._local = LocalLatchSource()
        self._hooks = ShutdownHookRegistry()

    @classmethod
    def from_settings(cls, settings: Any, console_id: str) -> ConsoleKillSwitch:
        master = MasterKillSwitch.from_settings(settings)
        data_dir = master.data_dir if master.data_dir is not None else (master.suite_root / "data")
        return cls(console_id, data_dir=data_dir, master=master)

    def register_shutdown_hook(self, fn: Callable[[], None]) -> None:
        self._hooks.register(fn)

    def _individual_trigger(self) -> TriggerMatch | None:
        return self._local.check() or self._file.check()

    def is_individually_engaged(self) -> bool:
        return self._individual_trigger() is not None

    def is_engaged(self) -> bool:
        if self._individual_trigger() is not None:
            return True
        if self._master is not None and self._master.is_engaged():
            return True
        return False

    is_off = is_engaged

    def reason(self) -> str:
        hit = self._individual_trigger()
        if hit is not None:
            return hit.reason
        if self._master is not None and self._master.is_engaged():
            return self._master.reason() or "Master Killswitch is ON"
        return ""

    def status(self, *, hook_errors: tuple[str, ...] = ()) -> dict[str, Any]:
        indiv = self._individual_trigger()
        global_on = bool(self._master is not None and self._master.is_engaged())
        engaged = (indiv is not None) or global_on
        why = (
            indiv.reason
            if indiv is not None
            else (self._master.reason() if (global_on and self._master is not None) else "")
        )
        out: dict[str, Any] = {
            "console_id": self.console_id,
            "engaged": engaged,
            "individual": indiv is not None,
            "global_engaged": global_on,
            "state": KillswitchState.ENGAGED.value if engaged else KillswitchState.ARMED.value,
            "reason": why if engaged else "",
            "sentinel_file": str(self.sentinel_path),
        }
        if hook_errors:
            out["hook_errors"] = list(hook_errors)
        return out

    def engage(
        self,
        reason: str = "",
        *,
        by: str = "user",
        write_sentinel: bool = True,
    ) -> dict[str, Any]:
        clean_reason = str(reason or f"Console {self.console_id.upper()} Killswitch ON").strip()[:200]
        payload = {
            "status": "OFF",
            "console_id": self.console_id,
            "active_off": True,
            "reason": clean_reason,
            "by": str(by or "user")[:64],
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "updated_unix": time.time(),
        }
        serialized = json.dumps(payload, indent=2) + "\n"
        with self._lock:
            self._local.engage(serialized, clean_reason)
            if write_sentinel:
                self._file.engage(serialized, clean_reason)
        aborted = abort_console_transfers(self.console_id)
        hook_errors = self._hooks.fire_once()
        mem_info = release_memory()
        st = self.status(hook_errors=hook_errors)
        st.update({"aborted_transfers": aborted, "memory_released": mem_info})
        return st

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._local.clear()
            self._hooks.rearm()
            removed = self._file.clear()
        st = self.status()
        st["sentinel_removed"] = removed
        return st

    clear = reset

    def toggle(self, *, enabled: bool, reason: str = "", by: str = "user") -> dict[str, Any]:
        if enabled:
            return self.engage(reason=reason, by=by)
        return self.reset()

    def assert_active(self, action: str = "continue") -> None:
        st = self.status()
        if st["engaged"]:
            scope = f"Console {self.console_id.upper()} Killswitch" if st["individual"] else "Master Killswitch"
            why = st["reason"] or f"{scope} is ON"
            raise KillswitchEngaged(
                f"{scope} is ON - refused to {action} ({why}). "
                f"Toggle {self.console_id.upper()} ON from the Dashboard or Consoles tab to resume."
            )

    @contextmanager
    def guarded(self, action: str = "continue") -> Iterator[ConsoleKillSwitch]:
        self.assert_active(action)
        yield self

    def guard(self, action: str | None = None) -> Callable[[F], F]:
        def _decorator(fn: F) -> F:
            label = action or fn.__name__

            @functools.wraps(fn)
            def _wrapped(*args: Any, **kwargs: Any) -> Any:
                self.assert_active(label)
                return fn(*args, **kwargs)

            return _wrapped  # type: ignore[return-value]
        return _decorator


def console_killswitch(settings: Any, console_id: str) -> ConsoleKillSwitch:
    """Factory returning the OOP ConsoleKillSwitch for `console_id`."""
    return ConsoleKillSwitch.from_settings(settings, console_id)


def is_console_engaged(settings: Any, console_id: str) -> bool:
    return ConsoleKillSwitch.from_settings(settings, console_id).is_engaged()


def console_status(settings: Any, console_id: str) -> dict[str, Any]:
    return ConsoleKillSwitch.from_settings(settings, console_id).status()


def engage_console(
    settings: Any,
    console_id: str,
    *,
    why: str = "",
    by: str = "user",
) -> dict[str, Any]:
    return ConsoleKillSwitch.from_settings(settings, console_id).engage(reason=why, by=by)


def clear_console(settings: Any, console_id: str) -> dict[str, Any]:
    return ConsoleKillSwitch.from_settings(settings, console_id).reset()


def toggle_console(
    settings: Any,
    console_id: str,
    *,
    enabled: bool,
    why: str = "",
    by: str = "user",
) -> dict[str, Any]:
    return ConsoleKillSwitch.from_settings(settings, console_id).toggle(enabled=enabled, reason=why, by=by)


def assert_console_active(settings: Any, console_id: str, action: str = "continue") -> None:
    ConsoleKillSwitch.from_settings(settings, console_id).assert_active(action)


def engaged_consoles(settings: Any) -> list[str]:
    """List console_ids with an active individual persistent killswitch sentinel."""
    master = MasterKillSwitch.from_settings(settings)
    data_dir = master.data_dir if master.data_dir is not None else (master.suite_root / "data")
    ks_dir = data_dir / "console_killswitches"
    if not ks_dir.is_dir():
        return []
    found: list[str] = []
    for p in sorted(ks_dir.glob("*.off")):
        if p.is_file() and not p.is_symlink():
            found.append(p.stem)
    return found


def _self_test() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "suite"
        data = Path(td) / "data"
        user_flag = Path(td) / "user" / "SUITE_OFF.flag"
        ks = MasterKillSwitch(root, data_dir=data, user_sentinel_path=user_flag)

        assert not ks.is_engaged()
        trips: list[int] = []
        ks.register_shutdown_hook(lambda: trips.append(1))
        ks.engage(reason="self_test", by="selftest")
        ks.engage(reason="duplicate_trip")
        assert ks.is_engaged() and ks.stop_event.is_set()
        assert len(trips) == 1
        assert ks.reason() == "self_test"

        try:
            with ks.guarded("deploy"):
                raise AssertionError("Should have raised KillswitchEngaged")
        except KillswitchEngaged as exc:
            assert exc.status is not None and exc.status.engaged

        ks.reset()
        assert not ks.is_engaged() and not ks.stop_event.is_set()

        os.environ["GARLIC_MASTER_OFF"] = "off"
        try:
            assert not ks.is_engaged()
            os.environ["GARLIC_MASTER_OFF"] = "1"
            assert ks.is_engaged()
        finally:
            os.environ.pop("GARLIC_MASTER_OFF", None)

    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Control the global Master OFF switch.")
    parser.add_argument("action", choices=("status", "off", "reset"), default="status", nargs="?")
    parser.add_argument("--reason", default="cli_master_off")
    parser.add_argument("--root", default="")
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--global-flag", action="store_true", help="Also sync user-level SUITE_OFF.flag")
    parser.add_argument("--self-test", action="store_true", help="Run standalone self-test")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    ks = MasterKillSwitch(args.root or None, data_dir=args.data_dir or None)
    if args.action == "off":
        print(json.dumps(ks.engage(reason=args.reason, sync_user_flag=args.global_flag), indent=2))
    elif args.action == "reset":
        print(json.dumps(ks.reset(clear_user_flag=args.global_flag), indent=2))
    else:
        print(json.dumps(ks.status().to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
