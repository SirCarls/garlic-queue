"""Modules: your own helpers and agent tools, one Python file each, added without changing garlic-queue itself.

A module is a .py file in a modules folder. It can give the model a helper to use while it answers (the model writes
one line such as `CALC: 2**32 - 1` and gets the result back; see askloop.py), MCP tools for AI agents, or both.
docs/ADDING-MODULES.md is the guide; builtin_modules/calculator.py and builtin_modules/logic.py are worked examples.

Where modules come from, in this order:
  1. BUILTIN: the builtin_modules folder inside the garlic_queue package,
  2. EXTENDED: shipped extended modules in extended_modules/ (unless disabled in settings), then
  3. modules_path(): your own modules folder. A file there with the same name as a built-in one replaces it.
Files whose names start with "_" are skipped. A module that fails to load, has the wrong shape or clashes with
another gets a `problem` in plain words and is left out (`garlic-queue modules` lists them): it never stops the app.

What a module file may define (each is optional, but it must add a helper or a tool):
  NAME                     a short name (default: the file name)
  ABOUT                    one line on what it does
  helper(settings)         a helper for the ask loop (the Helper class below makes one), or None when it can't work
                           now. Called once per question, so a helper may remember things within one question.
  TOOLS, call(name, args)  MCP tool descriptions, and the function that runs them: it returns a dict (the agent gets
                           it as JSON) and raises ValueError, in plain words, for a request it can't do
  check(settings)          None when the module is ready, else a short text saying what is missing
"""
import copy
import importlib.util
import json
import re
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from . import config, logs
from .askloop import CUT_NOTE

# The modules that come with garlic-queue live inside the package, so a pip-installed copy has them too, and your own
# modules folder (modules_path) holds only yours: it is private, like your settings, and never published.
BUILTIN = Path(__file__).resolve().parent / "builtin_modules"
EXTENDED = Path(__file__).resolve().parent / "extended_modules"

WORD = re.compile(r"[A-Z][A-Z0-9_]{1,15}")        # a helper's request word, such as CALC
TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{1,47}")   # an MCP tool name, such as calc (snake_case, like the built-in ones)
NAME_MAX = 40
ABOUT_MAX = 200
ROUNDS_MAX = 20
# Small local models have little room: a helper's line in the system prompt and an agent tool's description are
# sent with every question, so they are kept short.
DESCRIBE_MAX = 400       # a helper's describe(): its line in the system prompt when there are several helpers
PROMPT_MAX = 800         # a helper's prompt(): the whole system prompt when it is the only helper
TOOL_MAX = 1500          # one MCP tool description, as JSON
REQUEST_MAX = 400        # one request the model writes (askloop keeps request lines up to 420 characters)
RESULT_MAX = 6000        # one helper result when no context budget applies (askloop cuts to the room when one does)
TOOL_RESULT_MAX = 20_000  # one MCP tool result


def modules_path():
    """Your own modules: <portable folder>/modules, else a modules folder next to the settings file (the same rule
    as the window's panels folder)."""
    home = config.app_home()
    return home / "modules" if home else config.user_config_path().parent / "modules"


