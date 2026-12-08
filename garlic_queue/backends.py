"""Other places a question can go besides the OpenAI-compatible server at base_url: the `backend` setting.

  cmd:<command>
      A program on this computer. It gets the question on its standard input and prints the answer on its standard
      output: a script, another tool's command line, a model runner that isn't a server.
  mcp:<server command>#<tool>[#<argument name>]
      A tool of another MCP server that wraps a model (another LLM, a local one, a service). garlic-queue starts the
      server, calls <tool> with {<argument name>: question} (the name defaults to "prompt") and uses its text.
  openai:<address>[#<model>]
      Another OpenAI-compatible server. The same as base_url and model, so the settings loader turns it into those.

The key (the variable named by api_key_env) is never put on a command line or in a message. A program or MCP
server that needs a key reads it from its own environment, which it inherits. Standard library only, and nothing
here knows about one game, model or computer.
"""
import json
import os
import queue
import shlex
import subprocess
import threading
from pathlib import Path

KINDS = ("cmd", "mcp", "openai")
# A garlic-queue whose backend runs another garlic-queue whose backend runs another... would never end. Each level
# tells its children how deep they are; past this many, the innermost refuses instead of starting one more.
DEPTH_VARIABLE = "GARLIC_QUEUE_BACKEND_DEPTH"
MAX_DEPTH = 3
MCP_PROTOCOL = "2025-06-18"


class BackendFailed(Exception):
    """The backend didn't give an answer. The message never contains the key."""


def parse(spec):
    """(kind, target, tool, argument) for a backend setting, or raises ValueError saying what's wrong.
    kind is "" for an empty setting (the usual server at base_url)."""
    spec = (spec or "").strip()
    if not spec:
        return "", "", "", ""
    kind, sep, rest = spec.partition(":")
    kind = kind.strip().lower()
    if not sep or kind not in KINDS:
        raise ValueError(f"backend must start with {', '.join(k + ':' for k in KINDS)} (or be empty to use "
                         "base_url); see README section 9d")
    rest = rest.strip()
    if kind == "cmd":
        if not rest:
            raise ValueError("backend = 'cmd:' needs the command after the colon, for example "
                             "cmd:python3 my_model.py")
        return kind, rest, "", ""
    if kind == "mcp":
        parts = [p.strip() for p in rest.split("#")]
        if len(parts) < 2 or not parts[0] or not parts[1] or len(parts) > 3:
            raise ValueError("backend = 'mcp:...' is mcp:<server command>#<tool>[#<argument name>]")
        return kind, parts[0], parts[1], (parts[2] if len(parts) == 3 and parts[2] else "prompt")
    address, _, model = rest.partition("#")
    if not address.strip():
        raise ValueError("backend = 'openai:...' is openai:<address>[#<model>]")
    return kind, address.strip(), "", model.strip()


def label(spec):
    """A short, safe description for messages and logs: the program's name, never its arguments (they could hold
    something private)."""
    try:
        kind, target, tool, _ = parse(spec)
    except ValueError:
        return "an unusable backend setting"
    if not kind:
        return "the server at base_url"
    if kind == "openai":
        return "an OpenAI-compatible server"
    words = split_command(target)
    program = Path(words[0]).name if words else "?"
    return f"the program {program}" if kind == "cmd" else f"the MCP tool {tool} (server {program})"


def split_command(text):
    """A command line as a list of words. Windows paths keep their backslashes."""
    if os.name != "nt":
        return shlex.split(text)
    words = shlex.split(text, posix=False)
    return [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "\"'" else w for w in words]


def flatten(messages):
    """One text for a backend that takes a single prompt. A plain question stays as it is; a conversation (the
    helper loop's, with a model's earlier requests and their results) is written out turn by turn."""
    if isinstance(messages, str):
        return messages
    if len(messages) == 1 and messages[0].get("role") == "user":
        return messages[0].get("content") or ""
    names = {"system": "Instructions", "user": "User", "assistant": "Assistant"}
    turns = [f"[{names.get(m.get('role'), str(m.get('role')).title())}]\n{m.get('content') or ''}" for m in messages]
    return "\n\n".join(turns) + "\n\n[Assistant]\n"


