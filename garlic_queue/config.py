"""Settings: defaults, then a TOML config file, then environment variables (highest wins).

Config file search order (first one found is used):
  1. the --config argument
  2. $GARLIC_QUEUE_CONFIG
  3. ./garlic-queue.toml
  4. portable (run from the unzipped folder, or $GARLIC_QUEUE_HOME set): settings.toml in that folder.
     Installed with pip: the per-user config folder, %APPDATA%\\garlic-queue\\config.toml on Windows,
     $XDG_CONFIG_HOME/garlic-queue/config.toml (or ~/.config/...) elsewhere

Portable means everything garlic-queue keeps (settings, jobs, reports, tally) stays inside its own folder, so the
folder can be moved or copied to another drive or computer and keeps working. Relative paths in a settings file
(data_dir, wiki_zim) count from the settings file's folder, so they move with it.

The API key is never stored in the config file itself: the file names the environment variable that holds it
(api_key_env, default GARLIC_QUEUE_API_KEY).
"""
import os
import re
import sys
import threading
from dataclasses import dataclass, field, fields
from pathlib import Path

from . import backends

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - older Python
    tomllib = None


BUNDLED_ORACLE = "console-oracle"  # the PS3 / Xbox 360 instruction oracle that comes with garlic-queue


@dataclass
class Settings:
    # Server
    base_url: str = "http://localhost:8080"  # OpenAI-compatible root; see api_root for what is appended
    server_name: str = ""  # a short name for this server in the window, e.g. PS4 ("" = Model)
    model: str = ""  # empty: let the server use its loaded model
    api_key_env: str = "GARLIC_QUEUE_API_KEY"  # name of the env var holding the key (may be unset)
    api_key_file: str = ""  # or: a file holding only the key (used when the variable is unset)
    timeout_seconds: int = 300
    retries: int = 0  # sends a request again this many times after an HTTP 503 or a
                      # connection the server dropped mid-request (5 s apart)
    temperature: float = 0.2
    top_p: float = 0.0  # 0 = don't send (the server's own); e.g. 0.8 for Qwen3.5 non-thinking
    top_k: int = 0  # 0 = don't send; e.g. 20
    presence_penalty: float = 0.0  # 0 = don't send; e.g. 1.5 against repeating itself
    cross_check: bool = False  # this server's answers are used only when two servers agree; on a
                               # split a third is asked, none decides alone (crosscheck.py)
    max_reply_tokens: int = 1500
    strip_thinking: bool = True  # remove <think>...</think> blocks from answers
    reasoning_effort: str = ""  # empty: don't send; else none/minimal/low/medium/high (thinking models)
    enable_thinking: str = ""  # empty: don't send; "on"/"off": chat_template_kwargs.enable_thinking
    # garlic-queue's own encrypted link (GLK1) to a model server on your network: "auto" uses it whenever the
    # server offers it and otherwise talks as before; "off" never; "require" refuses an unencrypted LAN server.
    # Sending files to consoles (FTP, webMAN) is never affected.
    encrypt_links: str = "auto"
    thinking_tokens: int = 0  # added to every request's max_tokens for the model's thinking
    # Where questions go instead of base_url (README section 9d): cmd:<program>, mcp:<server>#<tool>, or
    # openai:<address>[#<model>]. Empty: the OpenAI-compatible server at base_url, the usual.
    backend: str = ""
    # More servers beside this one (README section 9e): [servers.NAME] tables in the settings file, each with any of
    # SERVER_KEYS. Every request goes to a server that is free (in server_order priority, default main first).
    servers: dict = field(default_factory=dict)
    # Priority order for choosing which LLM answers first, e.g. ["gaming-pc", "main", "laptop"].
    # Empty list means main first, then [servers.NAME] in the order written.
    server_order: list = field(default_factory=list)
    # [servers.NAME] tables with enabled = false: servers that are planned but not set up yet (no address or key so
    # far). They are listed by doctor and the window as "not set up yet" and never asked. validate() moves them here.
    planned_servers: dict = field(default_factory=dict)
    thermal_path: str = ""  # e.g. /thermal.json: a laptop's heat state (asked with its own
                            # key); "stopped" = skipped, cooler laptops first. "" = not asked
    health_path: str = ""  # e.g. /health: asked (no key) before using this server; "" = not
    slots: int = 1  # requests this server works on at once
    slot_wait_seconds: int = 600  # how long a request waits for a free server before "busy"
    slots_dir: str = ""  # where the slot locks live ("" = data folder/slots); programs that
                         # share a folder share the servers fairly

    # Prompt-size guard
    context_tokens: int = 0  # 0: ask the server (/props, /v1/models); fallback below
    fallback_context_tokens: int = 4096
    chars_per_token: float = 3.5  # rough estimate used for the guard
    safety_margin_tokens: int = 256  # kept free so the server never refuses a borderline prompt
    max_input_chars: int = 0  # 0: no extra limit; otherwise anything longer is "too large"

    # Storage
    data_dir: str = ""  # empty: the per-user data folder (see default_data_path)
    pause_seconds: float = 5.0  # pause between queue requests
    max_failures: int = 3  # per job, then it is marked failed

    # Optional offline wiki / StackOverflow ZIMs (accessible to all LLMs when auto_wiki_all_servers is true)
    wiki_zim: str = ""  # path to a .zim file; empty disables unless wiki_dirs has matches
    wiki_dirs: list = field(default_factory=list)  # local/USB/GVFS/SMB folders holding .zim archives
    wiki_max_chars: int = 4000
    wiki_rounds: int = 3
    auto_wiki_all_servers: bool = True  # automatically attach brokered Wiki/SO for laptops/PCs too

    # Logs (data folder/logs): "" or "info" for the usual detail, "debug" for everything (also printed on screen)
    log_level: str = ""

    # Optional: the PS3 / Xbox 360 instruction oracle (real consoles answer single PowerPC instructions)
    oracle_dir: str = ""  # its folder (with tools/oracle_client.py); empty: the bundled one
    oracle_work_dir: str = ""  # where console builds keep their tools, packages and saved settings; empty: automatic
    oracle_results_dir: str = ""  # where oracle job-set outputs go; empty: data_path/oracle-jobs
    ps3_url: str = ""  # empty: the address saved in the oracle's builder
    x360_url: str = ""
    oracle_rounds: int = 4  # instructions the model may run per question when allowed to
    consoles: dict = field(default_factory=dict)  # unlimited [consoles.<id>] entries (multi-oracle non-collision)
    allow_network_deploy: bool = True  # safe LAN-only deploy/update for ethernet consoles

    # Hardware / fleet metadata & module controls
    machine_type: str = ""  # "", "ps4", "ps3", "laptop_gpu", "laptop_igpu", "desktop_gpu", "cpu"
    model_dir: str = ""  # local GGUF/model directory for local LLM scripts
    max_ram_mb: int = 0  # optional host RAM commit limit in MB (0 = auto)
    use_extended_modules: bool = True  # auto-load extended_modules/ alongside builtin_modules/ and modules/
    use_extended_mcp: bool = False  # expose all extended_modules/ tools over MCP (off by default to protect small-model context budgets)

    # Which consoles' helper tools an AI agent sees over MCP. Fewer tools make a shorter tool list, which matters
    # for small local models: "all", "none", or any of xbox, x360, ps3, comma-separated (see TOOL_TARGETS).
    tool_profile: str = "all"

    # Optional: match_check, the recompiler match checker (rexmatch, README section 9f). An agent sends readable C++
    # for one recompiled function; it is compiled beside the recompiled original and both run on the same inputs.
    match_tool: str = ""  # rexmatch.py; empty: match_check isn't offered
    match_sdk_include: str = ""  # the recompiler SDK's include folder
    match_image: str = ""  # optional: the game's in-memory image (real constants)
    match_compiler: str = "clang++"
    match_wrap: str = ""  # optional: put before each compile, e.g. a build queue ending in --
    match_cases: int = 20000  # random inputs per check
    match_timeout_seconds: int = 1800  # for the compile, and again for the run

    # Optional: hands-off jobs the window's Schedules & Dashboard watch (docs/JOB-STATUS.md)
    status_files: list = field(default_factory=list)
    auto_jobs: list = field(default_factory=list)  # offline workflow / handoff auto-job presets

    source: str = field(default="defaults", repr=False)
    base_dir: str = field(default="", repr=False)  # the settings file's folder: relative paths count from here
    warnings: list = field(default_factory=list, repr=False)

    @property
    def api_key(self):
        """The key: the environment variable named by api_key_env, else the first line of api_key_file. Read when
        needed and never stored in the settings, printed or logged."""
        key = os.environ.get(self.api_key_env)
        if key or not self.api_key_file:
            return key or None
        try:
            with open(self._resolve(self.api_key_file), encoding="utf-8-sig") as f:
                return f.readline().strip() or None
        except (OSError, UnicodeDecodeError):
            return None

    def _resolve(self, value):
        path = Path(value).expanduser()
        return path if path.is_absolute() or not self.base_dir else Path(self.base_dir) / path

    @property
    def status_paths(self):
        """The Schedules tab's status files as paths (relative ones count from the settings file's folder)."""
        return [self._resolve(p) for p in self.status_files]

    @property
    def data_path(self):
        return self._resolve(self.data_dir) if self.data_dir else default_data_path()

    @property
    def oracle_path(self):
        """The instruction oracle's folder: oracle_dir, else the copy that comes with garlic-queue
        (console-oracle/ next to the garlic_queue package)."""
        if self.oracle_dir:
            return self._resolve(self.oracle_dir)
        bundled = Path(__file__).resolve().parent.parent / BUNDLED_ORACLE
        return bundled if (bundled / "tools" / "oracle_client.py").is_file() else None

    def resolved(self, value):
        """A path setting as a full path (relative ones count from the settings file's folder); "" stays ""."""
        return str(self._resolve(value)) if value else ""

    @property
    def backend_kind(self):
        """"cmd" or "mcp" when questions go to such a backend, else "" (an openai: backend becomes base_url)."""
        return self.backend.split(":", 1)[0].strip().lower() if self.backend else ""

    @property
    def wiki_path(self):
        raw = str(self.wiki_zim or "").strip()
        if not raw:
            return ""
        if raw.lower().startswith("smb://") or raw.startswith(("\\\\", "//")):
            from . import zim_manager
            resolved, _, _ = zim_manager.resolve_zim_location(raw, base_dir=self.base_dir)
            return resolved
        return str(self._resolve(raw))

    @property
    def api_root(self):
        """Where /chat/completions and /models live.

        A plain server address (http://localhost:8080) gets /v1 added. An address that already names an API
        version (http://localhost:1234/v1, Gemini's https://generativelanguage.googleapis.com/v1beta/openai/,
        https://host/api/v1) is used as it is. A full .../chat/completions address is cut back to its root.
        """
        root = self.base_url.rstrip("/")
        if root.endswith("/chat/completions"):
            return root[: -len("/chat/completions")]
        path = root.split("://", 1)[-1].partition("/")[2]
        segments = [seg for seg in path.split("/") if seg]
        names_a_version = any(API_VERSION_SEGMENT.fullmatch(seg) for seg in segments)
        if names_a_version or (segments and segments[-1].lower() == "openai"):
            return root
        return root + "/v1"

    @property
    def chat_url(self):
        return self.api_root + "/chat/completions"

    @property
    def models_url(self):
        return self.api_root + "/models"

    @property
    def server_root(self):
        """The address before the API version: where llama.cpp answers /props."""
        api = self.api_root
        scheme, sep, rest = api.partition("://")
        host, _, path = rest.partition("/")
        kept = []
        for seg in path.split("/"):
            if API_VERSION_SEGMENT.fullmatch(seg) or seg.lower() == "openai":
                break
            if seg:
                kept.append(seg)
        return scheme + sep + "/".join([host] + kept)