def _same(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def default_folders(include_extended=True):
    """The folders modules are read from, in order: built-in, optional extended, then yours (each read once)."""
    out = []
    cands = (BUILTIN, EXTENDED, modules_path()) if include_extended else (BUILTIN, modules_path())
    for folder in cands:
        if folder is not None and not any(_same(folder, f) for f in out):
            out.append(folder)
    return out


@dataclass(frozen=True)
class Module:
    """One module file as it loaded. problem is None when it can be used; otherwise it says why it is left out."""
    file: str                    # its file name, such as calculator.py
    path: Path
    builtin: bool                # it is in the modules folder that comes with garlic-queue
    name: str                    # NAME, or the file name without .py
    about: str = ""
    tools: tuple = ()            # its MCP tool descriptions
    code: object = None          # the loaded Python module; None when it didn't load
    problem: str | None = None


def _error(e):
    """An exception in a few plain words, for a problem line."""
    if isinstance(e, SyntaxError):
        return f"SyntaxError on line {e.lineno}: {e.msg}"
    return f"{type(e).__name__}: {' '.join(str(e).split())[:200]}".rstrip(": ")


# --------------------------------------------------------------------------- loading
_cache = {}                       # resolved path -> ((mtime_ns, size), Module): a file is read again only once changed
_cache_lock = threading.Lock()    # the MCP server answers tool calls on several threads


def load(folders=None, reserved_tool_names=None):
    """Every module, in file-name order: [Module]. Never raises: a module that can't be used has .problem set.

    folders: where to look, in order (default: default_folders()); a file in a later folder replaces one with the
    same name in an earlier folder. reserved_tool_names: MCP tool names modules may not use (default: the names of
    garlic-queue's own tools)."""
    chosen = {}
    for folder in default_folders() if folders is None else [Path(f) for f in folders]:
        try:
            files = [p for p in folder.glob("*.py") if p.is_file() and not p.name.startswith("_")]
        except OSError:
            continue                  # a folder that can't be read has no modules
        builtin = (BUILTIN is not None and _same(folder, BUILTIN)) or (EXTENDED is not None and _same(folder, EXTENDED))
        for path in files:
            chosen[path.name] = (path, builtin)
    found = [_load_file(path, builtin) for _, (path, builtin) in sorted(chosen.items())]
    reserved = builtin_tool_names() if reserved_tool_names is None else reserved_tool_names
    return _mark_tool_clashes(found, set(reserved))


def _load_file(path, builtin):
    try:
        stat = path.stat()
        key = str(path.resolve())
    except OSError as e:
        return Module(path.name, path, builtin, path.stem, problem=f"can't be read: {e.strerror or e}")
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        cached = _cache.get(key)
        if cached and cached[0] == stamp and cached[1].builtin == builtin:
            return cached[1]
        module = _import(path, builtin)
        _cache[key] = (stamp, module)
        return module


def _import(path, builtin):
    """Runs the file in its own module namespace. No folder is added to sys.path."""
    base = Module(path.name, path, builtin, path.stem)
    unique = "garlic_queue_module_" + re.sub(r"\W", "_", path.stem)
    try:
        spec = importlib.util.spec_from_file_location(unique, path)
        code = importlib.util.module_from_spec(spec)
        sys.modules[unique] = code      # some library code (dataclasses, for one) looks the module up while it loads
        spec.loader.exec_module(code)
    except (Exception, SystemExit) as e:  # SystemExit too: a module calling exit() must not close the app
        sys.modules.pop(unique, None)
        logs.get("modules").warning(f"module {path.name} didn't load", exc_info=True)
        return replace(base, problem=f"didn't load: {_error(e)}")
    return _check_shape(base, code)


def _check_shape(base, code):
    """The Module for a file that loaded, with a problem if what it defines has the wrong shape."""
    name, about = getattr(code, "NAME", base.name), getattr(code, "ABOUT", "")
    tools = getattr(code, "TOOLS", None) or []
    if not isinstance(name, str) or not 0 < len(name.strip()) <= NAME_MAX:
        problem = f"NAME must be short text (1 to {NAME_MAX} characters)"
    elif not isinstance(about, str) or len(about) > ABOUT_MAX:
        problem = f"ABOUT must be one line of text, at most {ABOUT_MAX} characters"
    else:
        problem = _functions_problem(code, tools) or _tools_problem(tools)
    if problem is None and getattr(code, "helper", None) is None and not tools:
        problem = "it adds nothing: define helper(settings), TOOLS, or both"
    return replace(base, code=code, problem=problem,
                   name=name.strip() if isinstance(name, str) and name.strip() else base.name,
                   about=" ".join(about.split()) if isinstance(about, str) else "",
                   tools=tuple(tools) if problem is None else ())


def _functions_problem(code, tools):
    for attr, form in (("helper", "def helper(settings):"), ("check", "def check(settings):")):
        if getattr(code, attr, None) is not None and not callable(getattr(code, attr)):
            return f"{attr} must be a function: {form}"
    if tools and not callable(getattr(code, "call", None)):
        return "it has TOOLS but no function to run them: def call(name, args):"
    return None


def _tools_problem(tools):
    if not isinstance(tools, (list, tuple)):
        return "TOOLS must be a list of tool descriptions"
    names = set()
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            return "each tool in TOOLS must be a dict with a \"name\""
        name = tool["name"]
        if not TOOL_NAME.fullmatch(name):
            return f"tool name {name!r} must be 2 to 48 lower-case letters, digits or _, starting with a letter"
        if name in names:
            return f"TOOLS has {name!r} twice"
        names.add(name)
        if not isinstance(tool.get("description"), str) or not tool["description"].strip():
            return f"tool {name} needs a \"description\""
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            return f"tool {name} needs an \"inputSchema\" dict with \"type\": \"object\""
        try:
            size = len(json.dumps(tool))
        except (TypeError, ValueError):
            return f"tool {name}: its description must be plain JSON (text, numbers, lists and dicts)"
        if size > TOOL_MAX:
            return (f"tool {name}: its description is {size} characters as JSON; keep it under {TOOL_MAX}, because "
                    "agents send every tool's description to their model with each request")
    return None


def _mark_tool_clashes(found, reserved):
    """Modules whose MCP tool names are taken (by garlic-queue or an earlier module) get a problem instead."""
    owner, out = {}, []
    for m in found:
        if m.problem is None:
            clash = next((t["name"] for t in m.tools if t["name"] in reserved or t["name"] in owner), None)
            if clash:
                who = "one of garlic-queue's own tools" if clash in reserved else f"a tool in {owner[clash]}"
                m = replace(m, problem=f"its MCP tool {clash!r} has the same name as {who}; rename it")
            else:
                owner.update((t["name"], m.file) for t in m.tools)
        out.append(m)
    return out


def builtin_tool_names():
    """The names of garlic-queue's own MCP tools, which a module's tools may not take."""
    try:
        from . import mcp_server
    except Exception:  # noqa: BLE001 - without the server there is nothing to clash with
        return set()
    names = set()
    for group in ("TOOLS", "LOCAL_TOOLS", "CONSOLE_TOOLS"):
        names.update(t["name"] for t in getattr(mcp_server, group, []))
    if getattr(mcp_server, "X87_TOOL", None):
        names.add(mcp_server.X87_TOOL["name"])
    if callable(getattr(mcp_server, "decomp_tools", None)):
        try:
            names.update(t["name"] for t in mcp_server.decomp_tools())
        except Exception:  # noqa: BLE001 - its own loader logs what went wrong
            pass
    return names


def builtin_words():
    """{request word: who uses it} for garlic-queue's own helpers, which a module's helper may not take."""
    from .console_ask import WORD as CONSOLE_WORD
    from .wiki import WikiHelper
    return {WikiHelper.word: "garlic-queue's offline wiki", CONSOLE_WORD: "garlic-queue's console helper"}


# --------------------------------------------------------------------------- helpers for the model
class Helper:
    """The easy way to give the model a helper: it makes everything askloop needs. For example:

        def helper(settings):
            return Helper("CALC", answer, "`CALC: <expression>` gives the exact value of a math expression.")

    word        the request word: 2 to 16 capital letters, digits or _, starting with a letter
    solve       solve(request) -> the result text. For a request it can't do, raise ValueError("plain words"):
                the model gets those words back and can fix its request
    how         one or two short lines for the model: the request's form and what comes back
    rounds      how many times the model may use it in one question
    takes_room  True: solve(request, room) also gets how many characters its result may use (None: no limit)
    """

    def __init__(self, word, solve, how, rounds=3, takes_room=False):
        self.word, self.solve, self.how, self.rounds, self.takes_room = word, solve, how, rounds, takes_room
        self.none_left = f"No {word} uses are left. Answer the question now."
        # A request on a line of its own, also as models write it: in backticks or bold, after a sentence. The word
        # must be in capitals, so an answer line such as "Logic: ..." isn't taken for a request.
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

    def describe(self):
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self):
        return ("You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
                "you get the result back and can then answer or use it again. If you don't need it, just answer."
                "\n\n" + self.describe())

    def find(self, answer):
        match = self._request.search(answer or "")
        request = match.group(1).strip().strip("`*\"").strip() if match else ""
        return request[:REQUEST_MAX] or None

    def line(self, request):
        return f"{self.word}: {request}"

    @staticmethod
    def label(request):
        return request[:80]

    def run(self, request, room=None):
        prefix = f"{self.word}_RESULT: "
        try:
            if self.takes_room:
                result = self.solve(request, None if room is None else max(0, room - len(prefix)))
            else:
                result = self.solve(request)
        except ValueError as e:
            result = f"not done: {str(e) or 'that request cannot be done'}. Fix the request, or answer without it."
        return prefix + str(result)


