"""How much each console has been used through garlic-queue: calls, instructions run and sweep cases.

Every call to the oracle's client goes through consoles.run_client, which records it here. The counts live in the
data folder as console_use.json: numbers and dates only, never an address or a key. Use that went around
garlic-queue (the oracle's client or its builder run by hand) isn't counted.

What counts, per console named in the call:
  calls          every call, whether it worked or not (failed_calls counts the ones that didn't)
  instructions   instructions the console ran: exec is 1; record and compare are cases x the instructions matched
                 (--op pattern and --imm, as the client picks them); compare-all is cases x the whole table
                 cases (a batch file) is its number of cases
  sweep_cases    sweep: cases per instruction x the instructions matched (millions at a time, so kept apart)
A selftest counts as a call only. A call that failed adds no instructions: how far it got isn't known.
"""
from __future__ import annotations

import fnmatch
import json
import os
import threading
import time
from pathlib import Path

FILE = "console_use.json"
CONSOLES = ("ps3", "x360")
FIELDS = ("calls", "failed_calls", "instructions", "sweep_cases")
NAMES = {"ps3": "PS3", "x360": "Xbox 360"}
# The oracle client's own defaults (tools/oracle_client.py), used when a call doesn't give the option.
DEFAULT_CASES = 200
DEFAULT_SWEEP_COUNT = 1 << 20
_LOCK = threading.Lock()      # the MCP server runs tool calls on several threads


def _option(args, flag, default=None):
    """The value after --flag (or in --flag=value) in a client's arguments."""
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return default


def _number(text, default):
    try:
        return int(str(text), 0)
    except (TypeError, ValueError):
        return default


def consoles_in(args):
    """The consoles a client call talks to, from its --ps3 / --x360 options (client_command always adds them)."""
    return [w for w in CONSOLES if any(a == f"--{w}" or a.startswith(f"--{w}=") for a in args)]


def ops_matched(table, target, pattern="*", imm=None):
    """How many of the target's instructions the client runs for --op pattern and --imm (its pick_ops rule).
    1 when the oracle's table can't be read: the call ran at least one instruction."""
    try:
        ops = [o for o in table.table(target) if fnmatch.fnmatchcase(o.name, pattern or "*")]
        if imm:
            want = tuple(int(x, 0) for x in str(imm).split(","))
            ops = [o for o in ops if tuple(o.imm) == want]
        return len(ops) or 1
    except Exception:  # noqa: BLE001 - no table, or one this version doesn't know: count the call's minimum
        return 1


def work_of(command, args, table=None):
    """{console: (instructions, sweep_cases)} that one successful client call did."""
    used = consoles_in(args)
    pattern, imm = _option(args, "--op", "*"), _option(args, "--imm")
    cases = max(0, _number(_option(args, "--cases"), DEFAULT_CASES))
    # The client compares on the Xbox 360's table only when both consoles are Xbox 360s, else on the PS3's.
    shared_table = "x360" if used == ["x360"] else "ps3"
    work = {}
    for which in used:
        if command == "exec":
            work[which] = (1, 0)
        elif command == "cases":            # a batch file: --cases says how many lines it has
            work[which] = (max(0, _number(_option(args, "--cases"), 0)), 0)
        elif command == "record":
            work[which] = (cases * ops_matched(table, which, pattern, imm), 0)
        elif command == "replay":           # a sweep's cases run one by one: --count instructions per op
            work[which] = (max(0, _number(_option(args, "--count"), 0)) * ops_matched(table, which, pattern, imm), 0)
        elif command == "compare":
            work[which] = (cases * ops_matched(table, shared_table, pattern, imm), 0)
        elif command == "compare-all":
            work[which] = (cases * ops_matched(table, shared_table), 0)
        elif command == "sweep":
            count = max(0, _number(_option(args, "--count"), DEFAULT_SWEEP_COUNT))
            work[which] = (0, count * ops_matched(table, shared_table, pattern, imm))
        else:
            work[which] = (0, 0)
    return work


def _path(data_path):
    return Path(data_path) / FILE


def load(data_path):
    """{console: {field: number, "first_used": date, "last_used": date}}; empty counts when nothing is recorded."""
    try:
        saved = json.loads(_path(data_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    out = {}
    for which in CONSOLES:
        entry = saved.get(which) if isinstance(saved, dict) and isinstance(saved.get(which), dict) else {}
        counts = {f: entry[f] if isinstance(entry.get(f), int) and entry[f] >= 0 else 0 for f in FIELDS}
        for day in ("first_used", "last_used"):
            if isinstance(entry.get(day), str):
                counts[day] = entry[day][:10]
        out[which] = counts
    return out


def record(data_path, command, args, ok, table=None, today=None):
    """Adds one client call to the counts. Never raises: counting must never break a console call."""
    try:
        args = [str(a) for a in args]
        used = consoles_in(args)
        if not used:
            return
        work = work_of(command, args, table) if ok else {}
        day = today or time.strftime("%Y-%m-%d")
        with _LOCK:
            counts = load(data_path)
            for which in used:
                entry = counts[which]
                entry["calls"] += 1
                entry["failed_calls"] += 0 if ok else 1
                instructions, cases = work.get(which, (0, 0))
                entry["instructions"] += instructions
                entry["sweep_cases"] += cases
                entry.setdefault("first_used", day)
                entry["last_used"] = day
            path = _path(data_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(counts, indent=1), encoding="utf-8")
            os.replace(temporary, path)          # whole file or nothing, even if two programs count at once
    except Exception:  # noqa: BLE001
        pass


def short(data_path, which):
    """A few words for next to a console's light, such as "12 calls"; empty when it was never used."""
    calls = load(data_path)[which]["calls"]
    return f"{calls:,} call{'s' if calls != 1 else ''}" if calls else ""


def helped(counts):
    """How many times a console helped: its calls that worked (each one an answer from the real hardware)."""
    return max(0, counts["calls"] - counts["failed_calls"])


def totals(data_path):
    """(times helped, instructions run, sweep cases) over every console: the window's running count."""
    every = load(data_path)
    return (sum(helped(every[w]) for w in CONSOLES), sum(every[w]["instructions"] for w in CONSOLES),
            sum(every[w]["sweep_cases"] for w in CONSOLES))


def total_line(data_path):
    """'The consoles have helped N times: ...', or "" before they have."""
    times, instructions, cases = totals(data_path)
    if not times:
        return ""
    sweep = f", {cases:,} sweep cases" if cases else ""
    return (f"The consoles have helped {times:,} time{'s' if times != 1 else ''}: {instructions:,} instructions "
            f"run{sweep}")


def summary(data_path, which):
    """One line with every count, for the Consoles tab, `oracle status` and the tally."""
    c = load(data_path)[which]
    if not c["calls"]:
        return f"{NAMES[which]}: not used through garlic-queue yet"
    failed = f", {c['failed_calls']:,} failed" if c["failed_calls"] else ""
    since = f", since {c['first_used']}" if c.get("first_used") else ""
    return (f"{NAMES[which]}: helped {helped(c):,} times ({c['calls']:,} calls{failed}), "
            f"{c['instructions']:,} instructions run, {c['sweep_cases']:,} sweep cases{since}")
