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
from pathlib import Path

from . import __version__, config, logs, tasks
from .client import NETWORK_ERRORS, Client, LLMError, PromptTooLarge, ReplyCutOff
from .queue import FINISHED, JobStore, Runner, lock_age, stale_after
from .tally import Tally
from .textio import InputProblem, decode_text, read_text_file
from .wiki import ZimWiki, ask_with_wiki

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

    line(OK if s.base_url else BAD, f"server address: {s.base_url or '(not set)'}")
    if s.api_key:
        line(OK, f"API key found in ${s.api_key_env} (its value is never shown)")
    else:
        line(NOTE, f"no API key in ${s.api_key_env} (fine if your server doesn't use one)")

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
    try:
        client._get_json(s.models_url, timeout=10)
        reachable = True
        line(OK, f"server answers at {s.server_root}")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            problems += 1
            line(BAD, f"server refused the key (HTTP {e.code}): check ${s.api_key_env}")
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

    if s.wiki_zim:
        try:
            import libzim  # noqa: F401
            line(OK, "libzim is installed")
        except ImportError:
            problems += 1
            line(BAD, "wiki_zim is set but libzim is missing: pip install libzim")
        if Path(s.wiki_path).is_file():
            line(OK, "wiki .zim file found")
        else:
            problems += 1
            line(BAD, f"wiki .zim file not found: {s.wiki_path}")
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
    question = read_text_arg(args.question)
    if not question or not question.strip():
        print("nothing to ask", file=sys.stderr)
        return 2
    client, tally = Client(s), Tally(s.data_path)
    topic = args.topic or question.strip().splitlines()[0][:60]
    if args.wiki and not s.wiki_zim:
        print("--wiki needs an encyclopedia file first. Run:  garlic-queue wiki use <path to your .zim file>",
              file=sys.stderr)
        return 2
    try:
        if args.wiki:
            wiki = ZimWiki(s.wiki_path, s.wiki_max_chars)
            budget_chars = int(client.prompt_budget(args.max_tokens) * s.chars_per_token)
            answer, seconds, lookups = ask_with_wiki(lambda m, t: client.chat(m, max_tokens=t,
                                                                              reasoning_effort=args.think),
                                                     question, wiki,
                                                     rounds=s.wiki_rounds, max_tokens=args.max_tokens,
                                                     budget_chars=budget_chars, system=args.system or "",
                                                     on_lookup=lambda t: print(f"(looking up: {t})",
                                                                               file=sys.stderr, flush=True))
            if lookups:
                topic += f" [wiki x{lookups}]"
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


def cmd_mcp(args, s):
    from . import mcp_server     # only loaded when used
    return mcp_server.run(s, run_queue=not args.no_runner)


def cmd_run(args, s):
    runner = Runner(s, Client(s), log=lambda m: print(m, flush=True))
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


def cmd_tally(args, s):
    print(Tally(s.data_path).markdown(), end="")
    return 0


def cmd_verdict(args, s):
    Tally(s.data_path).set_verdict(args.call, args.result)
    print(f"call {args.call}: {args.result}")
    return 0


def cmd_oracle(args, s):
    """The PS3 / Xbox 360 instruction oracle (README section 9b): status, or any of its client's commands."""
    from . import consoles
    if args.oracle_command == "status":
        for text in consoles.status_lines(s):
            print(text)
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
        code, output = consoles.run_client(s, args.oracle_command, rest, on=on)
    except ValueError as e:
        print(f"oracle: {e}", file=sys.stderr)
        return 2
    print(output)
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
def _libzim_ready():
    try:
        import libzim  # noqa: F401
        return True
    except ImportError:
        print(f"{BAD} the libzim package isn't installed. Install it with:\n\n    python -m pip install libzim\n\n"
              "(Run that in the same terminal where garlic-queue works, after activating its environment.)")
        return False


