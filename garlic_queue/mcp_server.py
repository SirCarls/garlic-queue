"""garlic-queue as an MCP server, so an AI agent (Cline, LM Studio, Claude Desktop, ...) can use it as a tool.

MCP (Model Context Protocol) lets an agent call tools that other programs provide. Started as `garlic-queue mcp`,
this module talks MCP over stdin/stdout: one JSON-RPC message per line, as the MCP stdio transport specifies
(https://modelcontextprotocol.io/specification/2025-06-18/basic/transports). Nothing but MCP messages goes to stdout;
notes go to stderr, which agents show in their MCP log.

The tools let the agent hand work to your model server (a PS4 running Garlic LLM, LM Studio, ...): one quick
question, or jobs for the queue (a question, a double-checked rewrite, a log summary) whose results it picks up
later. Unless started with --no-runner, the server also works through the queue in the background, so nothing else
has to be running. Standard library only; the key is never shown (answers and errors are masked like everywhere
else).
"""
import json
import sys
import threading
import time
import traceback

from . import __version__, config, logs
from .client import LLMError, PromptTooLarge, ServerUnavailable
from .pool import make_client
from .queue import FINISHED, JobStore, Runner, lock_age, stale_after
from .tally import Tally
from .textio import InputProblem

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# Tool descriptions are kept short: an agent sends every listed tool to its model with each request, and with a
# small local model those definitions would crowd out the work. Options and tools for helpers that aren't set up
# (the offline wiki, the consoles) aren't listed at all.
THINK = {"type": "string", "enum": [e for e in config.REASONING_EFFORTS if e],
         "description": "Thinking models only: none = answer at once; low/medium/high = reason first (slower, "
                        "better for math and code)."}
NAME = {"type": "string", "description": "A short label for the job list."}
WIKI = {"type": "boolean", "description": "Let the model look up articles in the user's offline encyclopedia."}
CONSOLES = {"type": "boolean", "description": "Let the model run single PowerPC instructions on the user's PS3 / "
                                              "Xbox 360 to check exact hardware results."}
MODULES = {"type": "boolean", "description": "Let the model use the user's modules (calculator, logic...)."}
LATER = "Returns a job id; fetch the result with get_result."

TOOLS = [
    {"name": "ask_model",
     "description": "Ask the helper model one short question and wait for the answer (a draft to check). If it "
                    "takes over 50 s, you get a job id for get_result instead. For long work use the add_* tools.",
     "inputSchema": {"type": "object", "properties": {
         "question": {"type": "string", "description": "The full question, with any text it is about."},
         "system": {"type": "string", "description": "Optional instructions for how to answer."},
         "think": THINK},
         "required": ["question"]}},
    {"name": "add_question",
     "description": "Queue one question for the helper model. " + LATER,
     "inputSchema": {"type": "object", "properties": {
         "question": {"type": "string"}, "name": NAME, "think": THINK},
         "required": ["question"]}},
    {"name": "add_review",
     "description": "Queue a double-checked rewrite of one text or function: the model drafts, reviews and "
                    "revises until two checks in a row are clean. Give original (the text) or file (an absolute "
                    "path). " + LATER,
     "inputSchema": {"type": "object", "properties": {
         "goal": {"type": "string", "description": "What the rewrite must achieve, and what must not change."},
         "original": {"type": "string"},
         "file": {"type": "string"},
         "forbid": {"type": "array", "items": {"type": "string"},
                    "description": "Regular expressions the final draft must not match."},
         "max_passes": {"type": "integer", "minimum": 1, "maximum": 50},
         "name": NAME, "think": THINK},
         "required": ["goal"]}},
    {"name": "add_log_triage",
     "description": "Queue a log check: PASS/WARN/FAIL from the exit code and patterns, plus a short model "
                    "summary. Paths, addresses and keys are masked first. " + LATER,
     "inputSchema": {"type": "object", "properties": {
         "log": {"type": "string", "description": "Absolute path of the log file."},
         "exit_code": {"type": "integer"},
         "fail_patterns": {"type": "array", "items": {"type": "string"}},
         "warn_patterns": {"type": "array", "items": {"type": "string"}},
         "name": NAME, "think": THINK},
         "required": ["log"]}},
    {"name": "list_jobs",
     "description": "Queued and recent jobs with their status, and whether the queue is being worked on.",
     "inputSchema": {"type": "object", "properties": {
         "all": {"type": "boolean", "description": "Also list every finished job."}}}},
    {"name": "get_result",
     "description": "A job's result (full_report: the whole report). Says so if it isn't finished.",
     "inputSchema": {"type": "object", "properties": {
         "job_id": {"type": "string"},
         "full_report": {"type": "boolean"}},
         "required": ["job_id"]}},
]
QUESTION_TOOLS = ("ask_model", "add_question")     # the tools that get the wiki and consoles options

