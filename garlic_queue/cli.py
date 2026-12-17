"""Command line: garlic-queue <command> ...   (or: python -m garlic_queue <command> ...)

Run `garlic-queue --help` or `garlic-queue <command> --help` for details.
"""
import argparse
import contextlib
import io
import json
import os
import re
import sys
import time
import urllib.error
from dataclasses import replace
from pathlib import Path

from . import __version__, backends, config, logs, tasks
from .askloop import ask_with_helpers
from .client import NETWORK_ERRORS, Client, LLMError, PromptTooLarge, ReplyCutOff
from .console_ask import ConsoleHelper
from .pool import make_client
from .queue import FINISHED, JobStore, Runner, lock_age, stale_after
from .tally import Tally
from .textio import InputProblem, decode_text, read_text_file
from .wiki import WikiHelper, ZimWiki, open_multi_wiki

OK, BAD, NOTE = "[ ok ]", "[FAIL]", "[note]"
THINK_CHOICES = [e for e in config.REASONING_EFFORTS if e]
THINK_HELP = ("this job's thinking (thinking models only): none = off, low/medium/high = on; default: the "
              "reasoning_effort setting. See docs/LOCAL-LLMS.md, section 10")


def read_text_arg(value):
    """'-' reads stdin, '@file' reads a file, anything else is the text itself."""
    if value == "-":
        # Read raw bytes: on Windows a pipe would otherwise be decoded with an old code page and garble accents.
        return decode_text(sys.stdin.buffer.read()) if hasattr(sys.stdin, "buffer") else sys.stdin.read()
    if value and value.startswith("@"):
        return read_text_file(value[1:])
    return value


def bounded(low, high):
    """argparse type: a whole number from low to high, with a clear message otherwise."""
    def parse(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} isn't a whole number") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{value} is outside the allowed range {low}..{high}")
        return value
    return parse


# --------------------------------------------------------------------------- doctor
def cmd_doctor(args, s):
    """Checks everything a first run needs and says exactly what is missing."""
    problems = 0

    def line(mark, text):
        print(f"{mark} {text}")

    if sys.version_info >= (3, 11):
        line(OK, f"Python {sys.version_info.major}.{sys.version_info.minor}")
    else:
        problems += 1
        line(BAD, "Python 3.11 or newer is needed (https://www.python.org/downloads/)")

    if args.config_problem:
        problems += 1
        line(BAD, f"settings: {args.config_problem}")
        line(NOTE, "fix the line named above, or start over with: garlic-queue init --force "
                   "(the checks below use the default settings meanwhile)")
    elif s.source == "defaults":
        line(NOTE, "no config file found; using defaults and environment variables. "
                   "Create one with: garlic-queue init")
    else:
        line(OK, f"config file: {s.source}")
    home = config.app_home()
    if home:
        line(NOTE, f"portable: settings, jobs, reports and the tally are kept in {home}; move or copy that whole "
                   "folder and they go with it")

    if s.backend_kind:
        line(OK, f"questions go to {backends.label(s.backend)} (the backend setting, README section 9d); "
                 "base_url isn't used")
    else:
        line(OK if s.base_url else BAD, f"server address: {s.base_url or '(not set)'}")
    if s.api_key:
        where = f"${s.api_key_env}" if os.environ.get(s.api_key_env) else "its saved key file"
        line(OK, f"API key found in {where} (its value is never shown)")
    else:
        line(NOTE, f"no API key in ${s.api_key_env} or a saved key file (fine if your server doesn't use one; "
                   "garlic-queue key saves one)")

    try:
        s.data_path.mkdir(parents=True, exist_ok=True)
        probe = s.data_path / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        line(OK, f"data folder is writable: {s.data_path}")
    except OSError as e:
        problems += 1
        line(BAD, f"data folder {s.data_path} is not writable ({e.strerror})")

    client = Client(s)
    reachable = False
    if s.backend_kind:
        reachable = True                        # started for each question; the test question below checks it
    else:
        try:
            client._get_json(s.models_url, timeout=10)
            reachable = True
            line(OK, f"server answers at {s.server_root}")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                problems += 1
                line(BAD, f"server refused the key (HTTP {e.code}): save the right one with garlic-queue key")
            else:
                reachable = True  # some servers have no /v1/models; the chat test below decides
                line(NOTE, f"server answered HTTP {e.code} on {s.models_url}; trying a chat request")
        except ValueError:
            reachable = True
            line(NOTE, f"something answers at {s.server_root}, but not like an LLM server; trying a chat request")
        except NETWORK_ERRORS:
            problems += 1
            line(BAD, f"cannot reach {s.server_root}: is the server running, and is the address right? "
                      "(set base_url in the config or GARLIC_QUEUE_BASE_URL)")

    if reachable:
        ctx = client.context_tokens()
        where = "from config" if s.context_tokens else (
            "fallback; the server didn't report it" if ctx == s.fallback_context_tokens else "from the server")
        budget = client.prompt_budget()
        if budget <= 0:
            problems += 1
            line(BAD, f"context window is {ctx} tokens ({where}), but max_reply_tokens + safety_margin_tokens use "
                      "all of it: lower max_reply_tokens (see docs/LIMITS.md)")
        elif budget < 1000:
            line(NOTE, f"context window: {ctx} tokens ({where}); only {budget} tokens (about {int(budget * s.chars_per_token)}"
                       " characters) left for each question. Review jobs and wiki lookups may end 'too large'")
        else:
            line(OK, f"context window: {ctx} tokens ({where}); up to {budget} tokens (about "
                     f"{int(budget * s.chars_per_token)} characters) per question")
        if not args.no_chat:
            try:
                try:
                    answer, seconds = client.chat("Reply with the single word: ready", max_tokens=200)
                except ReplyCutOff:
                    # A model that thinks before answering can spend 200 tokens thinking. Try once with the
                    # normal reply size before calling it a failure.
                    line(NOTE, "the model was still thinking after 200 tokens; asking again with max_reply_tokens "
                               "(thinking on or off: docs/LOCAL-LLMS.md, section 10)")
                    answer, seconds = client.chat("Reply with the single word: ready")
                line(OK, f"test question answered in {seconds:.1f} s: {answer.strip()[:60]!r}")
            except (LLMError, PromptTooLarge) as e:
                problems += 1
                line(BAD, f"test question failed: {e}")

    for name, table in (s.planned_servers or {}).items():
        # Planned servers (enabled = false): listed so nobody forgets them; never asked.
        line(NOTE, f"[servers.{name}] is planned, not set up yet ({table.get('model') or 'model not chosen'}; "
                   f"{'address ' + table['base_url'] if table.get('base_url') else 'no address yet'}). "
                   "Set enabled = true once it answers")
    if s.servers:
        # More servers beside the main one (README section 9e): each one's state, never its key.
        from .pool import ServerPool
        try:
            pool = ServerPool(s)
        except (ValueError, OSError) as e:
            problems += 1
            line(BAD, f"extra servers: {e}")
        else:
            from . import server_use
            counts = server_use.load(pool.folder)
            for member in pool.members:
                used = server_use.short(counts.get(member.name))
                if member.name == "main":
                    if used:
                        line(OK, f"main server: {used}")
                    continue
                if member.unpaired:
                    line(NOTE, f"[servers.{member.name}] is not paired: its key isn't there yet (api_key_file or "
                               "api_key_env), so it's never asked" + (f"; {used}" if used else ""))
                    continue
                on = member.is_on()
                key = "key found" if member.s.api_key else "no key (fine if the server needs none)"
                what = (f"{member.s.model or 'its loaded model'}, {len(member.slots)} slot(s), "
                        f"context {member.s.context_tokens or 'asked from the server'}, {key}")
                what += f"; {used}" if used else ""
                if on:
                    line(OK, f"[servers.{member.name}] is on: {what}")
                else:
                    line(NOTE, f"[servers.{member.name}] is off: not answering {member.s.health_path or 'there'} "
                               f"right now ({what}). Requests go to the other servers until it answers")

    if s.wiki_zim:
        wiki = ZimWiki(s.wiki_path)
        problem = _wiki_problem(wiki)
        if problem:
            problems += 1
            line(BAD, f"offline wiki: {problem} (garlic-queue wiki check says more)")
        else:
            facts = wiki.info()
            line(OK, f"offline wiki works ({facts.get('title', 'encyclopedia')}, read with {facts['reader']})")
    else:
        line(NOTE, "offline wiki not configured (optional)")
    if s.oracle_path:
        from . import consoles
        problem = consoles.oracle_problem(s)
        if problem:
            problems += 1
            line(BAD, f"PS3/360 instruction oracle: {problem}")
        else:
            for text in consoles.status_lines(s):
                line(NOTE, text)
    else:
        line(NOTE, "PS3/360 instruction oracle not configured (optional)")

    if s.match_tool:
        from . import matchcheck
        ready, why = matchcheck.available(s)
        if ready:
            line(OK, f"match_check is offered to agents (rexmatch at {s.resolved(s.match_tool)}, README section 9f)")
        else:
            problems += 1
            line(BAD, f"match_check: {why}")

    if logs.folder():
        line(NOTE, f"logs: {logs.folder()} (garlic-queue logs shows them; --debug logs everything)")
    else:
        problems += 1
        line(BAD, "the logs folder can't be written (inside the data folder)")
    print()
    print("All set." if not problems else f"{problems} problem(s) to fix, listed above.")
    return 0 if not problems else 1