API_VERSION_SEGMENT = re.compile(r"v\d+[a-z0-9]*", re.IGNORECASE)

LIMITS = {
    "timeout_seconds": (5, 3600, "seconds to wait for one answer"),
    "temperature": (0.0, 2.0, "0 = most predictable; above 1 the answers get erratic"),
    "top_p": (0.0, 1.0, "0 = not sent; otherwise only the likeliest words adding up to this share are picked from"),
    "top_k": (0, 1000, "0 = not sent; otherwise only this many likeliest words are picked from"),
    "presence_penalty": (-2.0, 2.0, "0 = not sent; above 0 discourages repeating words already used"),
    "max_reply_tokens": (16, 32768, "longest answer to ask for; must also fit inside the context window"),
    "context_tokens": (0, 1048576, "0 = ask the server; otherwise at least 512"),
    "fallback_context_tokens": (512, 1048576, "used when the server doesn't report its context window"),
    "chars_per_token": (1.0, 8.0, "characters per token for the size estimate; lower is more cautious"),
    "safety_margin_tokens": (0, 8192, "tokens kept free on top of the reply"),
    "max_input_chars": (0, 10_000_000, "0 = no extra limit"),
    "pause_seconds": (0, 3600, "rest between queue requests"),
    "max_failures": (1, 100, "failed requests in a row before a job is marked failed"),
    "wiki_max_chars": (200, 100_000, "characters of each article the model gets"),
    "wiki_rounds": (0, 10, "lookups per question"),
    "oracle_rounds": (0, 20, "instructions the model may run on the consoles per question"),
    "match_cases": (100, 10_000_000, "random inputs match_check runs each candidate on"),
    "match_timeout_seconds": (30, 14400, "seconds match_check allows the compile, and again the run"),
    "thinking_tokens": (0, 32768, "extra reply tokens for a model that thinks before answering"),
    "slots": (1, 16, "requests one server works on at once"),
    "retries": (0, 3, "times a request is sent again after an HTTP 503 or a dropped connection"),
    "slot_wait_seconds": (0, 7200, "seconds a request waits for a free server"),
}