CONSOLE = {"type": "string", "enum": ["ps3", "x360", "both"], "description": "Leave out for what the tool needs."}
OP = {"type": "string", "description": "Instruction name or fnmatch pattern, such as fres, 'v*128' or 'f*'."}
# Local helpers for porting 32-bit console code (localtools.py). Short schemas: small local models call these too.
NUMBER = {"type": "string", "description": "decimal, or 0x hex"}
LOCAL_TOOLS = [
    {"name": "mem32_to_64",
     "description": "32-bit console memory help. addr: (guest_addr + offset) wrapped to 32 bits, AND mask "
                    "(0x1FFFFFFF drops Xbox 360 mirror bits), plus host_base. struct: field offsets with 4-byte vs 8-byte "
                    "pointers (MSVC alignment, optional pack), flagging fields that move.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["addr", "struct"]},
         "guest_addr": NUMBER, "offset": NUMBER, "host_base": NUMBER, "mask": NUMBER,
         "fields": {"description": "[[name, type], ...] or \"name:type, ...\"; types i8..u64 f32 f64 ptr, "
                                   "arrays like u8[16]"},
         "pack": {"type": "integer", "description": "#pragma pack: 1 2 4 8 or 16"}},
         "required": ["mode"]}},
    {"name": "vmx128_eval",
     "description": "Software model (not hardware) of Xbox 360 VMX128 ops as Xenia and ReXGlue implement them. "
                    "Lane 0 = x = first word. vmsum3fp, vmsum4fp; vpermwi128 (imm 0-255, x = bits 7-6); "
                    "vrlimi128 (imm [mask, rotate], mask x=8..w=1); vpkd3d_d3dcolor (R,G,B,A as 3.0+n/2^23 -> "
                    "0xAARRGGBB); vupkd3d_d3dcolor (a's w word -> R,G,B,A as 1.0+n/2^23).",
     "inputSchema": {"type": "object", "properties": {
         "op": {"type": "string"},
         "a": {"type": "string", "description": "four numbers or 0x words, comma-separated, or 32 hex digits"},
         "b": {"type": "string"},
         "imm": {"description": "a number, or [mask, rotate] for vrlimi128"}},
         "required": ["op", "a"]}},
]
X87_TOOL = {
    "name": "x87_eval",
    "description": "One x87 instruction on this PC's own FPU (the Original Xbox's x87 unit; sin cos atan2 can "
                   "differ in the last bits) under a control word: 0x027F = Xbox games (53-bit), 0x007F = 24-bit, "
                   "0x037F = 64-bit, 0x0E7F = chop (MSVC (int) casts). Ops: add sub mul div, sqrt sin cos, atan2 "
                   "(a, b), fstps, fistp, fistpll. Inputs: decimal (a double), or 0x + 8 (float), 16 (double) or "
                   "20 (80-bit) hex digits, loaded at that width.",
    "inputSchema": {"type": "object", "properties": {
        "op": {"type": "string"}, "a": NUMBER, "b": NUMBER,
        "cw_hex": {"type": "string", "description": "default 0x027F"}},
        "required": ["op", "a"]}}

