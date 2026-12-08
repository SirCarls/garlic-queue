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
from dataclasses import dataclass, field, fields
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - older Python
    tomllib = None


BUNDLED_ORACLE = "console-oracle"   # the PS3 / Xbox 360 instruction oracle that comes with garlic-queue


@dataclass
class Settings:
    # Server
    base_url: str = "http://localhost:8080"     # OpenAI-compatible root; see api_root for what is appended
    model: str = ""                             # empty: let the server use its loaded model
    api_key_env: str = "GARLIC_QUEUE_API_KEY"   # name of the env var holding the key (may be unset)
    timeout_seconds: int = 300
    temperature: float = 0.2
    max_reply_tokens: int = 1500
    strip_thinking: bool = True                 # remove <think>...</think> blocks from answers
    reasoning_effort: str = ""                  # empty: don't send; else none/minimal/low/medium/high (thinking models)

    # Prompt-size guard
    context_tokens: int = 0                     # 0: ask the server (/props, /v1/models); fallback below
    fallback_context_tokens: int = 4096
    chars_per_token: float = 3.5                # rough estimate used for the guard
    safety_margin_tokens: int = 256             # kept free so the server never refuses a borderline prompt
    max_input_chars: int = 0                    # 0: no extra limit; otherwise anything longer is "too large"

    # Storage
    data_dir: str = ""                          # empty: the per-user data folder (see default_data_path)
    pause_seconds: float = 5.0                  # pause between queue requests
    max_failures: int = 3                       # per job, then it is marked failed

    # Optional offline wiki
    wiki_zim: str = ""                          # path to a .zim file; empty disables the plugin
    wiki_max_chars: int = 4000
    wiki_rounds: int = 3

    # Logs (data folder/logs): "" or "info" for the usual detail, "debug" for everything (also printed on screen)
    log_level: str = ""

    # Optional: the PS3 / Xbox 360 instruction oracle (real consoles answer single PowerPC instructions)
    oracle_dir: str = ""                        # its folder (with tools/oracle_client.py); empty: the bundled one
    ps3_url: str = ""                           # empty: the address saved in the oracle's builder
    x360_url: str = ""

    source: str = field(default="defaults", repr=False)
    base_dir: str = field(default="", repr=False)   # the settings file's folder: relative paths count from here
    warnings: list = field(default_factory=list, repr=False)

    @property
    def api_key(self):
        return os.environ.get(self.api_key_env) or None

    def _resolve(self, value):
        path = Path(value).expanduser()
        return path if path.is_absolute() or not self.base_dir else Path(self.base_dir) / path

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

    @property
    def wiki_path(self):
        return str(self._resolve(self.wiki_zim)) if self.wiki_zim else ""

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


# One path segment that names an API version: v1, v1beta, v2alpha1 and so on.
API_VERSION_SEGMENT = re.compile(r"v\d+[a-z0-9]*", re.IGNORECASE)


# Allowed range for every number setting: (lowest, highest, what happens outside it). Checked on every load, so a
# typo like timeout_seconds = 30000 is caught at once instead of hours later. Documented in docs/LIMITS.md.
LIMITS = {
    "timeout_seconds": (5, 3600, "seconds to wait for one answer"),
    "temperature": (0.0, 2.0, "0 = most predictable; above 1 the answers get erratic"),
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
}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def looks_like_a_key(name):
    """Variable names are normally words in capitals (MY_API_KEY). Long, mixed-case strings with digits are keys."""
    if name.isupper() or name.islower() and "_" in name:
        return len(name) > 64
    return any(c.isdigit() for c in name) and any(c.islower() for c in name) and len(name) >= 16


# Values of the OpenAI-style "reasoning_effort" field. "" means the field isn't sent at all, so servers that don't
# know it are never confused by it. docs/LOCAL-LLMS.md "Thinking models" says which servers honor which values.
REASONING_EFFORTS = ("", "none", "minimal", "low", "medium", "high")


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
        # user:password@host: the address is shown in messages, so a secret in it would be printed. Never repeat it.
        problems.append("base_url must not contain a user name or password (user:password@host). Put the key in "
                        "the environment variable named by api_key_env instead, and consider that password exposed "
                        "if you shared the settings file")
    elif any(c in s.base_url for c in "?# "):
        problems.append(f"base_url = {s.base_url!r} must be a plain address: no spaces, '?' or '#' parts")
    if not ENV_NAME.fullmatch(s.api_key_env) or looks_like_a_key(s.api_key_env):
        # Never repeat the value: if it's wrong, it is most likely the key itself pasted in the wrong place.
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
    ctx = s.context_tokens or s.fallback_context_tokens
    if s.max_reply_tokens + s.safety_margin_tokens >= ctx:
        problems.append(f"max_reply_tokens ({s.max_reply_tokens}) + safety_margin_tokens ({s.safety_margin_tokens}) "
                        f"leave no room for the question in a {ctx}-token context window; lower them")
    if problems:
        raise ValueError("setting out of range:\n  " + "\n  ".join(problems))
    return s


