# Watching a hands-off job in the garlic-queue window (the Schedules tab)

Any program that runs by itself, for example a nightly job that sends work to your model servers, can show up in the
garlic-queue window by writing one small status file. The window only **reads** that file (every few seconds) and
shows it on the **Schedules** tab: what the job is doing, how many items passed, which server it uses, the recent
failures and its summary. A **Stop** button creates the job's stop file and **Start** removes it. A big **Test build
now** button asks the job for a test build by creating its test request file; the job runs its own test and reports
the result in the status file. A job that still has to be installed once (a cron line, say) can name its install
command: the panel shows "waiting for cron install" with that command and a Copy button until the line is there. A
job can also name the model servers it uses, and the panel counts what each of them is answering right now, for the
job and for everything else. That is all the window ever does to a job: it never runs a command, never runs
anything from the file, and never writes anywhere but those two files. Section 3 has the rules both sides keep.

## 1. Tell garlic-queue where the file is

Add the file to your settings (`garlic-queue doctor` shows which settings file is in use):

```toml
status_files = ["C:/jobs/decompile/status.json"]    # Windows
# status_files = ["/home/me/jobs/decompile/status.json", "/home/me/jobs/other/status.json"]
```

Several files give several panels. A path that isn't there yet shows as "waiting for the job's first status file".

## 2. What the job writes

One JSON object, rewritten whole every time something changes (write a temporary file next to it, then rename it
over the old one, so the window never reads half a file). Only `name` and `state` are needed; every other field is
optional and the panel shows what it gets. Text is shown as it is, so keep keys, passwords and network addresses out
of it.

```json
{
  "format": 1,
  "name": "Decompile pipeline",
  "state": "running",
  "state_reason": "light mode: a game is running",
  "updated": "2026-12-08T18:40:00Z",
  "every_seconds": 600,
  "schedule": "every 10 minutes; heavy 23:00-07:00, light while a game runs",
  "mode": "light",
  "next_run": "2026-12-08T18:50:00Z",
  "current": {"item": "cod3 sub_8212AB40", "step": "testing the draft", "server": "legion",
              "since": "2026-12-08T18:38:10Z"},
  "totals": {"done": 45, "passed": 12, "failed": 30, "skipped": 3, "remaining": 2300},
  "groups": [{"name": "cod3", "done": 40, "passed": 10, "failed": 28, "remaining": 2000},
             {"name": "bro", "done": 5, "passed": 2, "failed": 2, "remaining": 300}],
  "eta": "2026-12-20T00:00:00Z",
  "rates": [{"day": "2026-12-08", "server": "legion", "tried": 20, "passed": 8},
            {"day": "2026-12-08", "server": "ps4", "tried": 49, "passed": 8}],
  "recent": [{"when": "2026-12-08T18:30:02Z", "item": "cod3 sub_82120000", "result": "failed",
              "reason": "test mismatch", "server": "legion"}],
  "queue_depth": 2300,
  "disk_free_gb": 412.5,
  "summary": "SUMMARY.md",
  "last_read": "2026-12-08T09:00:00Z",
  "stop_file": "STOP",
  "test_file": "TEST-BUILD",
  "test": {"state": "passed", "requested": "2026-12-08T18:20:00Z", "started": "2026-12-08T18:20:09Z",
           "finished": "2026-12-08T18:24:41Z", "result": "15 of 15 known-good functions still pass",
           "log": "test-builds/last.log"},
  "install": {"command": "bash /home/me/jobs/decompile/sched.sh install", "cron_marker": "# decompile-job"},
  "load": {"servers": ["laptop", "legion", "main"], "sender": "decompile-job", "max_tokens": 8000,
           "notes": "the laptop first; the Legion one request at a time"}
}
```