# Only listed once a PS3 or Xbox 360 is set up in the instruction oracle (README section 9b).
CONSOLE_TOOLS = [
    {"name": "oracle_status",
     "description": "Whether the PS3 and Xbox 360 instruction oracles are reachable and ready.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "oracle_selftest",
     "description": "Known-answer checks on the real console(s). Run first, before trusting other results.",
     "inputSchema": {"type": "object", "properties": {"console": CONSOLE}}},
    {"name": "oracle_exec",
     "description": "Run ONE PowerPC / FPU / AltiVec / VMX128 instruction on a real PS3 or Xbox 360 and get the "
                    "exact bits of every register it writes. vD=v1 vA=v2 vB=v3 vC=v4, fD=f1 fA=f2 fB=f3 fC=f4, "
                    "rD=r5 rA=r6 rB=r7 rC=r8. Vectors: 32 hex digits; floats: a number or 0x + 8/16 hex digits.",
     "inputSchema": {"type": "object", "properties": {
         "console": {"type": "string", "enum": ["ps3", "x360"], "description": "x360 for names ending in 128."},
         "op": {"type": "string"},
         "imm": {"type": "array", "items": {"type": "integer"}},
         "operands": {"type": "object", "description": "By register name, e.g. {\"fb\": \"0x3ff8000000000000\"}."}},
         "required": ["op"]}},
    {"name": "oracle_compare",
     "description": "Same random and edge-case inputs on the PS3 and the Xbox 360; lists every difference.",
     "inputSchema": {"type": "object", "properties": {
         "op": OP, "cases": {"type": "integer", "minimum": 1, "maximum": 5000, "description": "Default 200."}},
         "required": ["op"]}},
    {"name": "oracle_sweep",
     "description": "Millions of console-generated cases compared by hash (both consoles: narrowed down to the "
                    "exact differing inputs).",
     "inputSchema": {"type": "object", "properties": {
         "op": OP, "console": CONSOLE,
         "count": {"type": "integer", "minimum": 1, "maximum": 1073741824, "description": "Default 1048576."},
         "mode": {"type": "string", "enum": ["random", "counter"]},
         "field": {"type": "string", "description": "counter mode: the operand that counts (vb, fb, ra, ...)."}},
         "required": ["op"]}},
]


# Which consoles each built-in helper tool is for (config.TOOL_TARGETS); the tool_profile setting lists only the
# tools for the consoles it names. The decompilation helper modules carry their own "targets" in each schema.
TARGETS_OF = {"mem32_to_64": config.TOOL_TARGETS, "vmx128_eval": ("x360",), "x87_eval": ("xbox",),
              "match_check": ("x360",),
              **{tool["name"]: ("x360", "ps3") for tool in CONSOLE_TOOLS}}
# The decompilation helper modules: each has TOOLS (schemas with "targets") and call(name, args) -> dict.
DECOMP_MODULE_NAMES = ("decomp_ppc", "decomp_formats")
_decomp_modules = None


def decomp_modules():
    """The helper modules that load. One that fails to import is left out and logged: it never stops the server."""
    global _decomp_modules
    if _decomp_modules is None:
        import importlib
        found = []
        for name in DECOMP_MODULE_NAMES:
            try:
                found.append(importlib.import_module(f"{__package__}.{name}"))
            except Exception:  # noqa: BLE001 - a broken helper module is reported, not fatal
                logs.get("mcp").warning(f"helper module {name} could not be loaded", exc_info=True)
        _decomp_modules = found
    return _decomp_modules


def decomp_tools():
    return [tool for module in decomp_modules() for tool in module.TOOLS]


def for_targets(tools, targets):
    """The tools meant for any console in targets, without our own "targets" key (it isn't part of MCP's tool
    description). A tool with no targets at all, such as ask_model, is for everyone and always listed."""
    out = []
    for tool in tools:
        wanted = tool.get("targets") or TARGETS_OF.get(tool["name"])
        if wanted is None or targets & set(wanted):
            out.append({k: v for k, v in tool.items() if k != "targets"})
    return out


def with_helper_options(tools, wiki, consoles, modules=False):
    """The question tools with the wiki, consoles and modules options added, each only when it is set up."""
    extra = {**({"wiki": WIKI} if wiki else {}), **({"consoles": CONSOLES} if consoles else {}),
             **({"modules": MODULES} if modules else {})}
    if not extra:
        return tools
    out = []
    for tool in tools:
        if tool["name"] in QUESTION_TOOLS:
            schema = dict(tool["inputSchema"], properties={**tool["inputSchema"]["properties"], **extra})
            tool = dict(tool, inputSchema=schema)
        out.append(tool)
    return out