# --------------------------------------------------------------------------- init
EXAMPLE = Path(__file__).resolve().parent / "config.example.toml"


def cmd_init(args, s):
    if args.path:
        target = Path(args.path).expanduser()
    else:  # the file garlic-queue actually reads, so --force really replaces a broken one
        try:
            target = config.find_config(args.config) or config.user_config_path()
        except FileNotFoundError:
            target = Path(args.config).expanduser()
    if target.exists() and not args.force:
        print(f"{target} already exists (use --force to overwrite)")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    text = EXAMPLE.read_text(encoding="utf-8") if EXAMPLE.is_file() else 'base_url = "http://localhost:8080"\n'
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}\nopen it in a text editor and set base_url to your server's address")
    return 0


def cmd_setup(args, s):
    from . import gui
    return gui.run(args.config, args.config_problem, theme="light" if args.light else "dark", tab=args.tab)


# --------------------------------------------------------------------------- ask
def cmd_ask(args, s):
    from . import killswitch
    killswitch.assert_active(s, "ask a question")
    question = read_text_arg(args.question)
    if not question or not question.strip():
        print("nothing to ask", file=sys.stderr)
        return 2
    if getattr(args, "server", None):
        from .pool import ServerPool
        names = ["main"] + list(s.servers)
        wanted = "main" if args.server.lower() in ("main", (s.server_name or "main").lower()) else args.server
        if wanted in (s.planned_servers or {}):
            print(f"--server: {wanted} is planned but not set up yet (enabled = false in its [servers.{wanted}] "
                  "table); set enabled = true once it answers", file=sys.stderr)
            return 2
        if wanted not in names:
            print(f"--server: no server named {args.server!r}; these are set up: "
                  + ", ".join([s.server_name or "main"] + list(s.servers)), file=sys.stderr)
            return 2
        client = ServerPool(s, order=[wanted])         # that server only: for checking one of them
    else:
        client = make_client(s)
    tally = Tally(s.data_path)
    topic = args.topic or question.strip().splitlines()[0][:60]
    wiki_reader = open_multi_wiki(s) if args.wiki else None
    if args.wiki and wiki_reader is None:
        print("--wiki needs an encyclopedia file or folder first. Run:  garlic-queue wiki use <path to .zim>",
              file=sys.stderr)
        return 2
    helpers = []
    if args.wiki and wiki_reader is not None:
        helpers.append(WikiHelper(wiki_reader, s.wiki_rounds))
    if args.consoles:
        console_helper = ConsoleHelper(s)
        if not console_helper.available:
            print("--consoles needs a console set up in the instruction oracle first: open the window "
                  "(garlic-queue setup), Consoles tab. garlic-queue oracle status says what's missing.",
                  file=sys.stderr)
            return 2
        helpers.append(console_helper)
    if args.modules:
        from . import modules
        found = modules.helpers(s)
        if not found:
            print("--modules: none of your modules offers a helper right now; garlic-queue modules says why",
                  file=sys.stderr)
            return 2
        helpers += found
    words = {"WIKI_LOOKUP": ("looking up", "wiki"), "ORACLE_EXEC": ("running on the console", "console")}
    try:
        if helpers:
            budget_chars = int(client.prompt_budget(args.max_tokens) * s.chars_per_token)
            answer, seconds, uses = ask_with_helpers(
                lambda m, t: client.chat(m, max_tokens=t, reasoning_effort=args.think), question, helpers,
                max_tokens=args.max_tokens, budget_chars=budget_chars, system=args.system or "",
                on_use=lambda word, label: print(f"({words.get(word, ('using ' + word.lower(),))[0]}: {label})",
                                                 file=sys.stderr, flush=True))
            for word, count in uses.items():
                if count:
                    topic += f" [{words.get(word, (None, word.lower()))[1]} x{count}]"
        else:
            messages = ([{"role": "system", "content": args.system}] if args.system else []) + \
                       [{"role": "user", "content": question}]
            answer, seconds = client.chat(messages, max_tokens=args.max_tokens, reasoning_effort=args.think)
    except PromptTooLarge as e:
        print(f"not sent: {e}", file=sys.stderr)
        return 3
    except LLMError as e:
        number = _tally_safely(tally, topic, "no answer", 0.0)
        print(f"no answer{f' (call {number})' if number else ''}: {e}", file=sys.stderr)
        return 1
    print(answer, flush=True)          # the answer first: a tally problem must never lose it
    member = getattr(client, "last_server", None)
    if member is not None and (member.name != "main" or s.servers):
        print(f"[answered by {member.label}]", file=sys.stderr)
        if member.name != "main":
            topic += f" [{member.title}]"
    number = _tally_safely(tally, topic, "answered", seconds)
    if number:
        print(f"\n[call {number}, {seconds:.1f} s; record a check with: garlic-queue verdict {number} "
              "right|wrong|partly]", file=sys.stderr)
    return 0


def _tally_safely(tally, topic, result, seconds):
    try:
        return tally.add("ask", topic, result, seconds)
    except (OSError, TimeoutError) as e:
        print(f"note: the tally couldn't be updated ({type(e).__name__})", file=sys.stderr)
        return None


# --------------------------------------------------------------------------- queue
def show_result_only(job, out=None):
    """Just the result text (a review's final draft, a qa answer), nothing around it: ready to save as a file."""
    state = job.get("state") or {}
    text = state.get("draft") if job["kind"] == "review" else state.get("answer")
    if job["status"] != "done" or not isinstance(text, str):
        print(f"job {job['id']} has no finished result to save (status {job['status']}; triage jobs have none, "
              "use show without --draft)", file=sys.stderr)
        return 1
    if not text.endswith("\n"):
        text += "\n"
    if out:
        # Written as UTF-8 by Python itself: a shell's ">" can change the encoding (PowerShell 5 writes UTF-16).
        try:
            Path(out).write_text(text, encoding="utf-8", newline="")
        except OSError as e:
            print(f"could not save to {out}: {e.strerror or e}", file=sys.stderr)
            return 1
        print(f"saved to {out}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_add(args, s):
    spec = {}
    if args.spec:
        try:
            spec = json.loads(read_text_file(args.spec))
        except ValueError as e:
            print(f"not added: {args.spec} isn't valid JSON ({e}). Compare it with the files in examples/",
                  file=sys.stderr)
            return 2
        if not isinstance(spec, dict):
            print(f"not added: {args.spec} must hold one JSON object {{ ... }}", file=sys.stderr)
            return 2
    kind = args.kind or spec.pop("kind", None)
    if not kind:
        print("give a task type: qa, review or triage", file=sys.stderr)
        return 2
    for key in ("prompt", "goal", "original"):
        value = getattr(args, key, None)
        if value is not None:
            spec[key] = read_text_arg(value)
    if args.file:
        spec["file"] = args.file
    if args.log:
        spec["log"] = args.log
    if args.exit_code is not None:
        spec["exit_code"] = args.exit_code
    if args.fail_pattern:
        spec["fail_patterns"] = args.fail_pattern
    if args.warn_pattern:
        spec["warn_patterns"] = args.warn_pattern
    if args.forbid:
        spec["forbidden_patterns"] = args.forbid
    if args.max_passes:
        spec["max_passes"] = args.max_passes
    if args.name is not None:
        spec["name"] = args.name
    if args.think is not None:
        spec["reasoning_effort"] = args.think
    if args.wiki:
        spec["wiki"] = True
    if args.consoles:
        spec["consoles"] = True
    if args.modules:
        spec["modules"] = True
    track = args.track or spec.get("track", "main")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", str(track)):
        print("not added: a track name is 1..40 letters, digits, '-', '_' or '.'", file=sys.stderr)
        return 2
    try:
        job = JobStore(s.data_path).add(kind, spec, track=track,
                                        priority=args.priority)
    except (ValueError, OSError) as e:
        print(f"not added: {e}", file=sys.stderr)
        return 2
    print(job["id"])
    if args.wait:
        return wait_for_job(JobStore(s.data_path), job["id"], s)
    return 0


def wait_for_job(store, job_id, s, poll_seconds=2.0, sleep=time.sleep):
    """Waits until a job finishes, then prints its report, so the result comes back to whoever added it.
    Says once if nothing is working on the queue. Ctrl+C stops waiting; the job stays queued."""
    warned = False
    try:
        while True:
            job = store.load(job_id)
            if job["status"] in FINISHED:
                report = store.reports / f"{job_id}.md"
                print(report.read_text(encoding="utf-8") if report.is_file() else f"job {job_id}: {job['status']}")
                return 0 if job["status"] == "done" else 1
            age = lock_age(store)
            if not warned and (age is None or age >= stale_after(s)):
                print("waiting, but nothing is working on the queue: start it in another terminal with "
                      "garlic-queue run (or press Start answering in the window's Jobs tab)", file=sys.stderr)
                warned = True
            sleep(poll_seconds)
    except KeyboardInterrupt:
        print(f"\nstopped waiting; the job is still queued. See it later with: garlic-queue show {job_id}",
              file=sys.stderr)
        return 130


def cmd_list(args, s):
    store = JobStore(s.data_path)
    jobs = store.all()
    if not args.all:
        jobs = [j for j in jobs if j["status"] not in ("done", "cancelled")] or jobs[-10:]
    for j in jobs:
        print(f"{j['id']}  {j['kind']:<7} {j['track']:<10} {j['status']:<10} calls {len(j['calls']):>3}"
              + (f"  {j['name']}" if j.get("name") else "")
              + (f"  ({j['error']})" if j.get("error") else ""))
    counts = store.summary()
    print("totals: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no jobs"))
    age = lock_age(store)
    if age is None:
        print("runner: not running")
    elif age < stale_after(s):
        print(f"runner: running (last sign of life {int(age)} s ago)")
    else:
        print(f"runner: probably stopped without cleaning up (no sign of life for {int(age) // 60} min); "
              "garlic-queue run starts a new one")
    return 0