SERVER_KEYS = ("base_url", "server_name", "model", "model_dir", "max_ram_mb", "api_key_env", "api_key_file",
               "timeout_seconds", "temperature", "top_p", "top_k", "presence_penalty", "cross_check",
               "max_reply_tokens", "strip_thinking", "reasoning_effort", "enable_thinking", "thinking_tokens",
               "context_tokens", "fallback_context_tokens", "chars_per_token", "safety_margin_tokens",
               "max_input_chars", "health_path", "slots", "enabled", "retries", "thermal_path", "machine_type",
               "encrypt_links")
SERVER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def looks_like_a_key(name):
    if name.isupper() or name.islower() and "_" in name:
        return len(name) > 64
    return any(c.isdigit() for c in name) and any(c.islower() for c in name) and len(name) >= 16


REASONING_EFFORTS = ("", "none", "minimal", "low", "medium", "high")
TOOL_TARGETS = ("xbox", "x360", "ps3")


def profile_targets(profile):
    words = [w for w in str(profile or "").replace(" ", ",").lower().split(",") if w]
    if not words or words == ["all"]:
        return set(TOOL_TARGETS)
    if words == ["none"]:
        return set()
    unknown = [w for w in words if w not in TOOL_TARGETS]
    if unknown:
        raise ValueError(f"tool_profile = {profile!r}: {', '.join(unknown)} isn't a console name; use all, none, "
                         f"or any of {', '.join(TOOL_TARGETS)} separated by commas")
    return set(words)