class _Guarded:
    """A module's helper with every call made safe: a bug in a module becomes a note for the model instead of a
    crash, and no result is longer than the room it was given."""

    def __init__(self, inner, module_name, prompt, describe):
        self._inner, self._module = inner, module_name
        self._prompt, self._describe = prompt, describe
        self.word, self.rounds = inner.word, inner.rounds
        self.none_left = getattr(inner, "none_left", None) or f"No {self.word} uses are left. Answer the question now."
        self.takes_room = bool(getattr(inner, "takes_room", False))

    @property
    def question(self):
        return getattr(self._inner, "question", "")

    @question.setter
    def question(self, text):          # askloop sets it; passed on to a helper that wants the question itself
        if hasattr(self._inner, "question"):
            try:
                self._inner.question = text
            except Exception:  # noqa: BLE001
                pass

    def prompt(self):
        return self._prompt

    def describe(self):
        return self._describe

    def find(self, answer):
        try:
            found = self._inner.find(answer)
        except Exception:  # noqa: BLE001 - a broken finder means no request, not a crash
            logs.get("modules").warning(f"module {self._module}: find() failed", exc_info=True)
            return None
        return str(found)[:REQUEST_MAX] if found else None

    def line(self, request):
        try:
            return str(self._inner.line(request))
        except Exception:  # noqa: BLE001
            return f"{self.word}: {request}"

    def label(self, request):
        try:
            return str(self._inner.label(request))[:80]
        except Exception:  # noqa: BLE001
            return str(request)[:80]

    def run(self, request, room=None):
        try:
            result = self._inner.run(request, room) if self.takes_room else self._inner.run(request)
            result = "" if result is None else str(result)
        except Exception as e:  # noqa: BLE001 - the question goes on without this helper's result
            logs.get("modules").warning(f"module {self._module}: run() failed", exc_info=True)
            result = f"{self.word}_RESULT: the {self._module} module failed ({_error(e)}). Answer without it."
        limit = min(RESULT_MAX, room) if room else RESULT_MAX
        if len(result) > limit:
            result = result[:max(0, limit - len(CUT_NOTE))] + CUT_NOTE
        return result