def cmd_show(args, s):
    store = JobStore(s.data_path)
    if args.draft or args.out:
        return show_result_only(store.load(args.job), args.out)
    report = store.reports / f"{args.job}.md"
    if report.is_file():
        print(report.read_text(encoding="utf-8"))
    else:
        job = store.load(args.job)
        print(json.dumps({k: v for k, v in job.items() if k != "state"}, indent=1))
        print("(no report yet: the job hasn't finished)")
    return 0


def cmd_modules(args, s):
    from . import modules
    text, ok = modules.report(s)
    print(text)
    return 0 if ok else 1


# The plain-text guide: GUIDE.txt in the garlic-queue folder, written so a person or a small local model can follow it.
GUIDE = Path(__file__).resolve().parent.parent / "GUIDE.txt"
# Agent tools that need the queue or a model: the command line has its own commands for those.
QUEUE_TOOLS = {"ask_model": "ask", "add_question": "add qa", "add_review": "add review",
               "add_log_triage": "add triage", "list_jobs": "list", "get_result": "show"}


def cmd_guide(args, s):
    """Prints GUIDE.txt (or where it is, with --path)."""
    if args.path:
        print(GUIDE)
        return 0 if GUIDE.is_file() else 1
    try:
        print(GUIDE.read_text(encoding="utf-8"))
    except OSError:
        print(f"the guide isn't there ({GUIDE}): get a complete copy of garlic-queue", file=sys.stderr)
        return 1
    return 0


def plain_number(text):
    """5 -> 5, 0x10 -> 16, 1.5 -> 1.5, anything else stays text (a list item in the shell-safe form)."""
    for convert in (lambda v: int(v, 0), float):
        try:
            return convert(text)
        except ValueError:
            pass
    return text


def tool_arguments(schema, items):
    """name=value words as a tool's arguments, each turned into the type its schema asks for. ValueError if not."""
    props = (schema or {}).get("properties", {})
    out = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise ValueError(f"give each argument as name=value, not {item!r}")
        kind = props.get(name, {}).get("type")
        try:
            if kind == "integer":
                out[name] = int(value, 0)
            elif kind == "number":
                out[name] = float(value)
            elif kind == "boolean":
                if value.lower() not in ("true", "false", "yes", "no", "1", "0", "on", "off"):
                    raise ValueError
                out[name] = value.lower() in ("true", "yes", "1", "on")
            elif kind == "object":                  # JSON, or the shell-safe a=1,b=2 form (no quotes for PowerShell)
                out[name] = json.loads(operands_json(value))
            elif kind == "array":                   # JSON, or the shell-safe 5,2 form
                out[name] = json.loads(value) if value.strip().startswith("[") else \
                    [plain_number(v.strip()) for v in value.split(",") if v.strip()]
            else:
                out[name] = value
        except ValueError:
            shape = {"object": "JSON or a=1,b=2", "array": "JSON or 1,2"}.get(kind, f"a {kind}")
            raise ValueError(f"{name} must be {shape}, not {value!r}") from None
    return out


def cmd_tool(args, s):
    """Runs one of the tools an AI agent gets (x87_eval, value_decode, oracle_exec, ...) from the command line."""
    from . import mcp_server
    if args.profile:
        try:
            config.profile_targets(args.profile)
        except ValueError as e:
            print(str(e).replace("tool_profile", "--profile", 1), file=sys.stderr)
            return 2
        s.tool_profile = args.profile.strip().lower()
    server = mcp_server.McpServer(s, run_queue=False, stdin=io.BytesIO(), stdout=io.BytesIO(), log=lambda m: None)
    tools = {t["name"]: t for t in server.tools() if t["name"] not in QUEUE_TOOLS}
    if not args.name:
        print("Tools (garlic-queue tool NAME name=value ...; garlic-queue tool NAME --help-tool shows its "
              "arguments):")
        for name in sorted(tools):
            print(f"  {name}: {tools[name]['description'].split('. ')[0].rstrip('.')}")
        return 0
    if args.name in QUEUE_TOOLS:
        print(f"{args.name} uses the queue: run garlic-queue {QUEUE_TOOLS[args.name]} instead", file=sys.stderr)
        return 2
    if args.name not in tools:
        print(f"no tool called {args.name!r} here (garlic-queue tool lists them; some need a console or a "
              "profile, see --profile)", file=sys.stderr)
        return 2
    if args.help_tool:
        print(f"{args.name}: {tools[args.name]['description']}")
        schema = tools[args.name].get("inputSchema", {})
        for key, prop in schema.get("properties", {}).items():
            need = " (required)" if key in schema.get("required", []) else ""
            choices = f" one of {', '.join(map(str, prop['enum']))}" if prop.get("enum") else ""
            print(f"  {key}={prop.get('type', 'text')}{need}{choices}  {prop.get('description', '')}".rstrip())
        return 0
    try:
        call = tool_arguments(tools[args.name].get("inputSchema"), args.values)
    except ValueError as e:
        print(f"tool {args.name}: {e}", file=sys.stderr)
        return 2
    result = server.call_tool(args.name, call)
    print(result["content"][0]["text"] if result.get("content") else "")
    return 1 if result.get("isError") else 0


def cmd_mcp(args, s):
    from . import mcp_server     # only loaded when used
    if args.profile:
        try:
            config.profile_targets(args.profile)
        except ValueError as e:
            print(str(e).replace("tool_profile", "--profile", 1), file=sys.stderr)
            return 2
        s.tool_profile = args.profile.strip().lower()
    return mcp_server.run(s, run_queue=not args.no_runner)


def cmd_run(args, s):
    runner = Runner(s, make_client(s), log=lambda m: print(m, flush=True))
    try:
        steps = runner.run(once=args.once, idle_seconds=args.idle, max_steps=args.max_steps)
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted; run again to resume", file=sys.stderr)
        return 130
    print(f"runner finished after {steps} model call(s)")
    return 0


def cmd_stop(args, s):
    store = JobStore(s.data_path)
    if lock_age(store) is None:
        print("no runner is running")
        return 0
    store.root.mkdir(parents=True, exist_ok=True)
    store.stop_file.write_text("stop")
    print("stop requested: the runner exits after the call in flight (that can take up to "
          f"{s.timeout_seconds} s)")
    return 0


def cmd_cancel(args, s):
    status = JobStore(s.data_path).cancel(args.job)["status"]
    print("cancelling: the runner stops this job after the call in flight" if status == "cancelling" else status)
    return 0


def cmd_retry(args, s):
    print(JobStore(s.data_path).retry(args.job)["status"])
    return 0


def cmd_hold(args, s):
    print(JobStore(s.data_path).set_hold(args.job, True)["status"])
    return 0


def cmd_release(args, s):
    print(JobStore(s.data_path).set_hold(args.job, False)["status"])
    return 0


def cmd_route(args, s):
    from . import usage_router

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        raise InputProblem("give a prompt/question to route")
    router = usage_router.UsageRouter(s)
    dec = router.route(
        prompt,
        target_console=args.target,
        prefer_offline=not args.allow_cloud,
        x360_ready=True if args.x360_ready else None,
    )
    if args.json:
        print(json.dumps(dec.to_dict(), indent=2))
        return 0
    if args.handover:
        print(router.compact_handover_card(prompt, decision=dec))
        return 0
    print(f"tier: {dec.tier} -> server={dec.target_server} console={dec.target_console} hold={dec.hold_recommended}")
    print(f"budget: thinking={dec.enable_thinking} cross_check={dec.cross_check} rigor={dec.rigor} max_modules={dec.max_modules} zim={dec.use_zim}")
    if dec.deterministic_cmd:
        print(f"run first (0 tokens): {dec.deterministic_cmd}")
    print(f"reason: {dec.reason}")
    return 0


def cmd_tally(args, s):
    from . import console_use
    print(Tally(s.data_path).markdown(), end="")
    counts = console_use.load(s.data_path)
    if any(counts[w]["calls"] for w in console_use.CONSOLES):
        print("\n## Console use (the instruction oracle)\n")
        for which in console_use.CONSOLES:
            print("- " + console_use.summary(s.data_path, which))
    return 0