def ordered_server_names(s):
    """Active server names in priority order (first = highest priority): 'main' and active [servers.NAME]."""
    available = ["main"] + list((getattr(s, "servers", None) or {}).keys())
    seen = set()
    out = []
    for name in (getattr(s, "server_order", None) or []):
        if name in available and name not in seen:
            out.append(name)
            seen.add(name)
    for name in available:
        if name not in seen:
            out.append(name)
            seen.add(name)
    return out


def validate(s):
    """Raises ValueError naming the setting, the allowed range and the value found."""
    problems = []
    for name, (low, high, meaning) in LIMITS.items():
        value = getattr(s, name)
        if not low <= value <= high:
            problems.append(f"{name} = {value} is outside {low}..{high} ({meaning})")
    if 0 < s.context_tokens < 512:
        problems.append(f"context_tokens = {s.context_tokens}: use 0 (ask the server) or at least 512")
    s.base_url = s.base_url.strip()
    if not s.base_url.startswith(("http://", "https://")):
        problems.append(f"base_url = {s.base_url!r} must start with http:// or https://")
    elif not s.base_url.split("://", 1)[1].split("/", 1)[0].strip(":"):
        problems.append(f"base_url = {s.base_url!r} has no server name or address after "
                        f"{s.base_url.split('://')[0]}://")
    elif "@" in s.base_url.split("://", 1)[1].split("/", 1)[0]:
        problems.append("base_url must not contain a user name or password (user:password@host). Put the key in "
                        "the environment variable named by api_key_env instead, and consider that password exposed "
                        "if you shared the settings file")
    elif any(c in s.base_url for c in "?# "):
        problems.append(f"base_url = {s.base_url!r} must be a plain address: no spaces, '?' or '#' parts")
    if not ENV_NAME.fullmatch(s.api_key_env) or looks_like_a_key(s.api_key_env):
        problems.append("api_key_env must be the NAME of an environment variable, such as GARLIC_QUEUE_API_KEY. "
                        "What's there now looks like the key itself: remove it from the settings file, keep the "
                        "key only in the environment variable (README step 5), and consider the key exposed if "
                        "you shared that file")
    s.log_level = s.log_level.strip().lower()
    if s.log_level not in ("", "info", "debug"):
        problems.append(f"log_level = {s.log_level!r} must be empty, info or debug")
    s.reasoning_effort = s.reasoning_effort.strip().lower()
    if s.reasoning_effort not in REASONING_EFFORTS:
        problems.append(f"reasoning_effort = {s.reasoning_effort!r} must be empty (don't send it) or one of "
                        + ", ".join(e for e in REASONING_EFFORTS if e))
    s.enable_thinking = str(s.enable_thinking).strip().lower()
    s.enable_thinking = {"true": "on", "false": "off", "yes": "on", "no": "off"}.get(s.enable_thinking,
                                                                                     s.enable_thinking)
    s.encrypt_links = str(s.encrypt_links or "auto").strip().lower()
    if s.encrypt_links not in ("auto", "off", "require"):
        problems.append(f"encrypt_links = {s.encrypt_links!r} must be auto, off or require")
    if s.enable_thinking not in ("", "on", "off"):
        problems.append(f"enable_thinking = {s.enable_thinking!r} must be empty (don't send it), on or off")
    s.server_name = " ".join(str(s.server_name).split())
    if len(s.server_name) > 24:
        problems.append(f"server_name = {s.server_name!r} is too long (24 characters at most)")
    s.health_path = s.health_path.strip()
    if s.health_path and (not s.health_path.startswith("/") or any(c in s.health_path for c in "?# ")):
        problems.append(f"health_path = {s.health_path!r} must be empty or a plain path such as /health")
    s.thermal_path = s.thermal_path.strip()
    if s.thermal_path and (not s.thermal_path.startswith("/") or any(c in s.thermal_path for c in "?# ")):
        problems.append(f"thermal_path = {s.thermal_path!r} must be empty or a plain path such as /thermal.json")
    if not isinstance(s.server_order, list):
        problems.append("server_order must be a list of server names, e.g. ['gaming-pc', 'main']")
    else:
        s.server_order = [str(x).strip() for x in s.server_order if str(x).strip()]
    if not isinstance(s.servers, dict):
        problems.append("servers must be tables: [servers.laptop] with base_url = ... below it")
    else:
        active, planned = {}, dict(s.planned_servers or {})
        for name, table in s.servers.items():
            if isinstance(table, dict) and "enabled" in table:
                table = dict(table)
                on = table.pop("enabled")
                on = on.strip().lower() in ("1", "true", "yes", "on") if isinstance(on, str) else bool(on)
                (active if on else planned)[name] = table
            else:
                active[name] = table
        s.servers, s.planned_servers = active, planned
        for name in s.planned_servers:
            if not SERVER_NAME.fullmatch(str(name)) or name == "main" or name in s.servers:
                problems.append(f"[servers.{name}]: a server's name is a short word (letters, digits, - or _), "
                                "not \"main\", used once")
        for name, table in s.servers.items():
            if not SERVER_NAME.fullmatch(str(name)) or name == "main":
                problems.append(f"[servers.{name}]: a server's name is a short word (letters, digits, - or _), "
                                "not \"main\"")
            elif not isinstance(table, dict):
                problems.append(f"servers.{name} must be a table ([servers.{name}] with settings below it)")
            else:
                unknown = sorted(set(table) - set(SERVER_KEYS))
                if unknown:
                    problems.append(f"[servers.{name}] can't set {', '.join(unknown)}; a server sets any of "
                                    + ", ".join(SERVER_KEYS))
                elif "base_url" not in table:
                    problems.append(f"[servers.{name}] needs a base_url")
    try:
        kind, target, _, model = backends.parse(s.backend)
    except ValueError as e:
        problems.append(str(e))
    else:
        if kind == "openai":
            s.base_url, s.model, s.backend = target, model or s.model, ""
        else:
            s.backend = s.backend.strip()
    s.tool_profile = s.tool_profile.strip().lower() or "all"
    try:
        profile_targets(s.tool_profile)
    except ValueError as e:
        problems.append(str(e))
    ctx = s.context_tokens or s.fallback_context_tokens
    if s.max_reply_tokens + s.safety_margin_tokens >= ctx:
        problems.append(f"max_reply_tokens ({s.max_reply_tokens}) + safety_margin_tokens ({s.safety_margin_tokens}) "
                        f"leave no room for the question in a {ctx}-token context window; lower them")
    if problems:
        raise ValueError("setting out of range:\n  " + "\n  ".join(problems))
    return s