class McpServer:
    # How long ask_model waits before handing back a job id instead (most agents give a tool call about 60 s).
    ask_wait_seconds = 50

    def __init__(self, settings, run_queue=True, stdin=None, stdout=None, log=None):
        self.s = settings
        self.stdin = stdin or sys.stdin.buffer
        self.stdout = stdout or sys.stdout.buffer
        say = log or (lambda m: print(m, file=sys.stderr, flush=True))
        mcp_log = logs.get("mcp")

        def log_both(message):
            mcp_log.info(message)
            say(message)
        self.log = log_both
        self.store = JobStore(settings.data_path)
        self.client = make_client(settings)
        self.out_lock = threading.Lock()
        self.workers = []              # tool calls in progress, each on its own thread
        self.runner = None
        if run_queue:
            self._start_runner()

    # ----------------------------------------------------------- the queue
    def _start_runner(self):
        age = lock_age(self.store)
        if age is not None and age < stale_after(self.s):
            self.log("garlic-queue: another runner is already working on the queue; this server only adds jobs")
            return
        # The runner logs to stderr: stdout carries MCP messages only.
        self.runner = Runner(self.s, make_client(self.s), store=self.store, log=self.log)

        def work():
            try:
                self.runner.run(once=False, idle_seconds=5)
            except RuntimeError as e:          # someone else took the lock first
                self.log(f"garlic-queue: queue not started here: {e}")
                self.runner = None
            except Exception:  # noqa: BLE001 - never take the MCP server down with it
                self.log("garlic-queue: the background queue stopped:\n" + traceback.format_exc())
                self.runner = None
        threading.Thread(target=work, daemon=True, name="garlic-queue-runner").start()

    def close(self):
        if self.runner and self.runner.lock:
            self.runner.lock.release()

    # ------------------------------------------------------------- protocol
    def serve(self):
        """Reads requests until stdin closes (the agent stopped the server)."""
        try:
            for raw in self.stdin:
                if raw.strip():
                    self.handle_line(raw)
            # Calls still running get a little time to send their replies (ask_model hands back a job id within
            # ask_wait_seconds anyway); the agent closed stdin, so nobody waits longer than that.
            deadline = time.monotonic() + self.ask_wait_seconds + 10
            for worker in list(self.workers):
                worker.join(max(0.0, deadline - time.monotonic()))
        finally:
            self.close()

    def send(self, message):
        data = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
        with self.out_lock:
            self.stdout.write(data)
            self.stdout.flush()

    def handle_line(self, raw):
        """Every request gets exactly one reply with its own id, whatever happens. Tool calls run on their own
        threads, so a slow model answer never holds up a ping, a list or another call (agents give up on a server
        that stops answering pings)."""
        try:
            message = json.loads(raw)
        except ValueError:
            self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            return
        if isinstance(message, list):              # a batch (older protocol versions): one array of replies
            if not message:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "empty batch"}})
                return
            replies = [r for r in (self.handle_safely(one) for one in message) if r is not None]
            if replies:
                self.send(replies)
            return
        if isinstance(message, dict) and message.get("method") == "tools/call" and message.get("id") is not None:
            def work():
                reply = self.handle_safely(message)
                if reply is not None:
                    self.send(reply)
            worker = threading.Thread(target=work, daemon=True, name="garlic-queue-tool")
            self.workers = [w for w in self.workers if w.is_alive()] + [worker]
            worker.start()
            return
        reply = self.handle_safely(message)
        if reply is not None:
            self.send(reply)

    def handle_safely(self, message):
        """handle(), but a bug or a strange request still sends an error back instead of no reply at all."""
        try:
            return self.handle(message)
        except Exception:  # noqa: BLE001 - the agent must always hear back
            logs.get("mcp").error("request failed", exc_info=True)
            ident = message.get("id") if isinstance(message, dict) else None
            if ident is None:
                return None
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": "internal error; see the log"}}

    def handle(self, message):
        if not isinstance(message, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        method, ident, params = message.get("method"), message.get("id"), message.get("params") or {}
        if method is None or ident is None:       # a notification (initialized, cancelled) or a reply: no answer
            return None
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "params must be an object"}}
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "garlic-queue", "version": __version__},
                      "instructions": "Hand questions and long, repetitive work to a separate helper model: "
                                      "ask_model for quick questions, add_* to queue jobs, list_jobs and get_result "
                                      "to collect results. The helper's answers are drafts: check them."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": self.tools()}
        elif method == "tools/call":
            result = self.call_tool(params.get("name"), params.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    # ---------------------------------------------------------------- tools
    def call_tool(self, name, args):
        """call_tool_once, logged: which tool, how long, and whether it failed (its inputs only with debug on)."""
        log = logs.get("mcp")
        started = time.monotonic()
        log.debug(f"tool {name} called with {str(args)[:2000]}")
        result = self.call_tool_once(name, args)
        text = result["content"][0]["text"] if result.get("content") else ""
        if result.get("isError"):
            log.warning(f"tool {name} failed after {time.monotonic() - started:.1f} s: {text[:500]}")
        else:
            log.info(f"tool {name} done in {time.monotonic() - started:.1f} s ({len(text)} characters back)")
        return result

    def call_tool_once(self, name, args):
        handler = (getattr(self, "tool_" + str(name), None) or self._decomp_handler(name)
                   or self._module_handler(name))
        if handler is None or name not in {t["name"] for t in self.tools()}:
            return self._text(f"unknown tool {name!r}", error=True)
        if not isinstance(args, dict):
            return self._text("arguments must be an object", error=True)
        try:
            return self._text(handler(args))
        except KeyError as e:
            return self._text(str(e.args[0]) if e.args else "not found", error=True)
        except (LLMError, ValueError, InputProblem, OSError) as e:
            # Tool errors go back to the agent as text it can act on (the MCP way), never as a crash.
            return self._text(f"{type(e).__name__ if isinstance(e, OSError) else 'problem'}: {e}", error=True)
        except Exception as e:  # noqa: BLE001 - one bad call must never stop the server
            logs.get("mcp").error(f"tool {name}: unexpected error", exc_info=True)
            self.log("garlic-queue: tool error:\n" + logs.mask(traceback.format_exc()))
            return self._text(f"internal problem ({type(e).__name__}); see the MCP log", error=True)

    def tools(self):
        from . import console_ask, consoles, localtools, matchcheck, modules
        from .wiki import wiki_ready
        x87 = [X87_TOOL] if localtools.x87_supported() and localtools.x87_buildable(self.s) else []
        match = [matchcheck.TOOL] if matchcheck.available(self.s)[0] else []
        console_set_up = bool(consoles.oracle_folder(self.s) and consoles.consoles(self.s))
        questions = with_helper_options(TOOLS, wiki_ready(self.s),
                                        console_set_up and self._powerpc_profile() and bool(console_ask.usable(self.s)),
                                        bool(modules.helpers(self.s)))
        helpers = LOCAL_TOOLS + x87 + match + decomp_tools() + (CONSOLE_TOOLS if console_set_up else [])
        # Module tools have no console: they're listed whatever the profile (a module may add "targets" to narrow).
        return (questions + for_targets(helpers, config.profile_targets(self.s.tool_profile))
                + for_targets(modules.mcp_tools(settings=self.s), config.profile_targets("all")))

    # The helpers' own defaults are the PowerPC consoles' (big-endian, PowerPC code). With tool_profile = xbox only,
    # the Original Xbox's are used instead (little-endian x86), so a model that leaves them out isn't misled.
    ORIGINAL_XBOX_DEFAULTS = {"compiler_idiom": {"arch": "x86", "endian": "little"}}

    def _decomp_handler(self, name):
        """The decompilation helper module tool called name, as a handler, or None."""
        from . import localtools
        defaults = {} if self._powerpc_profile() else self.ORIGINAL_XBOX_DEFAULTS.get(name, {})
        for module in decomp_modules():
            if any(tool["name"] == name for tool in module.TOOLS):
                def handler(args, module=module):
                    if isinstance(args, dict):
                        args = {**defaults, **{k: v for k, v in args.items() if v not in (None, "")}}
                    try:
                        return localtools.to_json(module.call(name, args))
                    except (TypeError, IndexError) as e:   # a wrong kind of argument: say so, it's not our crash
                        raise ValueError(f"an argument has the wrong form ({e})") from None
                return handler
        return None

    def _module_handler(self, name):
        """The user's module tool called name, as a handler, or None. modules.call_tool returns JSON text."""
        from . import modules
        if any(tool["name"] == name for tool in modules.mcp_tools(settings=self.s)):
            return lambda args: modules.call_tool(name, args)
        return None

    # Local helpers (localtools.py): nothing leaves this PC.
    def tool_mem32_to_64(self, args):
        from . import localtools
        if args.get("mode") == "addr":
            if args.get("guest_addr") in (None, ""):
                raise ValueError("addr mode needs guest_addr")
            return localtools.to_json(localtools.translate_address(
                args["guest_addr"], args.get("offset") or 0, args.get("host_base") or 0,
                args.get("mask") if args.get("mask") not in (None, "") else 0xFFFFFFFF))
        if args.get("mode") == "struct":
            return localtools.compare_structs(args.get("fields"), args.get("pack") or 0)
        raise ValueError("mode is addr or struct")

    def tool_vmx128_eval(self, args):
        from . import localtools
        return localtools.to_json(localtools.vmx128_eval(args.get("op", ""), args.get("a", ""), args.get("b", ""),
                                                         args.get("imm", 0)))

    def tool_match_check(self, args):
        """README section 9f: the candidate is compiled beside the recompiled original and both run on the same
        inputs (matchcheck.py)."""
        from . import localtools, matchcheck
        return localtools.to_json(matchcheck.check(self.s, args.get("generated_index", ""),
                                                   args.get("function_name", ""), args.get("candidate_source", ""),
                                                   args.get("cases"), args.get("seed")))

    def tool_x87_eval(self, args):
        from . import localtools
        try:
            return localtools.to_json(localtools.x87_eval(self.s, args.get("op", ""), args.get("a", ""),
                                                          args.get("b", "0.0"), args.get("cw_hex") or "0x027F"))
        except RuntimeError as e:          # no compiler, or the helper failed: say so plainly
            raise ValueError(str(e)) from None

    # The instruction oracle: its own client does the work; keys stay in its environment.
    def _oracle(self, command, args, on=None):
        from . import consoles
        code, output = consoles.run_client(self.s, command, args, on=on)
        return output if code == 0 else f"(exit code {code})\n{output}"

    def tool_oracle_status(self, args):
        from . import consoles
        return "\n".join(consoles.status_lines(self.s))

    def tool_oracle_selftest(self, args):
        return self._oracle("selftest", [], on=args.get("console") or "both")

    def tool_oracle_exec(self, args):
        operands = args.get("operands") or {}
        if not isinstance(operands, dict):
            raise ValueError("operands must be an object, such as {\"fb\": \"0x3ff8000000000000\"}")
        extra = ["--op", str(args["op"]), "--operands", json.dumps(operands)]
        if args.get("imm"):
            extra += ["--imm", ",".join(str(int(x)) for x in args["imm"])]
        return self._oracle("exec", extra, on=args.get("console") or None)

    def tool_oracle_compare(self, args):
        cases = int(args.get("cases") or 200)
        if not 1 <= cases <= 5000:
            raise ValueError("cases must be 1..5000")
        return self._oracle("compare", ["--op", str(args["op"]), "--cases", str(cases)], on="both")

    def tool_oracle_sweep(self, args):
        extra = ["--op", str(args["op"]), "--count", str(int(args.get("count") or 1 << 20))]
        if args.get("mode"):
            extra += ["--mode", str(args["mode"])]
        if args.get("field"):
            extra += ["--field", str(args["field"])]
        return self._oracle("sweep", extra, on=args.get("console") or None)

    @staticmethod
    def _text(text, error=False):
        return {"content": [{"type": "text", "text": text}], "isError": error}

    @staticmethod
    def _think(args):
        think = args.get("think")
        if think is None:
            return None
        think = str(think).strip().lower()
        if think not in config.REASONING_EFFORTS or not think:
            raise ValueError("think must be one of " + ", ".join(e for e in config.REASONING_EFFORTS if e))
        return think

    @staticmethod
    def _text_arg(args, key, required=False):
        value = args.get(key)
        if value is None:
            if required:
                raise ValueError(f"{key} is needed")
            return None
        if not isinstance(value, str) or (required and not value.strip()):
            raise ValueError(f"{key} must be text" + (" (not empty)" if required else ""))
        return value

    def tool_ask_model(self, args):
        question = self._text_arg(args, "question", required=True)
        system = self._text_arg(args, "system")
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": question}]
        think = self._think(args)
        with_wiki, with_consoles = self._flag(args, "wiki"), self._consoles_flag(args)
        with_modules = self._flag(args, "modules")
        topic = question.strip().splitlines()[0][:60]
        self.client.check_size(messages)          # too large: say so now, nothing is sent or kept
        done = threading.Event()
        outcome = {}
        lock = threading.Lock()

        def tally(result, seconds):
            try:
                return Tally(self.s.data_path).add("mcp", topic, result, seconds)
            except (OSError, TimeoutError):
                return None

        def work():
            try:
                helpers = self._helpers(with_wiki, with_consoles, with_modules)
                if helpers:
                    from .askloop import ask_with_helpers
                    # The budget keeps every lookup and console result inside the model's context window.
                    outcome["answer"], outcome["seconds"], _ = ask_with_helpers(
                        lambda m, t: self.client.chat(m, max_tokens=t, reasoning_effort=think), question,
                        helpers, system=system or "",
                        budget_chars=int(self.client.prompt_budget(None) * self.s.chars_per_token))
                else:
                    outcome["answer"], outcome["seconds"] = self.client.chat(messages, reasoning_effort=think)
                outcome["call"] = tally("answered", outcome["seconds"])
            except Exception as e:  # noqa: BLE001 - handed back below, never lost
                outcome["error"] = e
                if not isinstance(e, (PromptTooLarge, ServerUnavailable)):
                    outcome["call"] = tally("no answer", 0.0)
            with lock:
                done.set()
                job_id = outcome.get("job")
            if job_id:                             # the agent stopped waiting: keep the answer in the job
                self._finish_job(job_id, outcome)
        threading.Thread(target=work, daemon=True, name="garlic-queue-ask").start()
        if not done.wait(self.ask_wait_seconds):
            with lock:
                if not done.is_set():
                    spec = {"prompt": question, "name": "ask_model: " + topic}
                    if system:
                        spec["system"] = system
                    if think:
                        spec["reasoning_effort"] = think
                    if with_wiki:
                        spec["wiki"] = True
                    if with_consoles:
                        spec["consoles"] = True
                    if with_modules:
                        spec["modules"] = True
                    # Each lookup, console run or module use means one more model request: hold the job long
                    # enough for all.
                    requests = 1 + (self.s.wiki_rounds + 1 if with_wiki else 0) + \
                        (self.s.oracle_rounds + 1 if with_consoles else 0) + \
                        (self._module_rounds() + 1 if with_modules else 0)
                    job = self.store.add_answering(spec, hold_seconds=requests * self.s.timeout_seconds + 120)
                    outcome["job"] = job["id"]
                    return (f"The model is still answering (slow hardware). The answer will be kept in job "
                            f"{job['id']}: call get_result with that job id in a minute or two.")
        if "error" in outcome:
            raise outcome["error"]
        number = outcome.get("call")
        return outcome["answer"] + (f"\n\n[call {number}, {outcome['seconds']:.1f} s]" if number else "")

    def _finish_job(self, job_id, outcome):
        error = outcome.get("error")
        try:
            self.store.finish_answering(job_id, answer=outcome.get("answer"), call=outcome.get("call"),
                                        error=None if error is None else str(error),
                                        too_large=isinstance(error, PromptTooLarge))
            logs.get("mcp").info(f"ask_model answer kept in job {job_id}")
        except Exception:  # noqa: BLE001
            logs.get("mcp").error(f"couldn't store the answer of job {job_id}", exc_info=True)

    def _add(self, kind, spec, args):
        if args.get("name") is not None:
            spec["name"] = self._text_arg(args, "name")
        think = self._think(args)
        if think:
            spec["reasoning_effort"] = think
        job = self.store.add(kind, spec)
        working = "the queue is being worked on" if self._queue_active() else \
            "nothing is working on the queue right now: start one with  garlic-queue run"
        return f"added job {job['id']} ({kind}); {working}. Fetch the result with get_result."

    def tool_add_question(self, args):
        spec = {"prompt": self._text_arg(args, "question", required=True)}
        for key in ("wiki", "consoles", "modules"):
            if self._consoles_flag(args) if key == "consoles" else self._flag(args, key):
                spec[key] = True
        return self._add("qa", spec, args)

    def _powerpc_profile(self):
        """True when tool_profile includes a PowerPC console (ps3 or x360). An Original Xbox-only profile never gets
        the consoles: they are PowerPC, and their float results aren't the Xbox's x87 results."""
        return bool(config.profile_targets(self.s.tool_profile) & {"ps3", "x360"})

    def _consoles_flag(self, args):
        wanted = self._flag(args, "consoles")
        if wanted and not self._powerpc_profile():
            raise ValueError("consoles: the PS3 and Xbox 360 are PowerPC; their results aren't Original Xbox (x86 "
                             "x87) results, and tool_profile lists the Original Xbox only. Use x87_eval")
        return wanted

    @staticmethod
    def _flag(args, key):
        value = args.get(key, False)
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value

    def _module_rounds(self):
        from . import modules
        return sum(getattr(h, "rounds", 1) for h in modules.helpers(self.s))

    def _helpers(self, with_wiki, with_consoles, with_modules=False):
        """The helpers asked for that are set up (asked-for ones that aren't are left out: a plain answer)."""
        from .console_ask import ConsoleHelper
        from .wiki import WikiHelper, ZimWiki, wiki_ready
        helpers = []
        if with_wiki and wiki_ready(self.s):
            helpers.append(WikiHelper(ZimWiki(self.s.wiki_path, self.s.wiki_max_chars), self.s.wiki_rounds))
        if with_consoles:
            console = ConsoleHelper(self.s)
            if console.available:
                helpers.append(console)
        if with_modules:
            from . import modules
            helpers += modules.helpers(self.s)
        return helpers

    def tool_add_review(self, args):
        spec = {"goal": self._text_arg(args, "goal", required=True)}
        if args.get("original") is not None:
            spec["original"] = self._text_arg(args, "original", required=True)
        elif args.get("file") is not None:
            spec["file"] = self._text_arg(args, "file", required=True)
        else:
            raise ValueError("give the text to rewrite (original) or an absolute file path (file)")
        for key in ("forbid", "max_passes"):
            if args.get(key) is not None:
                spec["forbidden_patterns" if key == "forbid" else key] = args[key]
        return self._add("review", spec, args)

    def tool_add_log_triage(self, args):
        spec = {"log": self._text_arg(args, "log", required=True)}
        for key in ("exit_code", "fail_patterns", "warn_patterns"):
            if args.get(key) is not None:
                spec[key] = args[key]
        return self._add("triage", spec, args)

    def _queue_active(self):
        age = lock_age(self.store)
        return age is not None and age < stale_after(self.s)

    def tool_list_jobs(self, args):
        jobs = self.store.all()
        if not args.get("all"):
            jobs = [j for j in jobs if j["status"] not in ("done", "cancelled")] or jobs[-10:]
        lines = [f"{j['id']}  {j['kind']:<7} {j['status']:<10} calls {len(j['calls']):>3}"
                 + (f"  {j['name']}" if j.get("name") else "")
                 + (f"  ({j['error']})" if j.get("error") and j["status"] not in FINISHED else "") for j in jobs]
        state = "the queue is being worked on" if self._queue_active() else "nothing is working on the queue"
        return ("\n".join(lines) or "no jobs") + f"\n\n{state}."

    def tool_get_result(self, args):
        job_id = self._text_arg(args, "job_id", required=True).strip()
        job = self.store.load(job_id)
        if job["status"] not in FINISHED:
            note = " (the model is still answering it)" if job["status"] == "answering" else ""
            return f"job {job_id} isn't finished yet (status {job['status']}){note}; ask again in a minute."
        state = job.get("state") or {}
        text = state.get("draft") if job["kind"] == "review" else state.get("answer")
        if args.get("full_report") or job["kind"] == "triage" or job["status"] != "done" or not isinstance(text, str):
            report = self.store.reports / f"{job_id}.md"
            if report.is_file():
                return report.read_text(encoding="utf-8")
        return text if isinstance(text, str) else f"job {job_id} ended {job['status']} with no result"


def run(settings, run_queue=True):
    if sys.platform == "win32":
        # Binary stdio: Windows would otherwise turn \n into \r\n inside the messages' framing.
        import msvcrt
        import os
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    McpServer(settings, run_queue=run_queue).serve()
    return 0