def cmd_verdict(args, s):
    Tally(s.data_path).set_verdict(args.call, args.result)
    print(f"call {args.call}: {args.result}")
    return 0


def split_operands(text):
    """--operands as the oracle's client wants it (JSON), and an immediate found among them (or None). Besides JSON
    it takes the shell-safe short form fa=1.5,fc=2,fb=0.25 (no quotes or braces to get past PowerShell or cmd), which
    becomes {"fa": "1.5", ...}. An imm=4 pair in the short form isn't a register: it's returned for --imm (a slip
    small models make when they copy the guide)."""
    text = text.strip()
    if text.startswith("{"):
        return text, None
    pairs, imm = {}, None
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, sep, value = (piece.strip() for piece in part.partition("="))
        if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,15}", name) or not value:
            raise ValueError(f"--operands: give JSON or register=value pairs such as fa=1.5,fb=2 (not {part!r})")
        if name.lower() == "imm":
            imm = value
        else:
            pairs[name] = value
    return json.dumps(pairs), imm


def operands_json(text):
    """--operands as JSON (see split_operands); an imm=... pair is refused here: it has its own input."""
    out, imm = split_operands(text)
    if imm is not None:
        raise ValueError("imm isn't a register: give it on its own (--imm 4, or imm=4 as a separate input)")
    return out


def cmd_find(args, s):
    """Model servers on this PC's own home network, and a set-up server that has moved to a new address (saved to
    the settings unless --no-save). Keys go only to servers found, only to tell which one moved; never shown."""
    from . import find_servers
    nets = find_servers.local_subnets()
    if not nets:
        print("find: this PC isn't on a home network (no private 192.168.x, 10.x or 172.16-31.x address)",
              file=sys.stderr)
        return 1
    if not args.json:
        print("Searching " + ", ".join(map(str, nets)) + " for model servers (about 10 seconds)...", flush=True)
    results, new = find_servers.find(s, nets=nets)
    saved = False
    if any(state in ("moved", "paired") for state, _ in results.values()) and not args.no_save:
        if s.source == "defaults":
            print("find: there's no settings file to save the new address in; run garlic-queue setup first",
                  file=sys.stderr)
        else:
            find_servers.save_moved(s, results, Path(s.source))
            saved = True
    if args.json:
        print(json.dumps({"servers": {name: {"state": state, "address": where}
                                      for name, (state, where) in results.items()},
                          "new": new, "saved": saved}, indent=2))
    else:
        for line in find_servers.report_lines(results, new, saved=saved or not any(
                state in ("moved", "paired") for state, _ in results.values())):
            print(line)
    return 0


def cmd_key(args, s):
    """Saves a server's key in a private file and points the settings at it (garlic_queue/keys.py). Never shown."""
    from . import keys
    server = args.server or "main"
    if s.source == "defaults" and server == "main":
        # No settings file yet (the key comes before Connect when the server refuses without it): make one from
        # the example, like the window's Save key does, so the key has a file to point from.
        made = settings_target(args.config)
        if not made.is_file():
            made.parent.mkdir(parents=True, exist_ok=True)
            made.write_text(EXAMPLE.read_text(encoding="utf-8") if EXAMPLE.is_file() else "", encoding="utf-8")
        s = replace(s, source=str(made))
    elif s.source == "defaults":
        print("key: there's no settings file yet. Connect the first server first (sh garlic.sh connect ADDRESS)",
              file=sys.stderr)
        return 1
    if server != "main" and server not in (s.servers or {}) and server not in (s.planned_servers or {}):
        print(f"key: there's no [servers.{server}] table in {s.source}; add it first (README section 9e)",
              file=sys.stderr)
        return 2
    try:
        if args.from_file:
            text = Path(args.from_file).expanduser().read_text(encoding="utf-8-sig", errors="replace")
        else:
            text = keys.read_typed()
        path = keys.save(Path(s.source), text, server)
    except (OSError, ValueError) as e:
        print(f"key: {e}", file=sys.stderr)
        return 1
    title = "the first server" if server == "main" else f"server {server}"
    print(f"Saved the key for {title} in {path} (only your user account can read it).")
    print(f"The settings ({s.source}) now use that file. The key was not shown and is not in the garlic-queue folder.")
    if args.from_file:
        print("You can now delete the copy you read it from (for example on a USB stick).")
    return 0


def settings_target(explicit=None):
    """The settings file garlic-queue reads, or where a new one goes (the folder's settings.toml for an unzipped
    copy, the user config folder for an installed one)."""
    try:
        return config.find_config(explicit) or config.user_config_path()
    except FileNotFoundError:
        return Path(explicit).expanduser()


def cmd_connect(args, s):
    """The window's Connect button from a terminal: finds the server (on this computer when no address is given),
    picks a model, asks one tiny question and saves the address in the settings. Never shows a key."""
    from . import gui
    target = settings_target(args.config)
    settings, message = gui.connect(s, args.address or "")
    if settings is None:
        message = message.replace("Open Advanced settings, type it in the Key box and press Save key (it's never "
                                  "shown), then press Connect again.",
                                  "Save it once with: sh garlic.sh key   (Windows: .\\garlic.bat key; nothing shows "
                                  "while you type it), then run this connect command again.")
        message = message.replace("Then press the button again.", "Then run this command again.")
        message = message.replace("Type its address in the box and press Connect.",
                                  "Give its address: sh garlic.sh connect 192.168.1.50:8080")
        print(logs.mask(message), file=sys.stderr)
        return 1
    try:
        gui.save_form(target, settings)
    except (OSError, ValueError) as e:
        print(f"connect: not saved: {logs.mask(e)}", file=sys.stderr)
        return 1
    print(logs.mask(message))
    print(f"Saved in {target}. Next: sh garlic.sh doctor")
    return 0


def cmd_shortcut(args, s):
    """A click-to-open shortcut for the window (garlic_queue/shortcut.py)."""
    from . import shortcut
    try:
        path, words = shortcut.make(dry_run=args.dry_run)
    except OSError as e:
        print(f"shortcut: {e}", file=sys.stderr)
        return 1
    print(("Would make " if args.dry_run else "Made ") + str(path))
    print(words)
    return 0


def cmd_cod3_overnight(args, s):
    """Run overnight hands-off CoD3 PS3 / Xbox 360 oracle tests (no LLM)."""
    from . import cod3_overnight_oracle
    res = cod3_overnight_oracle.Cod3OvernightRunner(s).run(
        mode=args.mode,
        hours=args.hours,
        loops=args.loops,
        cases_per_cycle=args.cases_per_cycle,
        seed=args.seed,
        log_fn=print,
    )
    return 0 if res["ok"] else 1


def cmd_cod3_oracle(args, s):
    """Run deterministic CoD3 PS3 / Xbox 360 hardware oracle verification packs (no LLM)."""
    from . import cod3_oracle_tests
    res = cod3_oracle_tests.Cod3OracleSuiteRunner(s).run(
        mode=args.mode,
        pack=args.pack,
        log_fn=print,
    )
    return 0 if res["ok"] else 1


def cmd_oracle(args, s):
    """The PS3 / Xbox 360 instruction oracle (README section 9b): status, or any of its client's commands."""
    from . import consoles
    if args.oracle_command == "jobs":
        from . import oracle_jobs
        rest = list(args.rest)
        if rest and rest[0] == "--":
            rest = rest[1:]
        return oracle_jobs.main(rest, load=lambda: s)
    if args.oracle_command == "stick":
        from . import x360_stick
        rest = list(args.rest)
        if rest and rest[0] == "--":
            rest = rest[1:]
        return x360_stick.main(rest, load=lambda: s)
    if args.oracle_command == "update":
        from . import x360_update
        rest = list(args.rest)
        if rest and rest[0] == "--":
            rest = rest[1:]
        return x360_update.main(rest, load=lambda: s)
    if args.oracle_command == "status":
        from . import console_use
        for text in consoles.status_lines(s):
            print(text)
        print("Use through garlic-queue:")
        for which in console_use.CONSOLES:
            print("  " + console_use.summary(s.data_path, which))
        if console_use.total_line(s.data_path):
            print("  " + console_use.total_line(s.data_path))
        return 0 if not consoles.oracle_problem(s) else 1
    rest, on, given = [], args.on, list(args.rest)
    while given:                    # --on may come anywhere after the command (the rest goes to the oracle's client)
        item = given.pop(0)
        if item == "--on" and given:
            on = given.pop(0)
        elif item.startswith("--on="):
            on = item.split("=", 1)[1]
        elif item != "--":
            rest.append(item)
    if on not in (None, "ps3", "x360", "both"):
        print("oracle: --on must be ps3, x360 or both", file=sys.stderr)
        return 2
    try:
        imm_given = any(item == "--imm" or item.startswith("--imm=") for item in rest)
        for i, item in enumerate(list(rest)):
            imm = None
            if item == "--operands" and i + 1 < len(rest):
                rest[i + 1], imm = split_operands(rest[i + 1])
            elif item.startswith("--operands="):
                text, imm = split_operands(item.split("=", 1)[1])
                rest[i] = "--operands=" + text
            if imm is not None:             # imm=4 written among the registers: it goes to --imm
                if imm_given:
                    raise ValueError("--operands: imm is given twice (in --operands and as --imm)")
                rest += ["--imm", imm]
                imm_given = True
    except ValueError as e:
        print(f"oracle: {e}", file=sys.stderr)
        return 2
    try:
        code, output = consoles.run_client(s, args.oracle_command, rest, on=on)
    except ValueError as e:
        print(f"oracle: {e}", file=sys.stderr)
        return 2
    print(output)
    if args.oracle_command == "exec" and on in ("ps3", "both") and "--op" in rest:
        note = consoles.mode_note("ps3", rest[rest.index("--op") + 1] if rest.index("--op") + 1 < len(rest) else "")
        if note:
            print("note: " + note, file=sys.stderr)
    return code