def server_settings(s, name):
    import copy
    table = s.servers[name]
    one = copy.copy(s)
    one.servers, one.planned_servers, one.consoles, one.auto_jobs, one.server_order, one.warnings = {}, {}, {}, [], [], []
    if "server_name" not in table:
        one.server_name = name
    if "api_key_file" in table and "api_key_env" not in table:
        one.api_key_env = "GARLIC_QUEUE_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper() + "_KEY"
    if "api_key_env" in table and "api_key_file" not in table:
        one.api_key_file = ""
    for key, value in table.items():
        try:
            setattr(one, key, _coerce(key, value))
        except (TypeError, ValueError):
            raise ValueError(f"[servers.{name}] {key} = {value!r} isn't the right kind of value") from None
    try:
        return validate(one)
    except ValueError as e:
        raise ValueError(f"[servers.{name}]: {e}") from None


ENV_OVERRIDES = {
    "GARLIC_QUEUE_BASE_URL": "base_url",
    "GARLIC_QUEUE_MODEL": "model",
    "GARLIC_QUEUE_CONTEXT_TOKENS": "context_tokens",
    "GARLIC_QUEUE_DATA_DIR": "data_dir",
    "GARLIC_QUEUE_TIMEOUT": "timeout_seconds",
    "GARLIC_QUEUE_WIKI_ZIM": "wiki_zim",
    "GARLIC_QUEUE_TOOL_PROFILE": "tool_profile",
    "GARLIC_QUEUE_BACKEND": "backend",
}


