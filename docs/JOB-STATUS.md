# Watching a hands-off job in the garlic-queue window (the Schedules tab)

Any program that runs by itself, for example a nightly job that sends work to your model servers, can show up in the
garlic-queue window by writing one small status file. The window only **reads** that file (every few seconds) and
shows it on the **Schedules** tab: what the job is doing, how many items passed, which server it uses, the recent
failures and its summary. A **Stop** button creates the job's stop file and **Start** removes it. A big **Test build
now** button asks the job for a test build by creating its test request file; the job runs its own test and reports
the result in the status file. A job that still has to be installed once (a cron line, say) can name its install
command: the panel shows "waiting for cron install" with that command and a Copy button until the line is there. A
job can also name the model servers it uses, and the panel counts what each of them is answering right now, for the
job and for everything else. You can also click **Remove** on any watched job panel to stop watching it (this never
deletes the job's own files). Section 3 has the rules both sides keep.

## 1. Tell garlic-queue where the file is

Click **Add a status file...** on the Schedules tab (paths inside your garlic-queue folder are saved as portable
relative paths automatically), or add it to your settings (`garlic-queue doctor` shows which settings file is in use):

```toml
status_files = ["C:/jobs/sample-job/status.json"]  # Windows
# status_files = ["/home/user/jobs/sample-job/status.json", "jobs/other/status.json"]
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
  "name": "Nightly code pipeline",
  "state": "running",
  "state_reason": "light mode: a game is running",
  "updated": "2026-12-08T18:40:00Z",
  "every_seconds": 600,
  "schedule": "every 10 minutes; heavy 23:00-07:00, light while busy",
  "mode": "light",
  "next_run": "2026-12-08T18:50:00Z",
  "current": {"item": "project_a sub_82001000", "step": "testing the draft", "server": "desktop-gpu",
              "since": "2026-12-08T18:38:10Z"},
  "totals": {"done": 45, "passed": 12, "failed": 30, "skipped": 3, "remaining": 2300},
  "groups": [{"name": "project_a", "done": 40, "passed": 10, "failed": 28, "remaining": 2000},
             {"name": "project_b", "done": 5, "passed": 2, "failed": 2, "remaining": 300}],
  "eta": "2026-12-20T00:00:00Z",
  "rates": [{"day": "2026-12-08", "server": "desktop-gpu", "tried": 20, "passed": 8},
            {"day": "2026-12-08", "server": "main", "tried": 49, "passed": 8}],
  "recent": [{"when": "2026-12-08T18:30:02Z", "item": "project_a sub_82000400", "result": "failed",
              "reason": "test mismatch", "server": "desktop-gpu"}],
  "queue_depth": 2300,
  "disk_free_gb": 412.5,
  "summary": "SUMMARY.md",
  "last_read": "2026-12-08T09:00:00Z",
  "stop_file": "STOP",
  "test_file": "TEST-BUILD",
  "test": {"state": "passed", "requested": "2026-12-08T18:20:00Z", "started": "2026-12-08T18:20:09Z",
           "finished": "2026-12-08T18:24:41Z", "result": "15 of 15 known-good functions still pass",
           "log": "test-builds/last.log"},
  "install": {"command": "bash /path/to/your-job/sched.sh install", "cron_marker": "# sample-job"},
  "load": {"servers": ["laptop", "desktop-gpu", "main"], "sender": "sample-job", "max_tokens": 8000,
           "notes": "laptop first; desktop GPU one request at a time"}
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
| `groups` | The same counts per part of the work (per project, per folder), as a table. |
| `eta` | When the remaining items should be done, if the job can tell. |
| `rates` | Tried and passed per day and per server; the panel shows the last 7 days. |
| `recent` | The latest results, newest first; the panel lists failures with their `reason` (the last 10). |
| `queue_depth`, `disk_free_gb` | Items waiting, and free space on the job's drive. |
| `summary` | A text or Markdown file (relative to the status file's folder); the panel shows its first 60 lines and **Open summary** opens it. |
| `last_read` | When someone (you, or an assistant) last read the summary. |
| `stop_file` | The job's kill switch, relative to the status file's folder (no `..`). **Stop** creates it, **Start** removes it. The job must check for it before each step and stop when it's there. Without this field the buttons are off. |
| `test_file` | The job's test request file, relative to the status file's folder. **Test build now** creates it; **Withdraw request** removes it if the job hasn't taken it yet. Without this field the button is off and says so. |
| `install` | For a job that has to be installed once: `command` (one line) and `cron_marker` (text its crontab line holds). Checked read-only via `crontab -l` on a background thread (at most once a minute). The window never runs the command. |
| `load` | The model servers the job uses (`servers`, `sender`, `max_tokens`, `notes`). Shows what each server is answering right now from the shared activity files. |
| `test` | The latest test build: `state`, `requested`, `started`, `finished`, `step`, `result`, `reason`, and `log`. |

### Writing it from a script

```python
import json, os, pathlib, datetime

FOLDER = pathlib.Path(__file__).resolve().parent
STATUS = FOLDER / "status.json"
STOP = FOLDER / "STOP"

def stopped():
    return STOP.exists()

def write_status(**fields):
    fields.setdefault("format", 1)
    fields["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fields["stop_file"] = STOP.name
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps(fields, indent=1), encoding="utf-8")
    os.replace(temp, STATUS)
```

## 3. Rules

### What the window does (and never does)

- Reads the status file and summary only, never following paths outside the status file's folder.
- Writes or removes only the stop file and test request file, refusing symlinks, overwrites, or paths outside the folder.
- Checks `crontab -l` read-only on a background thread (never freezing the UI), and never runs install commands.
- **Test build now** is automatically disabled whenever the job is stopped/paused, stale, waiting on a request, running a test, or within its 60-second cooldown.

### What the job must do

1. **The stop file wins.** Check it before every step, and never start a test build while it's there.
2. **Take a request by removing the request file** when the test starts, then write `test.state = "running"`.
3. **Never execute anything read from the request file.** Always run the job's own fixed, sandboxed command.
4. **Rate-limit on your side too** and always report `finished`, `state`, and `result` even on errors.
5. **Keep secrets out** of the status file, summary, logs, and install command.
