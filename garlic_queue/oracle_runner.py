"""Multi-test, resumable, per-console-serialized oracle runner for garlic-queue."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
import json
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from . import console_ask, consoles, killswitch


@dataclass(frozen=True)
class OracleTestCase:
    """Single instruction test case for PS3, Xbox 360, or cross-console comparison."""

    test_id: str
    op: str
    operands: dict[str, str] = field(default_factory=dict)
    imm: list[int] | None = None
    on: str | None = None
    expected: dict[str, str] = field(default_factory=dict)
    tags: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], index: int = 0) -> OracleTestCase:
        tid = str(raw.get("test_id") or raw.get("id") or f"case-{index + 1:04d}").strip()
        if "request" in raw and not raw.get("op"):
            parsed = console_ask.parse_request(str(raw["request"]))
            return cls(
                test_id=tid,
                op=parsed["op"],
                operands=dict(parsed["operands"]),
                imm=parsed["imm"],
                on=raw.get("on") or parsed["on"],
                expected={str(k).lower(): str(v).strip().lower() for k, v in (raw.get("expected") or {}).items()},
                tags=tuple(str(t) for t in (raw.get("tags") or ())),
            )
        op = str(raw.get("op") or "").strip().lower()
        if not op:
            raise console_ask.RequestError(f"{tid}: missing 'op'")
        operands_raw = raw.get("operands") or {}
        if not isinstance(operands_raw, Mapping):
            raise console_ask.RequestError(f"{tid}: 'operands' must be a dict")
        parts = [op] + [f"{k}={v}" for k, v in operands_raw.items()]
        if raw.get("imm") is not None:
            imm_val = raw["imm"]
            imm_s = ",".join(str(x) for x in imm_val) if isinstance(imm_val, (list, tuple)) else str(imm_val)
            parts.append(f"imm={imm_s}")
        on_raw = str(raw.get("on") or "").strip().lower() or None
        if on_raw not in (None, "compare", "both"):
            parts.append(f"on={on_raw}")
        parsed = console_ask.parse_request(" ".join(parts))
        return cls(
            test_id=tid,
            op=parsed["op"],
            operands=dict(parsed["operands"]),
            imm=parsed["imm"],
            on=on_raw if on_raw in ("compare", "both") else parsed["on"],
            expected={str(k).lower(): str(v).strip().lower() for k, v in (raw.get("expected") or {}).items()},
            tags=tuple(str(t) for t in (raw.get("tags") or ())),
        )

    def to_request_text(self, target_console: str | None = None) -> str:
        parts = [self.op] + [f"{k}={v}" for k, v in self.operands.items()]
        if self.imm:
            parts.append("imm=" + ",".join(str(i) for i in self.imm))
        on = target_console or (self.on if self.on not in ("compare", "both") else None)
        if on:
            parts.append(f"on={on}")
        return " ".join(parts)


@dataclass
class OracleTestOutcome:
    test_id: str
    status: str
    consoles_used: list[str] = field(default_factory=list)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    mismatches: list[str] = field(default_factory=list)
    error: str | None = None
    elapsed_ms: int = 0
    retryable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ConsoleResourcePool:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def lock_for(self, console_name: str) -> threading.Lock:
        key = str(console_name or "default").strip().lower()
        with self._guard:
            if key not in self._locks:
                self._locks[key] = threading.Lock()
            return self._locks[key]


_GLOBAL_CONSOLE_POOL = ConsoleResourcePool()


def parse_multi_requests(answer: str, *, max_requests: int = 8) -> list[str]:
    if not answer or not answer.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in console_ask.REQUEST.finditer(answer):
        raw = " ".join(match.group(1).strip("`*_\"' ").split())[:400]
        if not raw:
            continue
        for chunk in (c.strip() for c in raw.split(";")):
            if chunk and chunk not in seen:
                seen.add(chunk)
                found.append(chunk)
                if len(found) >= max_requests:
                    return found
    return found


def _norm_hex(val: Any) -> str:
    s = str(val or "").strip().lower()
    if s.startswith("0x"):
        try:
            return hex(int(s, 16))
        except ValueError:
            return s
    return s


def _compare_replies(ps3_reply: Mapping[str, Any], x360_reply: Mapping[str, Any]) -> list[str]:
    diffs: list[str] = []
    for reg in ("vd", "fd", "rd", "cr", "xer", "fpscr", "vscr"):
        if reg in ps3_reply and reg in x360_reply:
            a, b = _norm_hex(ps3_reply[reg]), _norm_hex(x360_reply[reg])
            if a != b:
                diffs.append(f"{reg}: ps3={a} vs x360={b}")
    return diffs


def _check_expected(reply: Mapping[str, Any], expected: Mapping[str, str]) -> list[str]:
    mismatches: list[str] = []
    for reg, want in expected.items():
        got = reply.get(reg)
        if got is None:
            mismatches.append(f"{reg}: missing in reply (expected {want})")
        elif _norm_hex(got) != _norm_hex(want):
            mismatches.append(f"{reg}: got {_norm_hex(got)}, expected {_norm_hex(want)}")
    return mismatches


class MultiOracleRunner:
    def __init__(
        self,
        settings: Any,
        *,
        runner: Callable[..., tuple[int, str]] | None = None,
        environ: Mapping[str, str] | None = None,
        console_pool: ConsoleResourcePool | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.runner = runner or consoles.run_client
        self.environ = environ
        self.pool = console_pool or _GLOBAL_CONSOLE_POOL
        self.stop_event = stop_event or threading.Event()
        self.available = console_ask.usable(settings, environ)

    def _exec_single_console(
        self, case: OracleTestCase, which: str, module: Any
    ) -> tuple[dict[str, Any] | None, str | None, bool]:
        req = {"op": case.op, "operands": case.operands, "imm": case.imm, "on": which}
        try:
            picked_console, entry = console_ask.pick(module, req, self.available)
        except console_ask.RequestError as exc:
            return None, str(exc), False

        args = ["--op", entry.name, "--operands", json.dumps(case.operands)]
        if entry.imm:
            args += ["--imm", ",".join(str(i) for i in entry.imm)]

        lock = self.pool.lock_for(picked_console)
        with lock:
            if self.stop_event.is_set() or killswitch.is_engaged(self.settings):
                return None, "cancelled by stop/killswitch", True
            try:
                kw = {"environ": self.environ} if self.environ is not None else {}
                code, output = self.runner(self.settings, "exec", args, on=picked_console, **kw)
            except (TimeoutError, ConnectionError, OSError) as exc:
                return None, console_ask.tidy_error(str(exc)), True
            except Exception as exc:
                return None, console_ask.tidy_error(str(exc)), False

        reply = console_ask._json_in(output) if code == 0 else None
        if not isinstance(reply, dict) or "error" in reply:
            reason = reply.get("error") if isinstance(reply, dict) else output
            low = str(reason or "").lower()
            retryable = any(tok in low for tok in ("busy", "timeout", "timed out", "refused", "unreachable", "503"))
            return None, console_ask.tidy_error(str(reason)), retryable
        return reply, None, False

    def run_case(self, case: OracleTestCase) -> OracleTestOutcome:
        t0 = time.monotonic()
        if self.stop_event.is_set() or killswitch.is_engaged(self.settings):
            return OracleTestOutcome(
                test_id=case.test_id, status="not_assessed", error="killswitch or stop engaged", retryable=True
            )
        module = consoles.ops_table(self.settings)
        if not module:
            return OracleTestOutcome(
                test_id=case.test_id, status="not_assessed", error="oracle instruction table unavailable", retryable=True
            )

        if case.on in ("compare", "both"):
            targets = [w for w in ("ps3", "x360") if w in self.available]
            if len(targets) < 2:
                missing = [w for w in ("ps3", "x360") if w not in self.available]
                return OracleTestOutcome(
                    test_id=case.test_id,
                    status="not_assessed",
                    error=f"compare mode requires both consoles; missing: {', '.join(missing)}",
                    retryable=True,
                )
        else:
            targets = [case.on] if case.on else ([self.available[0]] if self.available else [])
            if not targets:
                return OracleTestOutcome(
                    test_id=case.test_id, status="not_assessed", error="no console oracle configured", retryable=True
                )

        replies: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        any_retryable = False

        if len(targets) == 2:
            with ThreadPoolExecutor(max_workers=2) as ex:
                futs = {ex.submit(self._exec_single_console, case, w, module): w for w in targets}
                for fut in as_completed(futs):
                    w = futs[fut]
                    rep, err, retr = fut.result()
                    if rep is not None:
                        replies[w] = rep
                    else:
                        errors.append(f"{w}: {err}")
                        any_retryable = any_retryable or retr
        else:
            w = targets[0]
            rep, err, retr = self._exec_single_console(case, w, module)
            if rep is not None:
                replies[w] = rep
            else:
                errors.append(f"{w}: {err}")
                any_retryable = retr

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if errors:
            return OracleTestOutcome(
                test_id=case.test_id,
                status="not_assessed" if any_retryable else "error",
                consoles_used=sorted(replies.keys()),
                replies=replies,
                error="; ".join(errors),
                elapsed_ms=elapsed_ms,
                retryable=any_retryable,
            )

        mismatches: list[str] = []
        if len(targets) == 2:
            mismatches.extend(_compare_replies(replies["ps3"], replies["x360"]))
        if case.expected:
            primary = replies.get("x360") if "x360" in replies else next(iter(replies.values()))
            mismatches.extend(_check_expected(primary, case.expected))

        status = "passed"
        if mismatches:
            status = "diverged" if (len(targets) == 2 and not case.expected) else "failed"

        return OracleTestOutcome(
            test_id=case.test_id,
            status=status,
            consoles_used=sorted(replies.keys()),
            replies=replies,
            mismatches=mismatches,
            elapsed_ms=elapsed_ms,
            retryable=False,
        )

    def run_suite(
        self,
        cases: Sequence[OracleTestCase],
        *,
        completed: Mapping[str, dict[str, Any]] | None = None,
        on_checkpoint: Callable[[OracleTestOutcome], None] | None = None,
        max_workers: int = 2,
    ) -> list[OracleTestOutcome]:
        done_ids = set(completed.keys()) if completed else set()
        pending = [c for c in cases if c.test_id not in done_ids]
        outcomes: list[OracleTestOutcome] = []
        if not pending:
            return outcomes

        workers = max(1, min(int(max_workers), max(1, len(self.available)), len(pending)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="oracle-test") as ex:
            futs = {}
            for case in pending:
                if self.stop_event.is_set() or killswitch.is_engaged(self.settings):
                    break
                futs[ex.submit(self.run_case, case)] = case
            for fut in as_completed(futs):
                outcome = fut.result()
                outcomes.append(outcome)
                if on_checkpoint is not None:
                    on_checkpoint(outcome)
        return outcomes