def app_home():
    if os.environ.get("GARLIC_QUEUE_HOME"):
        return Path(os.environ["GARLIC_QUEUE_HOME"]).expanduser()
    root = Path(__file__).resolve().parent.parent
    if (root / "pyproject.toml").is_file() and (root / "garlic_queue").is_dir():
        return root
    return None


def default_data_path():
    home = app_home()
    if home:
        return home / "data"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "garlic-queue"
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base) / "garlic-queue"


def user_config_path():
    home = app_home()
    if home:
        return home / "settings.toml"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "garlic-queue" / "config.toml"
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base) / "garlic-queue" / "config.toml"


def find_config(explicit=None):
    if explicit:
        if Path(explicit).expanduser().is_file():
            return Path(explicit).expanduser()
        raise FileNotFoundError(f"config file not found: {explicit}")
    candidates = [os.environ.get("GARLIC_QUEUE_CONFIG"), "garlic-queue.toml", user_config_path()]
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            return Path(c).expanduser()
    return None


def toml_string(text):
    if not any(c in text for c in ("'", "\n", "\r", "\t", "\x00")):
        return "'" + text + "'"
    esc = (text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
           .replace("\r", "\\r").replace("\t", "\\t"))
    return '"' + esc + '"'


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, (int, float)):
        return repr(value)
    return toml_string(str(value))


def in_server_tables(lines):
    inside, marks = False, []
    for line in lines:
        head = line.strip().replace(" ", "")
        if head.startswith("[") and not head.startswith("#"):
            inside = head.strip("[]").split(".", 1)[0] in ("servers", "consoles")
        marks.append(inside)
    return marks


def _write_atomic(path, text):
    import time
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(50):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.05)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def set_value_in_file(path, key, value):
    path = Path(path)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    new = f"{key} = {toml_value(value)}"
    servers = in_server_tables(lines)
    for i, line in enumerate(lines):
        if servers[i]:
            continue
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            lines[i] = new
            break
    else:
        block = ["", "[wiki]" if key.startswith("wiki_") and "[wiki]" not in lines else "", new]
        first_server = next((i for i, inside in enumerate(servers) if inside), None)
        if first_server is None:
            lines += block
        else:
            lines[first_server:first_server] = [w for w in block if w] + [""]
    _write_atomic(path, "\n".join(l for l in lines) + "\n")
    return path