def cmd_logs(args, s):
    """Where the logs are, their last lines, or a debug report."""
    folder = logs.folder()
    if folder is None:
        print("the log folder can't be written (check the data folder: garlic-queue doctor)", file=sys.stderr)
        return 1
    if args.report:
        sections = []
        for title, command in (("garlic-queue doctor --no-chat", lambda: cmd_doctor(argparse.Namespace(no_chat=True, config_problem=args.config_problem), s)),
                               ("garlic-queue config", lambda: cmd_config(args, s))):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    command()
                except Exception as e:  # noqa: BLE001 - the report must still be written
                    print(f"({type(e).__name__}: {e})")
            sections.append((title, out.getvalue()))
        path = logs.write_report(sections)
        print(f"debug report written: {path}\nIt holds no keys or passwords; read it before you share it.")
        return 0
    name = logs.CONSOLE_LOG if args.console else logs.MAIN_LOG
    print(f"logs folder: {folder}\n--- last lines of {name} ---")
    for line in logs.tail(name, args.lines):
        print(line)
    return 0


def cmd_config(args, s):
    shown = {k: v for k, v in vars(s).items() if k != "source"}
    shown["api_key"] = "(set)" if s.api_key else "(not set)"
    print(f"# from: {s.source}")
    for k, v in shown.items():
        print(f"{k} = {v!r}")
    return 0


# --------------------------------------------------------------------------- wiki
def _wiki_problem(wiki):
    """None when articles can be read, else what's wrong, in words for the user."""
    try:
        wiki.info()
        wiki.get_any()
        return None
    except LookupError as e:
        return str(e)


def cmd_wiki_use(args, s):
    from . import zimfile
    path = Path(args.path.strip().strip('"').strip("'")).expanduser()
    if path.suffix.lower() == ".zimaa":               # the first part of a split download: use its common name
        path = path.with_suffix(".zim")
    if not zimfile.zim_exists(path):
        print(f"{BAD} no file at {path}\nTip: drag the .zim file onto this window to paste its exact location, "
              "and put quotes around it if it has spaces.")
        return 1
    if path.suffix.lower() != ".zim":
        print(f"{BAD} {path.name} isn't a .zim file (an unfinished download ends in .part or .crdownload; let it finish)")
        return 1
    path = path.absolute()
    wiki = ZimWiki(str(path))
    try:
        facts = wiki.info()
    except LookupError as e:
        print(f"{BAD} {e}")
        return 1
    print(f"{OK} opened it: {facts.get('title', path.name)}, {facts.get('article_count', '?')} articles"
          + (f", in {facts['language']}" if facts.get("language") else ""))
    problem = _wiki_problem(wiki)
    if problem:
        print(f"{NOTE} it can't read articles on this computer yet: {problem}")
    target = Path(s.source) if s.source != "defaults" else config.user_config_path()
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    stored = path
    try:                            # inside the settings file's folder: store it relative, so the folder can move
        stored = path.relative_to(target.absolute().parent)
    except ValueError:
        pass
    config.set_value_in_file(target, "wiki_zim", str(stored))
    print(f"{OK} saved in your settings ({target})\n\nTry it:  garlic-queue wiki get \"Moon\"")
    return 0


def cmd_wiki_get_reader(args, s):
    """Installs libzim into garlic-queue's own libs folder (never into the system's Python), with pip --target, which
    works even where a system refuses ordinary pip installs."""
    import subprocess
    from .wiki import libzim_installed, reader_folder
    if libzim_installed():
        print(f"{OK} libzim is already here: nothing to do")
        return 0
    folder = reader_folder()
    pip = subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True, text=True)
    if pip.returncode != 0:
        print(f"{BAD} this Python has no pip, so libzim can't be downloaded.\n"
              "That's fine: garlic-queue reads .zim files by itself too. For newer files it needs a zstd program:\n"
              "  Debian/Ubuntu: sudo apt install zstd        Fedora: sudo dnf install zstd\n"
              "Or add pip (Debian/Ubuntu: sudo apt install python3-pip) and run this again.")
        return 1
    print(f"Downloading libzim (about 10 MB) into {folder} ...\n(only garlic-queue uses it; nothing else on this "
          "computer changes)")
    done = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                           "--upgrade", "--only-binary", ":all:", "--target", str(folder), "libzim"])
    if done.returncode != 0 or not libzim_installed():
        print(f"{BAD} libzim couldn't be installed (see pip's message above). The encyclopedia still works with "
              "garlic-queue's own reader; `garlic-queue wiki check` says whether it can read your file.")
        return 1
    print(f"{OK} libzim installed. Check it with:  garlic-queue wiki check")
    return 0


def cmd_wiki_off(args, s):
    if s.source == "defaults":
        print("the encyclopedia isn't set up, so there's nothing to turn off")
        return 0
    config.set_value_in_file(Path(s.source), "wiki_zim", "")
    print(f"{OK} encyclopedia turned off (the .zim file itself was not touched; delete it yourself if you want the "
          "space back)")
    return 0