@dataclass
class Offer:
    """What one module's helper() gave for a question."""
    module: Module
    helper: object = None             # the guarded helper, or None
    problem: str | None = None        # something to fix in the module
    note: str | None = None           # nothing is wrong, but it isn't offered now (not set up)


def _run_check(module, settings):
    """None when the module is ready, else what its check() says is missing."""
    check = getattr(module.code, "check", None)
    if check is None:
        return None
    try:
        text = check(settings)
    except Exception as e:  # noqa: BLE001
        return f"its check() failed: {_error(e)}"
    return None if text is None else " ".join(str(text).split())[:300] or None


def _guard(inner, module):
    """(guarded helper, None), or (None, what is wrong with it)."""
    word, rounds = getattr(inner, "word", None), getattr(inner, "rounds", None)
    if not isinstance(word, str) or not WORD.fullmatch(word):
        return None, "its helper's word must be 2 to 16 capital letters, digits or _, starting with a letter (like CALC)"
    if isinstance(rounds, bool) or not isinstance(rounds, int) or not 0 <= rounds <= ROUNDS_MAX:
        return None, f"its helper's rounds must be a whole number from 0 to {ROUNDS_MAX}"
    missing = [n for n in ("prompt", "describe", "find", "line", "label", "run") if not callable(getattr(inner, n, None))]
    if missing:
        return None, ("its helper has no " + ", ".join(f"{n}()" for n in missing)
                      + " (the Helper class makes all of them for you)")
    try:
        prompt, describe = inner.prompt(), inner.describe()
    except Exception as e:  # noqa: BLE001
        return None, f"its helper's prompt() or describe() failed: {_error(e)}"
    for text, most, what in ((describe, DESCRIBE_MAX, "describe()"), (prompt, PROMPT_MAX, "prompt()")):
        if not isinstance(text, str):
            return None, f"its helper's {what} must give text"
        if len(text) > most:
            return None, (f"its helper's {what} is {len(text)} characters; keep it under {most}, so a small model "
                          "keeps room to work")
    return _Guarded(inner, module.name, prompt, describe), None


def folders_for(settings=None, include_extended=None):
    """Return module folders ordered for settings (optionally overriding include_extended)."""
    if include_extended is None:
        include_extended = bool(getattr(settings, "use_extended_modules", True)) if settings is not None else True
    return default_folders(include_extended=include_extended)