# Environment variables that override a setting, and the setting they set.
ENV_OVERRIDES = {
    "GARLIC_QUEUE_BASE_URL": "base_url",
    "GARLIC_QUEUE_MODEL": "model",
    "GARLIC_QUEUE_CONTEXT_TOKENS": "context_tokens",
    "GARLIC_QUEUE_DATA_DIR": "data_dir",
    "GARLIC_QUEUE_TIMEOUT": "timeout_seconds",
    "GARLIC_QUEUE_WIKI_ZIM": "wiki_zim",
}


def app_home():
    """The portable folder, or None when garlic-queue is installed (then per-user folders are used).

    Portable: $GARLIC_QUEUE_HOME if set, else the unzipped garlic-queue folder this code runs from (it has
    pyproject.toml next to the garlic_queue package; a pip-installed copy doesn't)."""
    if os.environ.get("GARLIC_QUEUE_HOME"):
        return Path(os.environ["GARLIC_QUEUE_HOME"]).expanduser()
    root = Path(__file__).resolve().parent.parent
    if (root / "pyproject.toml").is_file() and (root / "garlic_queue").is_dir():
        return root
    return None


def default_data_path():
    """Same folder whichever folder you run commands from: <portable folder>/data, else the per-user data folder."""
    home = app_home()
    if home:
        return home / "data"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "garlic-queue"
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base) / "garlic-queue"


def user_config_path():
    """Where the settings file is made: <portable folder>/settings.toml, else the per-user config folder."""
    home = app_home()
    if home:
        return home / "settings.toml"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "garlic-queue" / "config.toml"
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base) / "garlic-queue" / "config.toml"


def find_config(explicit=None):
    candidates = [explicit, os.environ.get("GARLIC_QUEUE_CONFIG"), "garlic-queue.toml", user_config_path()]
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            return Path(c).expanduser()
    if explicit:
        raise FileNotFoundError(f"config file not found: {explicit}")
    return None


def toml_string(text):
    """A TOML string for any text: a literal '...' string (backslashes kept as typed, so Windows paths just work)
    unless the text contains a single quote, then an escaped "..." string."""
    if "'" not in text and "\n" not in text:
        return "'" + text + "'"
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return toml_string(str(value))


def set_value_in_file(path, key, value):
    """Sets `key = value` in a TOML settings file, keeping everything else. Creates the file if needed."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    new = f"{key} = {toml_value(value)}"
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            lines[i] = new
            break
    else:
        lines += ["", "[wiki]" if key.startswith("wiki_") and "[wiki]" not in lines else "", new]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(l for l in lines) + "\n", encoding="utf-8")
    return path


def _coerce(name, value):
    kind = {f.name: f.type for f in fields(Settings)}[name]
    kind = kind if isinstance(kind, type) else {"int": int, "float": float, "bool": bool, "str": str}[kind]
    if kind is bool and isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return kind(value)


def load(explicit=None, environ=None):
    environ = os.environ if environ is None else environ
    s = Settings()
    path = find_config(explicit)
    if path:
        if tomllib is None:
            raise RuntimeError("reading a TOML config needs Python 3.11 or newer")
        # utf-8-sig: Notepad on older Windows starts files with an invisible marker that TOML doesn't allow.
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path} can't be read: {e}. Text values need quotes, for example "
                             "base_url = \"http://localhost:8080\"") from None
        # Accept both a flat file and the sectioned layout of config.example.toml.
        # A setting given twice (say a pasted line above [server] and the original inside it) is an error: one
        # of the two would be ignored without a word, and the user can't tell which.
        flat, where = {}, {}
        for key, value in data.items():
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
            if key in known:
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