def cmd_wiki_check(args, s):
    wiki = open_multi_wiki(s) if not s.wiki_zim else ZimWiki(s.wiki_path)
    if wiki is None:
        print(f"{BAD} no encyclopedia file or folder set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    try:
        facts = wiki.info()
    except LookupError as e:
        print(f"{BAD} {e}")
        return 1
    print(f"{OK} {facts.get('title', 'encyclopedia')}: {facts.get('article_count', '?')} articles, "
          f"{facts['size_mb']} MB" + (f", in {facts['language']}" if facts.get("language") else ""))
    print(f"{OK} read with {facts['reader']}")
    problem = _wiki_problem(wiki)
    if problem:
        print(f"{BAD} articles can't be read here yet: {problem}")
        return 1
    print(f"{OK if facts.get('has_title_index') is True else NOTE} title search "
          f"{'available' if facts.get('has_title_index') is True else 'not available (exact titles only)'}")
    print("\nReady. Ask with:  garlic-queue ask --wiki \"your question\"")
    return 0


def cmd_wiki_get(args, s):
    wiki = open_multi_wiki(replace(s, wiki_max_chars=args.chars)) if not s.wiki_zim else ZimWiki(s.wiki_path, args.chars)
    if wiki is None:
        print(f"{BAD} no encyclopedia file or folder set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    try:
        print(wiki.get(args.title))
        return 0
    except LookupError as e:
        print(f"{BAD} {e}")
        close = wiki.suggest(args.title, 5) if str(e) == "not found" else []
        if close:
            print("Did you mean: " + ", ".join(t for _, t in close))
        return 1


def cmd_wiki_search(args, s):
    wiki = open_multi_wiki(s) if not s.wiki_zim else ZimWiki(s.wiki_path)
    if wiki is None:
        print(f"{BAD} no encyclopedia file or folder set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    try:
        wiki.info()
    except LookupError as e:
        print(f"{BAD} {e}")
        return 1
    found = wiki.suggest(args.words, args.limit)
    for _, title in found:
        print(title)
    if not found:
        print("no matching titles (try an exact title with: wiki get)")
    return 0 if found else 1


def cmd_wiki_updates(args, s):
    from . import zim_manager
    installed = zim_manager.discover_zims(s, include_gvfs=True)
    if installed:
        print("Installed / reachable .zim archives:")
        for z in installed:
            net = " [NET]" if z.is_network else " [LOCAL]"
            print(f"  - {z.filename} ({z.corpus}, {z.date_tag or 'undated'}, {z.size_mb:,.1f} MB{net})")
    recs = zim_manager.check_for_updates(installed)
    print("\nOfficial Kiwix HTTPS Catalog:")
    for r in recs:
        mark = "NEW/UPDATE" if r["update_available"] else r["status"].upper()
        print(f"  [{mark}] {r['id']}: installed={r['local_date'] or 'none'} latest={r['latest_file'] or '-'} ({r['status']})")
    return 0


def cmd_wiki_download(args, s):
    from . import zim_manager
    url = args.target
    if not url.startswith("https://"):
        installed = zim_manager.discover_zims(s, include_gvfs=True)
        recs = {r["id"]: r for r in zim_manager.check_for_updates(installed)}
        match = recs.get(url)
        if not match or not match.get("latest_url"):
            raise ValueError(f"Unknown ZIM id {url!r} or mirror offline. Pass an official Kiwix https:// URL or check id via `wiki updates`.")
        url = match["latest_url"]
    last_pct = [-1]

    def prog(done_b, total_b):
        if total_b:
            pct = int(done_b * 100 / total_b)
            if pct >= last_pct[0] + 5 or pct == 100:
                last_pct[0] = pct
                print(f"  downloading: {done_b / (1024 * 1024):.1f} / {total_b / (1024 * 1024):.1f} MB ({pct}%)", flush=True)

    out = zim_manager.download_zim(url, args.dest, overwrite=args.overwrite, on_progress=prog)
    print(f"{OK} saved {out}")
    return 0


def cmd_fleet(args, s):
    from . import dashboard_tab, fleet
    snap = dashboard_tab.dashboard_snapshot(s, check_live=not args.offline)
    if args.json:
        print(json.dumps(snap, indent=2))
        return 0
    ks = snap["killswitch"]
    cnt = snap["counts"]
    print("=== garlic-queue Fleet Dashboard ===")
    if ks["engaged"]:
        print(f"KILLSWITCH : ■ [KILL] MASTER OFF — {ks['reason'] or 'engaged'}")
    else:
        print("KILLSWITCH : ● [ON] Active (systems ready)")
    print(f"AI Servers : {cnt['llm_online']}/{cnt['llm_total']} online ({cnt['llm_busy']} busy)")
    for row in snap["llms"]:
        info = " · ".join(x for x in (row.get("model"), row.get("metrics"), row.get("used")) if x)
        print(f"  {row['badge']:10s} #{row['rank']} {row['title']} [{row['machine_type']}]" + (f" · {info}" if info else ""))
    print(f"Consoles   : {cnt['oracle_online']}/{cnt['oracle_total']} online")
    for orow in snap["oracles"]:
        print(f"  {orow['badge']:10s} {orow['label']} ({orow['type']}) @ {orow.get('url') or 'unset'}")
    if snap["conflicts"]:
        print("Conflicts  :")
        for c in snap["conflicts"]:
            print(f"  ▲ [WARN] {c}")
    if snap["workflows"]:
        print("Workflows  :")
        for wf in snap["workflows"]:
            b, _l, _d = fleet.symbol_for("kill" if ks["engaged"] else ("working" if wf["state"] == "running" else wf["state"]))
            print(f"  {b:10s} {wf['title']} — {wf['summary']}")
    print(f"ZIMs       : {len(snap['zims'])} reachable")
    return 0


def cmd_killswitch(args, s):
    from . import handoff_workflow, killswitch
    act = args.action
    cid = str(getattr(args, "console", "") or "").strip().lower()
    if cid:
        if act == "on":
            st = killswitch.engage_console(s, cid, why=args.reason or f"CLI {cid.upper()} killswitch ON")
            print(f"■ [KILL] {cid.upper()} KILLSWITCH ON ({st['sentinel_file']})")
            return 0
        if act == "off":
            st = killswitch.clear_console(s, cid)
            print(f"● [ON] {cid.upper()} Killswitch cleared.")
            if st["engaged"]:
                print(f"▲ [WARN] Global Master Killswitch is still ON: {st['reason']}")
                return 1
            return 0
        st = killswitch.console_status(s, cid)
        if st["engaged"]:
            scope = f"{cid.upper()} KILLSWITCH" if st["individual"] else "MASTER KILLSWITCH"
            print(f"■ [KILL] {scope} ON: {st['reason'] or 'stop flag present'}")
            return 1
        print(f"● [ON] {cid.upper()} Killswitch is OFF (ready)")
        return 0
    if act == "on":
        st = handoff_workflow.engage_killswitch_and_stop_all(s, why=args.reason or "Engaged via CLI")
        print(f"■ [KILL] MASTER KILLSWITCH ON ({st['master_off_file']})")
        return 0
    if act == "off":
        st = killswitch.clear(s)
        print("● [ON] Master Killswitch flags cleared.")
        if st["engaged"]:
            print(f"▲ [WARN] Still engaged via environment: {', '.join(st['sources'])}")
            return 1
        return 0
    st = killswitch.status(s)
    indiv = killswitch.engaged_consoles(s)
    if st["engaged"]:
        print(f"■ [KILL] MASTER KILLSWITCH ON: {st['reason'] or 'stop flag present'}")
        for src in st["sources"]:
            print(f"  source: {src}")
        if indiv:
            print(f"  per-console ON: {', '.join(indiv)}")
        return 1
    if indiv:
        print(f"● [ON] Master Killswitch is OFF (ready) · per-console ON: {', '.join(indiv)}")
        return 0
    print("● [ON] Master Killswitch is OFF (ready)")
    return 0


def cmd_deploy(args, s):
    from . import console_deploy
    res = console_deploy.deploy_artifact(
        s,
        args.console_type,
        args.host,
        args.artifact,
        port=args.port,
        method=args.method or "",
        remote_dir=args.remote_dir or "",
        remote_filename=args.remote_filename or "",
        username=args.user or "anonymous",
        password=args.password or "",
        dry_run=args.dry_run,
        trigger_ps3_install=args.ps3_install,
    )
    print(f"{OK} {res['message']}")
    return 0


def cmd_build_apk(args, s):
    from . import android_apk_builder
    if args.check:
        res = android_apk_builder.inspect_android_project(s, work_dir=args.work_dir or None)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    res = android_apk_builder.build_android_apk(
        s,
        work_dir=args.work_dir or None,
        install_adb=args.adb,
        copy_mtp=args.mtp,
        mtp_uri=args.mtp_uri,
        dry_run=args.dry_run,
        log_fn=print,
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def cmd_workflow(args, s):
    from . import handoff_workflow
    act = args.action
    if act == "list":
        rows = handoff_workflow.list_workflows(s)
        if not rows:
            print("No auto_jobs, status_files, or workspace workflows configured.")
            return 0
        for w in rows:
            print(f"  [{w.state}] {w.id}: {w.title} — {w.summary}")
        return 0
    if not args.workflow_id:
        raise ValueError(f"workflow {act} requires a workflow ID (see: garlic-queue workflow list)")
    if act == "start":
        print(f"{OK} {handoff_workflow.start_workflow(s, args.workflow_id)}")
        return 0
    print(f"{OK} {handoff_workflow.stop_workflow(s, args.workflow_id)}")
    return 0


# --------------------------------------------------------------------------- parser
def build_parser():
    p = argparse.ArgumentParser(prog="garlic-queue", description="Ask a local LLM server questions and run "
                                "hands-off job queues against it.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--config", help="path to a config file (TOML)")
    p.add_argument("--debug", action="store_true",
                   help="log everything (also printed on screen); the logs are in the data folder's logs folder")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("doctor", help="check the setup and say what is missing")
    d.add_argument("--no-chat", action="store_true", help="skip the test question")
    d.set_defaults(func=cmd_doctor)

    i = sub.add_parser("init", help="write a starter config file")
    i.add_argument("path", nargs="?", help="where to write it (default: settings.toml in the garlic-queue folder for an unzipped copy, or your user config folder for an installed one)")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    su = sub.add_parser("setup", aliases=["window"],
                        help="open the window: connect to your model, ask questions, run the queue, set up the consoles")
    su.add_argument("--light", action="store_true", help="light colors instead of the dark theme")
    su.add_argument("--dark", action="store_true", help="dark colors (default)")
    su.add_argument("--tab", help="the tab to show first, by its title: Dashboard, Connect, Ask, Jobs, Models, Schedules, Consoles or Guide")
    su.set_defaults(func=cmd_setup)

    a = sub.add_parser("ask", help="ask one question and print the answer")
    a.add_argument("question", help="the question; '-' reads stdin, '@file.txt' reads a file (keep the single quotes in PowerShell)")
    a.add_argument("--system", help="a system prompt")
    a.add_argument("--topic", help="short label for the tally (default: start of the question)")
    a.add_argument("--max-tokens", type=bounded(16, 32768), help="longest answer, 16..32768 tokens")
    a.add_argument("--wiki", action="store_true", help="let the model look things up in the offline wiki")
    a.add_argument("--consoles", action="store_true",
                   help="let the model run PowerPC instructions on your PS3 / Xbox 360 (the instruction oracle) "
                        "while it answers")
    a.add_argument("--modules", action="store_true",
                   help="let the model use your modules, such as the calculator (garlic-queue modules lists them)")
    a.add_argument("--think", choices=THINK_CHOICES, help=THINK_HELP)
    a.add_argument("--server", help="ask this server only (a [servers.NAME] name, or main): to check one of "
                                    "several servers. Without it the question goes to whichever is free")
    a.set_defaults(func=cmd_ask)

    q = sub.add_parser("add", help="add a job to the queue")
    q.add_argument("kind", nargs="?", choices=sorted(tasks.TASK_TYPES), help="task type")
    q.add_argument("--spec", help="a JSON file with the job's settings (see examples/)")
    q.add_argument("--track", help="track name; the runner takes turns between tracks")
    q.add_argument("--name", help="a label shown in list and in the report (default: the file or log name)")
    q.add_argument("--priority", type=bounded(-1000, 1000), default=0, help="-1000..1000, higher runs first")
    q.add_argument("--think", choices=THINK_CHOICES, help=THINK_HELP)
    q.add_argument("--prompt", help="qa: the question ('-' stdin, '@file.txt' a file)")
    q.add_argument("--wiki", action="store_true", help="qa: let the model look things up in the offline wiki")
    q.add_argument("--consoles", action="store_true",
                   help="qa: let the model run PowerPC instructions on your PS3 / Xbox 360 while it answers")
    q.add_argument("--modules", action="store_true", help="qa: let the model use your modules while it answers")
    q.add_argument("--goal", help="review: what the rewrite should achieve")
    q.add_argument("--original", help="review: the text to rewrite ('-' stdin, '@file.txt' a file)")
    q.add_argument("--file", help="review: read the original from this file")
    q.add_argument("--forbid", action="append", help="review: regex the final draft must not match (repeatable)")
    q.add_argument("--max-passes", type=bounded(1, 50), help="review: 1..50 (default 5)")
    q.add_argument("--log", help="triage: log file to judge")
    q.add_argument("--exit-code", type=bounded(-2**31, 2**32 - 1), help="triage: the program's exit code")
    q.add_argument("--fail-pattern", action="append", help="triage: regex meaning FAIL (repeatable)")
    q.add_argument("--warn-pattern", action="append", help="triage: regex meaning WARN (repeatable)")
    q.add_argument("--wait", action="store_true",
                   help="wait until the job is finished and print its result (needs a runner: garlic-queue run)")
    q.set_defaults(func=cmd_add)

    sub.add_parser("list", help="list jobs and the runner's state").set_defaults(func=cmd_list)
    sub.choices["list"].add_argument("--all", action="store_true")

    sh = sub.add_parser("show", help="print a job's report")
    sh.add_argument("job")
    sh.add_argument("--draft", action="store_true", help="print only the result: a review's final draft or a qa answer")
    sh.add_argument("--out", help="save only the result to this file (UTF-8)")
    sh.set_defaults(func=cmd_show)

    r = sub.add_parser("run", help="work through the queue (resumes where it left off)")
    r.add_argument("--once", action="store_true", help="exit when the queue is empty")
    r.add_argument("--idle", type=bounded(1, 3600), default=30, help="seconds to wait when the queue is empty, 1..3600")
    r.add_argument("--max-steps", type=bounded(0, 1_000_000), default=0, help="stop after this many model calls (0 = no limit)")
    r.set_defaults(func=cmd_run)

    sub.add_parser("stop", help="ask a running runner to exit").set_defaults(func=cmd_stop)
    for name, func in (("cancel", cmd_cancel), ("retry", cmd_retry), ("hold", cmd_hold), ("release", cmd_release)):
        c = sub.add_parser(name, help=f"{name} a job")
        c.add_argument("job")
        c.set_defaults(func=func)
    sub.add_parser("tally", help="print the use tally as Markdown").set_defaults(func=cmd_tally)
    v = sub.add_parser("verdict", help="record how a call's answer held up")
    v.add_argument("call", type=bounded(1, 10**9))
    v.add_argument("result")
    v.set_defaults(func=cmd_verdict)
    sub.add_parser("config", help="show the settings in use (the key is never shown)").set_defaults(func=cmd_config)
    m = sub.add_parser("mcp", help="be a tool for an AI agent (Cline, LM Studio...): an MCP server on stdin/stdout")
    m.add_argument("--no-runner", action="store_true", help="only add jobs; don't work through the queue here")
    m.add_argument("--profile", metavar="CONSOLES",
                   help="which consoles' helper tools to list: all, none, or any of xbox, x360, ps3 separated by "
                        "commas (default: the tool_profile setting)")
    m.set_defaults(func=cmd_mcp)

    c3o = sub.add_parser("cod3-overnight", help="run overnight hands-off CoD3 PS3 / X360 oracle soak (no LLM)")
    c3o.add_argument("--mode", default="x360", choices=["offline", "ps3", "x360", "both", "compare"])
    c3o.add_argument("--hours", type=float, default=8.0)
    c3o.add_argument("--loops", type=int, default=0)
    c3o.add_argument("--cases-per-cycle", type=int, default=250)
    c3o.add_argument("--seed", type=int, default=20261216)
    c3o.set_defaults(func=cmd_cod3_overnight)

    o = sub.add_parser("oracle", help="check instructions on a real PS3 / Xbox 360 (the instruction oracle)",
                       description="Runs the oracle's own client with your console addresses and keys filled in. "
                                   "Anything after the command goes to it, e.g.: garlic-queue oracle exec --op fres "
                                   "--operands '{\"fb\":\"0x3ff8000000000000\"}'. Keys are never shown.")
    o.add_argument("oracle_command", choices=["status", "selftest", "exec", "record", "compare", "compare-all",
                                              "sweep", "replay", "cases", "jobs", "stick", "update", "rust", "c", "verify"])
    o.add_argument("--on", choices=["ps3", "x360", "both"], help="which console (default: what the command needs)")
    o.add_argument("rest", nargs=argparse.REMAINDER, help="options for the oracle's client (see its --help)")
    o.set_defaults(func=cmd_oracle)

    c3 = sub.add_parser("cod3-oracle", help="run CoD3-targeted PS3 / Xbox 360 oracle verification packs (no LLM)")
    c3.add_argument("--mode", default="offline", choices=["offline", "ps3", "x360", "compare"])
    c3.add_argument("--pack", default="all", choices=["all", "cod3_32bit_cr_carry", "cod3_fpu_nan_fpscr",
                                                      "cod3_vmx_vmx128_shader", "cod3_d3d_vertex_packing",
                                                      "cod3_mem_endian_cache"])
    c3.set_defaults(func=cmd_cod3_oracle)

    fd = sub.add_parser("find", help="find the model servers on your home network (a laptop, a PC, a PS4) and "
                                     "follow a set-up server to its new address")
    fd.add_argument("--no-save", action="store_true", help="only show; don't write a moved server's new address")
    fd.add_argument("--json", action="store_true", help="the result as JSON, for programs")
    fd.set_defaults(func=cmd_find)
    ky = sub.add_parser("key", help="save a server's key once, in a private file (no variable to set each time)",
                        description="Asks for the key without showing it (or reads the first line of --from-file), "
                                    "saves it where only your account can read it, outside the garlic-queue folder, "
                                    "and points the settings at it. The key is never shown.")
    ky.add_argument("--server", metavar="NAME", help="a [servers.NAME] server instead of the first one")
    ky.add_argument("--from-file", metavar="PATH", help="read the key from this file (for example api.key on a USB "
                                                        "stick from the Windows server suite)")
    ky.set_defaults(func=cmd_key)
    cn = sub.add_parser("connect", help="the window's Connect button from a terminal: find your model server, "
                                        "test it and save its address",
                        description="Without an address: looks for LM Studio, Ollama or llama.cpp on this computer. "
                                    "With one (a PS4 or another computer, like 192.168.1.50:8080): tries that. Asks "
                                    "one tiny test question, then saves the address and model in the settings.")
    cn.add_argument("address", nargs="?", help="the server's address, like 192.168.1.50:8080 (leave out for this "
                                                "computer)")
    cn.set_defaults(func=cmd_connect)
    sc = sub.add_parser("shortcut", help="add a shortcut that opens the window (app menu on Linux, Desktop on "
                                         "Windows and macOS)")
    sc.add_argument("--dry-run", action="store_true", help="only say where it would go")
    sc.set_defaults(func=cmd_shortcut)
    gd = sub.add_parser("guide", help="print the step-by-step guide (GUIDE.txt), for you or your model to read")
    gd.add_argument("--path", action="store_true", help="only say where GUIDE.txt is")
    gd.set_defaults(func=cmd_guide)
    tl = sub.add_parser("tool", help="run one of the agents' tools here: x87_eval, value_decode, oracle_exec ...",
                        description="Without a name: lists the tools. With one: runs it, e.g. garlic-queue tool "
                                    "value_decode mode=float value=1.5 format=f32. Objects and lists are JSON or "
                                    "the comma form, e.g. operands=fa=1.5,fb=2 or imm=5,2.")
    tl.add_argument("name", nargs="?", help="the tool")
    tl.add_argument("values", nargs="*", metavar="name=value", help="its arguments")
    tl.add_argument("--profile", metavar="CONSOLES",
                    help="which consoles' tools: all, none, or any of xbox, x360, ps3 (default: tool_profile)")
    tl.add_argument("--help-tool", action="store_true", help="show the tool's arguments instead of running it")
    tl.set_defaults(func=cmd_tool)
    sub.add_parser("modules", help="list your modules (helpers for the model, tools for agents) and check them",
                   description="Names your modules folder, then lists every module with what it adds and any "
                               "problem. docs/ADDING-MODULES.md says how to write one.").set_defaults(
        func=cmd_modules)
    lg = sub.add_parser("logs", help="show where the logs are and their last lines, or make a debug report")
    lg.add_argument("--lines", type=bounded(1, 5000), default=40, help="how many lines to show (1..5000)")
    lg.add_argument("--console", action="store_true", help="the console oracle's log instead of the main one")
    lg.add_argument("--report", action="store_true",
                    help="write a debug report (checks, settings without keys, both logs' ends) to attach when "
                         "asking for help")
    lg.set_defaults(func=cmd_logs)

    w = sub.add_parser("wiki", help="set up and test the offline encyclopedia")
    wsub = w.add_subparsers(dest="wiki_command", required=True)
    wu = wsub.add_parser("use", help="point garlic-queue at your .zim file and save it in your settings")
    wu.add_argument("path")
    wu.set_defaults(func=cmd_wiki_use)
    wsub.add_parser("check", help="check that the encyclopedia works").set_defaults(func=cmd_wiki_check)
    wsub.add_parser("off", help="stop using the encyclopedia (the file is kept)").set_defaults(func=cmd_wiki_off)
    wg = wsub.add_parser("get", help="print the start of an article (no model involved)")
    wg.add_argument("title")
    wg.add_argument("--chars", type=bounded(100, 100_000), default=1500, help="100..100000")
    wg.set_defaults(func=cmd_wiki_get)
    ws = wsub.add_parser("search", help="list article titles that match some words")
    ws.add_argument("words")
    ws.add_argument("--limit", type=bounded(1, 100), default=10, help="1..100")
    ws.set_defaults(func=cmd_wiki_search)
    wsub.add_parser("get-reader", help="download libzim into garlic-queue's own folder (optional: garlic-queue "
                                       "reads .zim files by itself too)").set_defaults(func=cmd_wiki_get_reader)
    wsub.add_parser("updates", help="check official Kiwix HTTPS mirrors for newer Wikipedia / StackOverflow .zim files").set_defaults(
        func=cmd_wiki_updates)
    wd = wsub.add_parser("download", help="download a .zim file from an official Kiwix HTTPS mirror safely")
    wd.add_argument("target", help="catalog id (see: wiki updates) or official Kiwix https:// URL")
    wd.add_argument("dest", help="destination folder path")
    wd.add_argument("--overwrite", action="store_true", help="allow overwriting an existing .zim file")
    wd.set_defaults(func=cmd_wiki_download)

    fl = sub.add_parser("fleet", aliases=["dashboard", "health"], help="show live LLM + Console Oracle fleet status")
    fl.add_argument("--offline", action="store_true", help="skip live network probes")
    fl.add_argument("--json", action="store_true", help="print JSON snapshot")
    fl.set_defaults(func=cmd_fleet)

    ks = sub.add_parser("killswitch", help="check, engage (on), or clear (off) the global or per-console Killswitch")
    ks.add_argument("action", nargs="?", default="status", choices=["status", "on", "off"])
    ks.add_argument("--console", default="", help="optional console id (e.g. ps3, x360, ps4) for per-console killswitch")
    ks.add_argument("--reason", default="", help="reason to record when turning ON")
    ks.set_defaults(func=cmd_killswitch)

    dp = sub.add_parser("deploy", help="safely deploy .xex / .pkg / .elf over private LAN to an ethernet console")
    dp.add_argument("console_type", choices=["x360", "ps3", "ps4", "ps5", "ps2", "xbox", "wiiu", "switch"])
    dp.add_argument("host", help="private LAN IP address of the console")
    dp.add_argument("artifact", help="local .xex / .pkg / .elf / .bin / .xbe / .nro file path")
    dp.add_argument("--port", type=bounded(1, 65535), default=None)
    dp.add_argument("--method", choices=["ftp", "elfldr", "binloader", "netloader"], default="")
    dp.add_argument("--remote-dir", default="")
    dp.add_argument("--remote-filename", default="")
    dp.add_argument("--user", default="anonymous")
    dp.add_argument("--password", default="")
    dp.add_argument("--dry-run", action="store_true")
    dp.add_argument("--ps3-install", action="store_true", help="also request webMAN /install.ps3 after PS3 FTP upload")
    dp.set_defaults(func=cmd_deploy)

    apk = sub.add_parser("build-apk", help="build the Console Oracle Android companion APK")
    apk.add_argument("--check", action="store_true", help="inspect Android SDK, Gradle, and APK status without building")
    apk.add_argument("--work-dir", default="", help="override Android build/cache work directory")
    apk.add_argument("--adb", action="store_true", help="install built APK via adb install -r")
    apk.add_argument("--mtp", action="store_true", help="copy built APK to connected Android device via MTP")
    apk.add_argument("--mtp-uri", default="", help="explicit mtp:// device URI (auto-detected if omitted)")
    apk.add_argument("--dry-run", action="store_true", help="preview build command and paths without executing")
    apk.set_defaults(func=cmd_build_apk)

    wf = sub.add_parser("workflow", help="list, start, or stop offline automatic handoff workflows")
    wf.add_argument("action", nargs="?", default="list", choices=["list", "start", "stop"])
    wf.add_argument("workflow_id", nargs="?", default="")
    wf.set_defaults(func=cmd_workflow)

    rt = sub.add_parser("route", help="pick the cheapest local oracle/model tier for a prompt to save chat usage")
    rt.add_argument("prompt", nargs="+", help="question, instruction, or decomp task to classify")
    rt.add_argument("--target", default="", choices=["", "ps3", "x360", "ps4", "pc"])
    rt.add_argument("--x360-ready", action="store_true", help="mark Xbox 360 oracle online instead of holding x360 ops")
    rt.add_argument("--allow-cloud", action="store_true", help="allow tier3_cloud_escalate when prompt is complex")
    rt.add_argument("--handover", action="store_true", help="print compact Handover Card summary")
    rt.add_argument("--json", action="store_true", help="print routing decision as JSON")
    rt.set_defaults(func=cmd_route)
    return p


def main(argv=None):
    # Windows consoles may not handle every character a model writes; never crash on printing an answer.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    args = build_parser().parse_args(argv)
    args.config_problem = None
    try:
        s = config.load(args.config)
    except (OSError, ValueError, RuntimeError) as e:
        if args.command not in ("doctor", "init", "setup", "window", "key", "shortcut", "connect",
                                "killswitch", "fleet", "dashboard", "health", "route"):
            print(f"settings problem: {e}\n(garlic-queue setup opens a window that fixes it, garlic-queue doctor "
                  "shows it too, and garlic-queue init --force writes a fresh settings file)", file=sys.stderr)
            return 2
        args.config_problem = str(e)   # these commands are how you repair settings, so they still run
        s = config.Settings()
    logs.setup(s, debug=args.debug)
    log = logs.get("cli")
    log.info(f"{logs.about()}; command: {args.command}; settings: {s.source}")
    from . import server_activity                  # who's asking, on the window's Models tab
    server_activity.PROGRAM = server_activity.PROGRAM or {"window": "garlic-queue window", "setup": "garlic-queue window",
                                                          "run": "garlic-queue queue"}.get(args.command,
                                                                                         f"garlic-queue {args.command}")
    for warning in s.warnings:
        log.warning(warning)
        print(f"note: {warning}", file=sys.stderr)
    if (s.source == "defaults" and args.command in ("ask", "add", "run", "mcp")
            and not os.environ.get("GARLIC_QUEUE_BASE_URL")):
        # The most common first-day problem: no settings yet, so the default address is tried and nothing answers.
        print(f"note: no settings file yet, so garlic-queue is trying {s.base_url}. To choose your server, run "
              "garlic-queue setup (or double-click garlic.bat on Windows, ./garlic.sh on Linux)", file=sys.stderr)
    started = time.monotonic()
    from . import killswitch
    try:
        code = args.func(args, s)
        log.info(f"{args.command} finished: exit code {code}, {time.monotonic() - started:.1f} s")
        return code
    except InputProblem as e:
        log.warning(f"{args.command}: {e}")
        print(f"problem: {e}", file=sys.stderr)
        return 2
    except killswitch.KillswitchEngaged as e:
        log.warning(f"{args.command}: {e}")
        print(f"■ [KILL] {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        log.warning(f"{args.command}: {e}", exc_info=logs.debug_on(s) or args.debug)
        print(f"problem: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        log.warning(f"{args.command}: file not found: {getattr(e, 'filename', None)}")
        print(f"problem: no file named {getattr(e, 'filename', None) or 'that'} (check the name and the folder "
              "you're in)", file=sys.stderr)
        return 2
    except KeyError as e:
        log.warning(f"{args.command}: not found: {e}")
        print(f"not found: {e.args[0] if e.args else e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        log.info(f"{args.command} stopped with Ctrl+C")
        return 130
    except Exception as e:  # noqa: BLE001 - never a bare traceback for the user; the log keeps the whole story
        log.critical(f"{args.command}: unexpected error", exc_info=True)
        where = logs.folder() / logs.MAIN_LOG if logs.folder() else "the log (its folder can't be written)"
        print(f"unexpected problem: {type(e).__name__}: {logs.mask(e)}\nThe details (with the traceback) are in "
              f"{where}.\ngarlic-queue logs --report makes a report to attach when asking for help.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())


# --- garlic-queue read-only next-step helper ---
def print_next_step_hint(app_dir=".", console_states=None):
    """Print the single highest-priority next action without modifying any files."""
    from . import next_step
    step = next_step.recommend_next_step(app_dir, console_states=console_states)
    print(next_step.format_next_step(step))
    return step