def offers(settings=None, modules=None):
    """[Offer] for each usable module that defines helper(), in file-name order. A word another helper already
    uses (garlic-queue's own, or an earlier module's) is a problem for the later module."""
    settings = config.Settings() if settings is None else settings
    taken = builtin_words()
    out = []
    for m in load(folders_for(settings)) if modules is None else modules:
        make = getattr(m.code, "helper", None)
        if m.problem or make is None:
            continue
        missing = _run_check(m, settings)
        if missing:
            out.append(Offer(m, note=f"not ready: {missing}"))
            continue
        try:
            inner = make(settings)
        except Exception as e:  # noqa: BLE001
            out.append(Offer(m, problem=f"helper() failed: {_error(e)}"))
            continue
        if inner is None:
            out.append(Offer(m, note="not available now (its helper() gave None)"))
            continue
        guarded, problem = _guard(inner, m)
        if problem is None and guarded.word in taken:
            problem = f"its request word {guarded.word} is already used by {taken[guarded.word]}; pick another"
        if problem:
            out.append(Offer(m, problem=problem))
            continue
        taken[guarded.word] = m.file
        out.append(Offer(m, helper=guarded))
    return out


def helpers(settings=None, modules=None):
    """Fresh helpers from every usable module, for askloop.ask_with_helpers. Make a new set for each question."""
    return [o.helper for o in offers(settings, modules) if o.helper is not None]


# --------------------------------------------------------------------------- tools for AI agents (MCP)
def mcp_tools(modules=None, settings=None, include_extended=None):
    """The MCP tool descriptions of every usable module (with settings: only the modules that are ready)."""
    out = []
    mods = load(folders_for(settings, include_extended=include_extended)) if modules is None else modules
    for m in mods:
        if m.problem or (settings is not None and _run_check(m, settings)):
            continue
        out.extend(copy.deepcopy(t) for t in m.tools)    # copies: a caller can't change the cached ones
    return out


def call_tool(name, args, modules=None):
    """Runs a module's MCP tool and gives its result as text (JSON). Anything that goes wrong raises ValueError in
    plain words, so the agent gets a message it can act on."""
    for m in load() if modules is None else modules:
        if m.problem or not any(t["name"] == name for t in m.tools):
            continue
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        try:
            result = m.code.call(name, args)
            text = result if isinstance(result, str) else json.dumps(result, separators=(", ", ": "), default=str)
        except ValueError as e:
            raise ValueError(str(e) or "that request can't be done") from None
        except Exception as e:  # noqa: BLE001 - a bug in a module is reported, never a crash
            logs.get("modules").warning(f"module {m.file}: tool {name} failed", exc_info=True)
            raise ValueError(f"the {m.name} module failed ({_error(e)})") from None
        return text if len(text) <= TOOL_RESULT_MAX else text[:TOOL_RESULT_MAX - len(CUT_NOTE)] + CUT_NOTE
    raise ValueError(f"no module has a tool called {name!r}")


# --------------------------------------------------------------------------- listing (garlic-queue modules)
def describe(modules=None, settings=None):
    """One dict per module: name, file, builtin, about, adds (what it gives the model and agents), problem (something
    to fix, or None) and note (it is fine but not offered now, or None)."""
    mods = load(folders_for(settings)) if modules is None else modules
    by_file = {o.module.file: o for o in offers(settings, mods)}
    out = []
    for m in mods:
        offer = by_file.get(m.file)
        adds = []
        if offer and offer.helper:
            adds.append(f"helper {offer.helper.word} (up to {offer.helper.rounds} uses per question)")
        adds += [f"MCP tool {t['name']}" for t in m.tools]
        out.append({"name": m.name, "file": m.file, "builtin": m.builtin, "about": m.about, "adds": adds,
                    "problem": m.problem or (offer.problem if offer else None),
                    "note": offer.note if offer else None})
    return out


def report(settings=None, modules=None):
    """The `garlic-queue modules` listing: (text, True when no module has a problem)."""
    mine = modules_path()
    lines = [f"Your modules folder: {mine}" + ("" if mine.is_dir() else "  (not made yet)")]
    if BUILTIN is not None and not _same(BUILTIN, mine):
        lines.append(f"Modules that come with garlic-queue: {BUILTIN}")
    entries = describe(modules, settings)
    if not entries:
        lines.append("\nNo modules yet. docs/ADDING-MODULES.md shows how to write one.")
    for e in entries:
        tag = "[FAIL]" if e["problem"] else "[note]" if e["note"] else "[ ok ]"
        lines.append(f"\n{tag} {e['name']} ({e['file']}, {'comes with garlic-queue' if e['builtin'] else 'yours'})")
        lines += [f"       {text}" for text in (e["about"], e["adds"] and "adds: " + ", ".join(e["adds"]),
                                                e["problem"] or e["note"]) if text]
    return "\n".join(lines), not any(e["problem"] for e in entries)