| Field | Meaning |
|---|---|
| `format` | 1 (this page). A file with a higher number still shows what the window understands. |
| `name` | The panel's title. |
| `state` | `running`, `idle` (on, nothing to do right now), `waiting` (on, waiting for a server or its next window), `paused`, `stopped` or `error`. |
| `state_reason` | A few words on why, shown after the state. |
| `updated` | When the file was written (ISO 8601, UTC with a `Z`, or with an offset). |
| `every_seconds` | How often the job rewrites the file even when nothing changes. Older than three times this (and at least 15 minutes) shows as "not updating": the job may have died. |
| `schedule`, `mode`, `next_run` | The plan in words, the current mode, and when it runs next. |
| `current` | What it works on now: `item`, `step`, `server` (a name from your settings), `since`. |
| `totals` | Counts: `done`, `passed`, `failed`, `skipped`, `remaining`. The panel works out the pass rate. |
| `groups` | The same counts per part of the work (per game, per folder), as a table. |
| `eta` | When the remaining items should be done, if the job can tell. |
| `rates` | Tried and passed per day and per server; the panel shows the last 7 days. |
| `recent` | The latest results, newest first; the panel lists failures with their `reason` (the last 10). |
| `queue_depth`, `disk_free_gb` | Items waiting, and free space on the job's drive. |
| `summary` | A text or Markdown file (relative to the status file's folder); the panel shows its first 60 lines and **Open summary** opens it. |
| `last_read` | When someone (you, or an assistant) last read the summary. |
| `stop_file` | The job's kill switch, relative to the status file's folder (no `..`). **Stop** creates it, **Start** removes it. The job must check for it before each step and stop when it's there. Without this field the buttons are off. |
| `test_file` | The job's test request file, relative to the status file's folder. **Test build now** creates it; **Withdraw request** removes it if the job hasn't taken it yet. Without this field the button is off and says so. |
| `install` | For a job that has to be installed once: `command` (the words to run in a terminal, one line) and, for a cron job, `cron_marker` (text its crontab line holds, such as `# decompile-job`). While `crontab -l` has no active line with the marker, the panel's top line says **waiting for cron install** and shows the command with a **Copy install command** button, and Test build now is off (nothing would take the request). Once the line is there, the panel shows the job's own state again. Without `cron_marker` (or on Windows, which has no crontab) the command is shown as "if it isn't installed yet, run this once". The window never runs it. |
| `load` | The model servers the job uses: `servers` (names from your settings, in the order it uses them: `main` for the first server, NAME for a `[servers.NAME]` table), `sender` (text in the name its requests carry in the activity files, such as the `--thread` its ask.py calls use), `max_tokens` (the longest reply it asks for) and `notes`. The panel shows the plan, then what each of those servers is answering right now, for this job and for other programs, from the activity files every program sharing the slots folder writes. Requests from all programs share the same slots, so a server never gets more at once than its `slots`. |
| `test` | The latest test build: `state` (`queued`, `running`, `passed`, `failed`, `error`, `refused` or `cancelled`), `requested`, `started`, `finished`, `step` (while it runs), `result` (a few words, such as "15 of 15 passed"), `reason` (why it failed or was refused) and `log` (a file in the job's folder). |

### Writing it from a script

A few lines of Python are enough. The job calls `write_status(...)` after each item, and checks `stopped()` before
each one:

```python
import json, os, pathlib, datetime

FOLDER = pathlib.Path(__file__).resolve().parent      # the job's own folder
STATUS = FOLDER / "status.json"
STOP = FOLDER / "STOP"

def stopped():
    return STOP.exists()                                # the window's Stop button made it

def write_status(**fields):
    fields.setdefault("format", 1)
    fields["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fields["stop_file"] = STOP.name
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps(fields, indent=1), encoding="utf-8")
    os.replace(temp, STATUS)                            # whole file at once, never half-written

# A test build asked for from the window (only if the status names test_file = "TEST-BUILD"):
# request = FOLDER / "TEST-BUILD"
# if request.exists() and not stopped():
#     request.unlink()                                  # take it first, so a second press is a new request
#     write_status(..., test_file="TEST-BUILD", test={"state": "running", "started": ...})
#     ...run your own fixed test command, with a time limit...
#     write_status(..., test_file="TEST-BUILD", test={"state": "passed", "finished": ..., "result": "15 of 15"})
#
# for item in work:
#     if stopped():
#         write_status(name="My job", state="stopped", state_reason="Stop pressed")
#         break
#     write_status(name="My job", state="running", current={"item": item, "since": ...},
#                  totals={"done": done, "passed": passed, "failed": failed, "remaining": left})
#     ...do the item...
```

Server health and temperatures come from garlic-queue itself (the same servers as the Models tab), not from the file.

## 3. Rules

### What the window does (and never does)

- It reads the status file and the summary only, and never follows a path outside the status file's folder.
- It writes or removes only two files the status names: the stop file and the test request file. Each must be a
  plain name inside the status file's folder. It refuses one that is a link (a link could point it at another
  file), the status file itself, the summary, or the other of the two.
- It makes those files only when they aren't there (never overwriting anything), with one fixed line saying the
  window made them and when. **Withdraw request** removes the request only if its first line is the window's own.
- **Test build now** is off, and the panel says why, while:
  - the job is stopped or paused (the stop file always wins: press Start first);
  - the status file isn't being updated (nothing would take the request);
  - a request is already waiting, or a test build is running;
  - less than a minute has passed since the last press.
- A request no job has taken for 15 minutes (or twice `every_seconds`) is flagged: the job may not be running.
- Nothing in the file is ever run as a command, and the window starts no program for a job. The one program it
  starts is `crontab -l`, which only reads: at most once a minute, and only for a status that names
  `install.cron_marker`, to see whether the job's line is there. Its output is never shown or kept.
- The install command is only shown and copied. You run it yourself, once.
- A file that can't be read (half-written, not JSON) keeps the last good view, with a note.

### What the job must do

1. **The stop file wins.** Check it before every step, and never start a test build while it's there.
2. **Take a request by removing the request file** when the test starts, then write `test.state = "running"`. A
   press while a test runs makes a new request for after it.
3. **Never read anything to run from the request file.** Its content is a note for people. The test build is
   always the job's own fixed command, with no arguments from the file, the window or the network.
4. **Run it under the job's own limits:** the same sandbox, time limit, memory and processor limits and free-disk
   check as its normal work, and one test build at a time. A test may only write inside the job's own folders.
5. **Rate-limit on your side too.** A request that comes too soon after the last test (the job decides how soon)
   is answered with `state: "refused"` and a `reason`, not run.
6. **Always report back.** Write `finished`, `state` and `result` (and `reason` on a failure), even when the test
   crashed or timed out, so the panel never shows "running" for a test that's gone.
7. **Keep secrets out.** No keys, passwords or network addresses in the status file, the summary or the log the
   panel names: the window shows them as they are. That includes the install command.
8. **Make install safe to run twice**, and let the same command (or an `uninstall`) undo it: people copy it from
   the window.