def set_server_value_in_file(path, server, key, value):
    path = Path(path)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    new, header = f"{key} = {toml_value(value)}", f"[servers.{server}]"
    start = next((i for i, line in enumerate(lines) if line.strip().replace(" ", "") == header), None)
    if start is None:
        lines += ["", header, new]
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
        for i in range(start + 1, end):
            if lines[i].split("=", 1)[0].strip() == key and not lines[i].lstrip().startswith("#"):
                lines[i] = new
                break
        else:
            lines.insert(start + 1, new)
    _write_atomic(path, "\n".join(lines) + "\n")
    return path


def set_console_value_in_file(path, console_id, key, value):
    """Write or update one field inside [consoles.<console_id>] atomically."""
    cid = str(console_id or "").strip()
    if not SERVER_NAME.fullmatch(cid):
        raise ValueError(f"{cid!r} isn't a valid console ID (letters, digits, - and _, starting with a letter)")
    path = Path(path)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    new, header = f"{key} = {toml_value(value)}", f"[consoles.{cid}]"
    start = next((i for i, line in enumerate(lines) if line.strip().replace(" ", "") == header), None)
    if start is None:
        lines += ["", header, new]
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
        for i in range(start + 1, end):
            if lines[i].split("=", 1)[0].strip() == key and not lines[i].lstrip().startswith("#"):
                lines[i] = new
                break
        else:
            lines.insert(start + 1, new)
    _write_atomic(path, "\n".join(lines) + "\n")
    return path


def _coerce(name, value):
    kind = {f.name: f.type for f in fields(Settings)}[name]
    kind = kind if isinstance(kind, type) else {"int": int, "float": float, "bool": bool, "str": str,
                                                "list": list}[kind]
    if kind is bool and isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if kind is list:
        items = value.split(";") if isinstance(value, str) else value
        if not isinstance(items, (list, tuple)):
            raise TypeError("expected a list")
        return [str(x).strip() for x in items if str(x).strip()]
    return kind(value)


def load(explicit=None, environ=None):
    environ = os.environ if environ is None else environ
    s = Settings()
    path = find_config(explicit)
    if path:
        if tomllib is None:
            raise RuntimeError("reading a TOML config needs Python 3.11 or newer")
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path} can't be read: {e}. Text values need quotes, for example "
                             "base_url = \"http://localhost:8080\"") from None
        flat, where = {}, {}
        servers = data.pop("servers", {})
        if servers:
            flat["servers"], where["servers"] = servers, "[servers]"
        consoles_tbl = data.pop("consoles", {})
        if consoles_tbl:
            flat["consoles"], where["consoles"] = consoles_tbl, "[consoles]"
        for key, value in data.items():
            if key == "auto_jobs" and isinstance(value, list):
                flat["auto_jobs"], where["auto_jobs"] = value, "the top of the file"
                continue
            items = value.items() if isinstance(value, dict) else [(key, value)]
            place = f"[{key}]" if isinstance(value, dict) else "the top of the file"
            for name, setting in items:
                if name in flat:
                    raise ValueError(f"{name} is set twice in {path.name} (in {where[name]} and in {place}); "
                                     "delete one of them")
                flat[name], where[name] = setting, place
        known = {f.name for f in fields(Settings)} - {"source", "warnings"}
        for key, value in flat.items():
            if key not in known and key != "api_key":
                s.warnings.append(f"unknown setting {key!r} in {path.name} was ignored (a typo?)")
            if key == "api_key":
                raise ValueError("put the key in an environment variable and name it with api_key_env, "
                                 "not in the config file")
            if key == "servers":
                s.servers = value
            elif key == "consoles":
                s.consoles = value if isinstance(value, dict) else {}
            elif key == "auto_jobs":
                s.auto_jobs = list(value) if isinstance(value, list) else []
            elif key in known:
                try:
                    setattr(s, key, _coerce(key, value))
                except (TypeError, ValueError):
                    raise ValueError(f"{key} = {value!r} in {path.name} isn't the right kind of value "
                                     f"(expected {type(getattr(Settings(), key)).__name__})") from None
        s.source = str(path)
        s.base_dir = str(path.resolve().parent)
    for env, name in ENV_OVERRIDES.items():
        if environ.get(env):
            try:
                setattr(s, name, _coerce(name, environ[env]))
            except ValueError:
                raise ValueError(f"{env} = {environ[env]!r} isn't a valid {name}") from None
    return validate(s)