def cmd_wiki_use(args, s):
    path = Path(args.path.strip().strip('"').strip("'")).expanduser()
    if not path.is_file():
        print(f"{BAD} no file at {path}\nTip: drag the .zim file onto this window to paste its exact location, "
              "and put quotes around it if it has spaces.")
        return 1
    if path.suffix.lower() != ".zim":
        print(f"{BAD} {path.name} isn't a .zim file (an unfinished download ends in .part or .crdownload; let it finish)")
        return 1
    path = path.resolve()
    if _libzim_ready():
        try:
            facts = ZimWiki(str(path)).info()
            print(f"{OK} opened it: {facts.get('title', path.name)}, {facts['article_count']} articles")
        except LookupError as e:
            print(f"{BAD} {e}: the file may be damaged or still downloading")
            return 1
    target = Path(s.source) if s.source != "defaults" else config.user_config_path()
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    stored = path
    try:                            # inside the settings file's folder: store it relative, so the folder can move
        stored = path.relative_to(target.resolve().parent)
    except ValueError:
        pass
    config.set_value_in_file(target, "wiki_zim", str(stored))
    print(f"{OK} saved in your settings ({target})\n\nTry it:  garlic-queue wiki get \"Moon\"")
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
    if not s.wiki_zim:
        print(f"{BAD} no encyclopedia file set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    if not _libzim_ready():
        return 1
    try:
        facts = ZimWiki(s.wiki_path).info()
    except LookupError as e:
        print(f"{BAD} {e} ({s.wiki_path})")
        return 1
    print(f"{OK} {facts.get('title', 'encyclopedia')}: {facts['article_count']} articles, {facts['size_mb']} MB")
    print(f"{OK if facts.get('has_title_index') is True else NOTE} title suggestions "
          f"{'available' if facts.get('has_title_index') is True else 'not available (exact titles only)'}")
    print("\nReady. Ask with:  garlic-queue ask --wiki \"your question\"")
    return 0


def cmd_wiki_get(args, s):
    if not s.wiki_zim:
        print(f"{BAD} no encyclopedia file set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    if not _libzim_ready():
        return 1
    wiki = ZimWiki(s.wiki_path, args.chars)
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
    if not s.wiki_zim:
        print(f"{BAD} no encyclopedia file set yet. Run:  garlic-queue wiki use <path to your .zim file>")
        return 1
    if not _libzim_ready():
        return 1
    found = ZimWiki(s.wiki_path).suggest(args.words, args.limit)
    for _, title in found:
        print(title)
    if not found:
        print("no matching titles (this file may have no title index; try an exact title with: wiki get)")
    return 0 if found else 1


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
    i.add_argument("path", nargs="?", help="where to write it (default: your user config folder)")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    su = sub.add_parser("setup", aliases=["window"],
                        help="open the window: connect to your model, ask questions, run the queue, set up the consoles")
    su.add_argument("--light", action="store_true", help="light colors instead of the dark theme")
    su.add_argument("--tab", help="the tab to show first, by its title: Connect, Ask, Jobs or Consoles")
    su.set_defaults(func=cmd_setup)

    a = sub.add_parser("ask", help="ask one question and print the answer")
    a.add_argument("question", help="the question; '-' reads stdin, '@file.txt' reads a file (keep the single quotes in PowerShell)")
    a.add_argument("--system", help="a system prompt")
    a.add_argument("--topic", help="short label for the tally (default: start of the question)")
    a.add_argument("--max-tokens", type=bounded(16, 32768), help="longest answer, 16..32768 tokens")
    a.add_argument("--wiki", action="store_true", help="let the model look things up in the offline wiki")
    a.add_argument("--think", choices=THINK_CHOICES, help=THINK_HELP)
    a.set_defaults(func=cmd_ask)

    q = sub.add_parser("add", help="add a job to the queue")
    q.add_argument("kind", nargs="?", choices=sorted(tasks.TASK_TYPES), help="task type")
    q.add_argument("--spec", help="a JSON file with the job's settings (see examples/)")
    q.add_argument("--track", help="track name; the runner takes turns between tracks")
    q.add_argument("--name", help="a label shown in list and in the report (default: the file or log name)")
    q.add_argument("--priority", type=bounded(-1000, 1000), default=0, help="-1000..1000, higher runs first")
    q.add_argument("--think", choices=THINK_CHOICES, help=THINK_HELP)
    q.add_argument("--prompt", help="qa: the question ('-' stdin, '@file.txt' a file)")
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
    for name, func in (("cancel", cmd_cancel), ("retry", cmd_retry)):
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
    m.set_defaults(func=cmd_mcp)

    o = sub.add_parser("oracle", help="check instructions on a real PS3 / Xbox 360 (the instruction oracle)",
                       description="Runs the oracle's own client with your console addresses and keys filled in. "
                                   "Anything after the command goes to it, e.g.: garlic-queue oracle exec --op fres "
                                   "--operands '{\"fb\":\"0x3ff8000000000000\"}'. Keys are never shown.")
    o.add_argument("oracle_command", choices=["status", "selftest", "exec", "record", "compare", "compare-all",
                                              "sweep", "rust", "c", "verify"])
    o.add_argument("--on", choices=["ps3", "x360", "both"], help="which console (default: what the command needs)")
    o.add_argument("rest", nargs=argparse.REMAINDER, help="options for the oracle's client (see its --help)")
    o.set_defaults(func=cmd_oracle)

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
        if args.command not in ("doctor", "init", "setup", "window"):
            print(f"settings problem: {e}\n(garlic-queue setup opens a window that fixes it, garlic-queue doctor "
                  "shows it too, and garlic-queue init --force writes a fresh settings file)", file=sys.stderr)
            return 2
        args.config_problem = str(e)   # these commands are how you repair settings, so they still run
        s = config.Settings()
    logs.setup(s, debug=args.debug)
    log = logs.get("cli")
    log.info(f"{logs.about()}; command: {args.command}; settings: {s.source}")
    for warning in s.warnings:
        log.warning(warning)
        print(f"note: {warning}", file=sys.stderr)
    if (s.source == "defaults" and args.command in ("ask", "add", "run", "mcp")
            and not os.environ.get("GARLIC_QUEUE_BASE_URL")):
        # The most common first-day problem: no settings yet, so the default address is tried and nothing answers.
        print(f"note: no settings file yet, so garlic-queue is trying {s.base_url}. To choose your server, run "
              "garlic-queue setup (or double-click garlic.bat on Windows, ./garlic.sh on Linux)", file=sys.stderr)
    started = time.monotonic()
    try:
        code = args.func(args, s)
        log.info(f"{args.command} finished: exit code {code}, {time.monotonic() - started:.1f} s")
        return code
    except InputProblem as e:
        log.warning(f"{args.command}: {e}")
        print(f"problem: {e}", file=sys.stderr)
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