def _child_env():
    env = dict(os.environ)
    env[DEPTH_VARIABLE] = str(_depth() + 1)
    return env


def _depth():
    try:
        return int(os.environ.get(DEPTH_VARIABLE, "0"))
    except ValueError:
        return 0


def ask(spec, messages, timeout):
    """The backend's answer to messages (a list of chat messages or a text). Raises BackendFailed."""
    kind, target, tool, argument = parse(spec)
    if kind not in ("cmd", "mcp"):
        raise BackendFailed(f"backend {kind or '(none)'} is answered by the normal server code, not here")
    if _depth() >= MAX_DEPTH:
        raise BackendFailed(f"backends nested {MAX_DEPTH} deep (a backend that runs garlic-queue with a backend "
                            "that runs garlic-queue...); stopped so it can't go on forever")
    prompt = flatten(messages)
    if kind == "cmd":
        return _ask_program(target, prompt, timeout)
    return _ask_mcp(target, tool, argument, prompt, timeout)


def _ask_program(command, prompt, timeout):
    name = label("cmd:" + command)
    try:
        done = subprocess.run(command, shell=True, input=prompt, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=_child_env())
    except subprocess.TimeoutExpired:
        raise BackendFailed(f"{name} didn't answer within {timeout} s") from None
    except OSError as e:
        raise BackendFailed(f"{name} couldn't be started ({type(e).__name__})") from None
    if done.returncode:
        detail = done.stderr.strip()[-300:]
        raise BackendFailed(f"{name} stopped with exit code {done.returncode}" + (f": {detail}" if detail else ""))
    return done.stdout


def _ask_mcp(server, tool, argument, prompt, timeout):
    """Starts the MCP server over standard input and output, calls one tool, and stops the server again."""
    name = label(f"mcp:{server}#{tool}")
    try:
        process = subprocess.Popen(split_command(server), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                   bufsize=1, env=_child_env())
    except (OSError, ValueError) as e:
        raise BackendFailed(f"{name} couldn't be started ({type(e).__name__})") from None
    lines = queue.Queue()

    def read():  # a thread, so a silent server can't hold us past the time limit
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    timer = threading.Timer(timeout, process.kill)
    timer.start()

    def send(message):
        try:
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
        except (OSError, ValueError):
            raise BackendFailed(f"{name} closed its input") from None

    def answer_to(want):
        while True:
            line = lines.get()
            if line is None:
                stopped = "was stopped after the time limit" if not timer.is_alive() else "closed the connection"
                raise BackendFailed(f"{name} {stopped}")
            try:
                message = json.loads(line)
            except ValueError:
                continue                        # a line that isn't part of the protocol
            if not isinstance(message, dict):
                continue
            if "method" in message and "id" in message:
                # The server asks us something (ping, roots, sampling): answer so it never waits on us.
                reply = {"result": {}} if message["method"] == "ping" else {
                    "error": {"code": -32601, "message": "not supported by garlic-queue"}}
                send({"jsonrpc": "2.0", "id": message["id"], **reply})
                continue
            if message.get("id") != want:
                continue
            if "error" in message:
                error = message["error"]
                text = error.get("message", error) if isinstance(error, dict) else error
                raise BackendFailed(f"{name} refused: {str(text)[:300]}")
            return message.get("result") or {}

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": MCP_PROTOCOL, "capabilities": {},
                         "clientInfo": {"name": "garlic-queue", "version": "1"}}})
        answer_to(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": tool, "arguments": {argument: prompt}}})
        result = answer_to(2)
        content = result.get("content") if isinstance(result.get("content"), list) else []
        text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
        if result.get("isError"):
            raise BackendFailed(f"{name} reported a problem: {text[:300]}")
        return text
    finally:
        timer.cancel()
        try:
            process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        reader.join(timeout=2)                  # the server has ended, so its output is at its end too
        if not reader.is_alive():
            process.stdout.close()
