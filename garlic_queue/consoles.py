"""Real PS3 and Xbox 360 consoles as instruction checkers, through the PS3 + Xbox 360 PowerPC Instruction Oracle.

The oracle is a separate program (its own folder, its own builder). It runs single PowerPC, FPU, AltiVec and
VMX128 instructions on the consoles and returns every register bit, so a decompilation, recompilation or emulator
can be checked against the hardware. garlic-queue doesn't copy it: set `oracle_dir` to its folder and this module
uses that folder's own client (`tools/oracle_client.py`), so both always match the oracle's instruction table.

Where things come from:
- Addresses: `ps3_url` / `x360_url` in the settings, else the ones saved in the oracle builder's
  `builder_config.json`.
- Keys: the PS3_API_KEY / X360_API_KEY environment variables (the oracle's own names), else the keys saved by
  the oracle's builder. Keys are only handed to the oracle's client in its environment: never on a command line,
  never printed, never written anywhere, and wiped from any output shown.
"""
import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import console_use, logs

CLIENT = Path("tools") / "oracle_client.py"
BUILDER_CONFIG = "builder_config.json"
KEY_ENV = {"ps3": "PS3_API_KEY", "x360": "X360_API_KEY"}
NAMES = {"ps3": "PlayStation 3", "x360": "Xbox 360"}

# Results that depend on the processor's mode (Power ISA Book I): in 32-bit mode CR0 compares the low word of the
# result and the carry comes out of bit 32; in 64-bit mode both use the whole register. The PS3 runs the oracle app in
# 64-bit mode and Xbox 360 games depend on the 32-bit-mode values, so for these the PS3 is not the reference
# (2026-12-08; the SDK changes built on the PS3's answers for them were withdrawn). The shifts' carry (sraw, srawi,
# srad) is the same in both modes.
MODE_DEPENDENT_CARRY = {"addc", "adde", "subfc", "subfe", "addic", "subfic", "addme", "addze", "subfme", "subfze"}


def mode_note(which, op_name):
    """A warning for a PS3 answer the Xbox 360's mode would give differently, or "". which: "ps3" or "x360"."""
    if which != "ps3" or not op_name or op_name.startswith(("v", "f")):
        return ""
    base = op_name[:-2] if op_name.endswith("o.") else op_name.rstrip(".")
    base = base[:-1] if base.endswith("o") and base[:-1] in MODE_DEPENDENT_CARRY else base
    parts = []
    if op_name.endswith("."):
        parts.append("CR0")
    if base in MODE_DEPENDENT_CARRY:
        parts.append("the carry (XER CA)")
    if not parts:
        return ""
    return (f"PS3 not authoritative for {' and '.join(parts)} of {op_name}: the PS3 runs in 64-bit mode, while Xbox "
            "360 games use 32-bit-mode CR0 and carry (from the low 32 bits). Check those on the Xbox 360 "
            "(--on x360); the other results are the same.")
_PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")]
# How long each kind of request may take, in seconds.
TIMEOUTS = {"selftest": 180, "exec": 60, "record": 900, "compare": 900, "compare-all": 1800, "sweep": 3600,
            "replay": 900}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect would resend the key to another host
        return None


# No proxy (it could be outside your network) and no redirects, as in the oracle's own client.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def oracle_folder(settings):
    """The oracle's folder if it is set and really is one, else None."""
    folder = settings.oracle_path
    return folder if folder and (folder / CLIENT).is_file() else None


def oracle_problem(settings):
    """A plain sentence on why the oracle can't be used, or None when it can."""
    if settings.oracle_path is None:
        return ("not found: this copy of garlic-queue has no console-oracle folder; set oracle_dir to the oracle's "
                "folder (the Consoles tab does it), see README section 9b")
    if not oracle_folder(settings):
        return f"oracle_dir doesn't point at the oracle's folder (no {CLIENT.as_posix()} there): {settings.oracle_path}"
    return None


def _builder_config(settings):
    folder = oracle_folder(settings)
    try:
        with open(folder / BUILDER_CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def private_url(url):
    """http://<private or loopback IPv4>[:port], tidied; None if it isn't one (the key never goes elsewhere)."""
    parts = urllib.parse.urlsplit(url.strip())
    try:
        addr = ipaddress.IPv4Address(parts.hostname or "")
    except ValueError:
        return None
    if parts.scheme != "http" or not any(addr in n for n in _PRIVATE) or parts.path not in ("", "/") \
            or parts.query or parts.username:
        return None
    return f"http://{parts.netloc}"


def consoles(settings, environ=None):
    """{"ps3": {...}, "x360": {...}} for each console with an address: name, url (or None if the address isn't a
    private-network one), whether a key is known, and where it comes from. The key itself stays in _keys()."""
    environ = os.environ if environ is None else environ
    saved = _builder_config(settings) if oracle_folder(settings) else {}
    out = {}
    for which, ip_key, port_key, key_key, setting in (("ps3", "ps3_ip", "port", "api_key", settings.ps3_url),
                                                      ("x360", "x360_ip", "x360_port", "x360_key", settings.x360_url)):
        if setting.strip():
            address = setting.strip()
        elif str(saved.get(ip_key, "")).strip():
            address = f"http://{str(saved[ip_key]).strip()}:{str(saved.get(port_key) or 8080).strip()}"
        else:
            continue
        if environ.get(KEY_ENV[which]):
            key_from = KEY_ENV[which]
        elif str(saved.get(key_key, "")).strip():
            key_from = "the oracle builder"
        else:
            key_from = None
        out[which] = {"which": which, "name": NAMES[which], "address": address, "url": private_url(address),
                      "key_from": key_from}
    return out


def _keys(settings, environ=None):
    """{which: key}. Only for handing to the oracle's client; never shown."""
    environ = os.environ if environ is None else environ
    saved = _builder_config(settings) if oracle_folder(settings) else {}
    return {which: environ.get(KEY_ENV[which]) or str(saved.get(field, "")).strip()
            for which, field in (("ps3", "api_key"), ("x360", "x360_key"))}


def _scrub(text, keys):
    for key in keys:
        if key and len(key) >= 4:
            text = text.replace(key, "***")
    return text


def probe(console, key="", opener=None, timeout=3):
    """One line on a console: reachable or not, and its board when the key works. Sends the key only to a
    private-network address that already answered as an oracle (its start page needs no key)."""
    opener = opener or _OPENER.open
    label = console["name"]
    if not console["url"]:
        return f"{label}: {console['address']} isn't a private-network address (http://192.168.x.x:port style); not used"
    try:
        with opener(urllib.request.Request(console["url"] + "/", method="GET"), timeout=timeout) as r:
            r.read(256)
    except Exception:  # noqa: BLE001 - any failure means "not reachable right now"
        return f"{label}: not reachable at {console['url']} (oracle app not running, console off, or wrong address)"
    if not key:
        return f"{label}: online at {console['url']}; no key ({KEY_ENV[console['which']]} or the builder's)"
    try:
        req = urllib.request.Request(console["url"] + "/api/status", headers={"X-API-Key": key}, method="GET")
        with opener(req, timeout=timeout) as r:
            status = json.loads(r.read(64 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        why = "the key is wrong" if e.code in (401, 403) else ("too many wrong keys, wait a bit" if e.code == 429
                                                              else f"HTTP {e.code}")
        return f"{label}: online at {console['url']}, but {why}"
    except Exception:  # noqa: BLE001
        return f"{label}: online at {console['url']}; status not readable"
    board = next((str(status[k])[:60] for k in ("board", "model", "cpu") if status.get(k)), "")
    return f"{label}: ready at {console['url']}" + (f" ({board})" if board else "")


# --------------------------------------------------------------------------- the online lights
# One word per console for the window's lights. The same states as the oracle builder's console_status, so the
# window shows the same thing whether or not the builder is loaded (on Windows and macOS it never is).
#   online     answered with the right key and runs this oracle's instruction table
#   rebuild    answered, but runs an older program: build and install again
#   wrong-key  answered, refused the key        locked   refused too many wrong keys, waits a while
#   no-key     answered, but no key is known    offline  didn't answer
#   unset      no address yet                   unused   not ticked on the Consoles tab
#   busy       didn't answer in time, but its oracle port takes connections: working for another program
#   app-closed the oracle port is shut, the console's own page (webMAN MOD) answers: on, oracle app not open
_TABLE_MODULES = {}


def ops_table(settings):
    """The oracle's instruction table module (its oracle/ops_table.py), or None when there isn't one this version can
    load. Loaded once per file version, and without leaving cache files in the oracle's folder."""
    folder = oracle_folder(settings)
    path = folder / "oracle" / "ops_table.py" if folder else None
    try:
        stamp = (str(path), path.stat().st_mtime_ns) if path else None
    except OSError:
        return None
    if stamp is None:
        return None
    if stamp not in _TABLE_MODULES:
        import importlib.util
        try:
            name = f"garlic_queue_oracle_ops_table_{len(_TABLE_MODULES)}"
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            writing = sys.dont_write_bytecode
            sys.dont_write_bytecode = True       # leave no cache files in the oracle's folder
            sys.modules[name] = module           # its dataclasses look themselves up there while loading
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(name, None)
                raise
            finally:
                sys.dont_write_bytecode = writing
            module.table("ps3")                  # the calls garlic-queue relies on must be there
            module.table_hash(module.table("ps3"))
            _TABLE_MODULES[stamp] = module
        except Exception:  # noqa: BLE001 - an oracle copy this version doesn't know
            _TABLE_MODULES[stamp] = None
    return _TABLE_MODULES[stamp]


def table_hash(settings, which):
    """The instruction-table identity the console's program must report (the oracle's oracle/ops_table.py), or None
    when it can't be worked out (then a console that answers counts as online)."""
    module = ops_table(settings)
    try:
        return module.table_hash(module.table(which)) if module else None
    except Exception:  # noqa: BLE001 - an oracle copy this version doesn't know: don't judge its table
        return None


def console_ident(settings, which, environ=None):
    """What a status check depends on: the address and a fingerprint of the key (never the key), or None when the
    console has no usable address. A refused key isn't sent again until this changes."""
    found = consoles(settings, environ).get(which)
    if not found or not found["url"]:
        return None
    key = _keys(settings, environ).get(which, "")
    return found["url"], hashlib.sha256(key.encode("utf-8")).hexdigest()[:12] if key else ""


def _port_open(host, port, timeout=1.5):
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def why_silent(host, port, port_open=None):
    """Why a console with an address didn't answer its status check in time, from at most two plain connection
    tries (nothing is sent, so no key goes anywhere): "busy" when its oracle port still takes connections (the
    oracle serves one program at a time, e.g. a math feed, so it's on and fine), "app-closed" when that port is
    shut but the console's own web page answers (webMAN MOD on port 80: the console is on, the oracle app isn't
    open), else "offline". Owner 12-08: "the app still isn't showing when the ps3 ... is connected": a busy PS3
    used to show as offline. A loopback address (a USB-link bridge on this PC) is always "offline": the bridge
    answering says nothing about the console behind it."""
    port_open = port_open or _port_open
    try:
        address, port = ipaddress.IPv4Address(str(host)), int(port)
    except ValueError:
        return "offline"
    if address.is_loopback or not address.is_private:
        return "offline"
    if port_open(str(address), port):
        return "busy"
    if port != 80 and port_open(str(address), 80):
        return "app-closed"
    return "offline"


def console_status(settings, which, environ=None, opener=None, timeout=2, port_open=None):
    """{"state": one of the words above, "model": the board it reports when online}. Sends the key only to a
    private-network address, with no proxy and no redirects."""
    found = consoles(settings, environ).get(which)
    if not found or not found["url"]:
        return {"state": "unset"}
    opener = opener or _OPENER.open
    key = _keys(settings, environ).get(which, "")
    try:
        if not key:
            with opener(urllib.request.Request(found["url"] + "/", method="GET"), timeout=timeout) as r:
                r.read(256)
            return {"state": "no-key"}
        req = urllib.request.Request(found["url"] + "/api/status", headers={"X-API-Key": key}, method="GET")
        with opener(req, timeout=timeout) as r:
            status = json.loads(r.read(64 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"state": {401: "wrong-key", 403: "wrong-key", 429: "locked"}.get(e.code, f"http-{e.code}")}
    except Exception:  # noqa: BLE001 - any other failure means "not answering right now": say why if we can
        parts = urllib.parse.urlsplit(found["url"])
        return {"state": why_silent(parts.hostname or "", parts.port or 80, port_open=port_open)}
    if not isinstance(status, dict):
        return {"state": "offline"}
    want = table_hash(settings, which)
    got = (status.get("oracle") or {}).get("hash") if isinstance(status.get("oracle"), dict) else None
    return {"state": "online" if want is None or got == want else "rebuild",
            "model": str(status.get("model") or status.get("board") or "")[:60]}


# Short words and a color level for each state: ok (green), warn (amber), bad (red), idle (grey).
LIGHT = {"online": ("ok", "online"), "rebuild": ("warn", "old app"), "wrong-key": ("warn", "wrong key"),
         "locked": ("warn", "locked out"), "no-key": ("warn", "no key"), "offline": ("bad", "offline"),
         "busy": ("ok", "online, busy with another program (it takes turns)"),
         "app-closed": ("bad", "on, but the oracle app isn't open"),
         "unset": ("idle", "not set up"), "unused": ("idle", "not used"), "checking": ("idle", "checking")}


def light(state):
    """(level, short words) for a state; an unexpected HTTP answer is a warning."""
    return LIGHT.get(state, ("warn", "error"))


def status_lines(settings, environ=None, opener=None):
    problem = oracle_problem(settings)
    if problem:
        return [f"Oracle: {problem}"]
    found = consoles(settings, environ)
    if not found:
        return ["Oracle: no console addresses yet. Open the builder, build and install the oracle app, then its "
                "addresses are picked up here (or type them in)."]
    keys = _keys(settings, environ)
    return [probe(c, keys.get(w, ""), opener) for w, c in found.items()]


def client_command(settings, command, args=(), on=None, environ=None):
    """(argv, env) to run the oracle's client. `on` is "ps3", "x360" or "both" (default: what the command needs).
    Console addresses are added unless args already name them. Keys go in env only."""
    folder = oracle_folder(settings)
    if not folder:
        raise ValueError(oracle_problem(settings))
    environ = dict(os.environ if environ is None else environ)
    found = consoles(settings, environ)
    args = list(args)
    if command not in ("rust", "c", "verify") and not any(a in ("--ps3", "--x360") for a in args):
        if on in (None, "", "auto"):
            on = "both" if command in ("selftest", "compare", "compare-all") else \
                ("x360" if "x360" in found else "ps3")
        wanted = ["ps3", "x360"] if on == "both" else [on]
        missing = [w for w in wanted if w not in found or not found[w]["url"]]
        if command in ("compare", "compare-all") and missing:
            raise ValueError("comparing needs both consoles' addresses; missing: "
                             + ", ".join(NAMES[w] for w in missing))
        wanted = [w for w in wanted if w not in missing] if on == "both" else wanted
        if not wanted or any(w in missing for w in wanted):
            raise ValueError("no address for " + " or ".join(NAMES[w] for w in (missing or ["ps3"]))
                             + ": run the oracle builder, or set ps3_url / x360_url")
        for w in wanted:
            args += [f"--{w}", found[w]["url"]]
    for which, key in _keys(settings, environ).items():
        if key and not environ.get(KEY_ENV[which]):
            environ[KEY_ENV[which]] = key
    return [sys.executable, "-I", str(folder / CLIENT), command, *args], environ


def run_client(settings, command, args=(), on=None, timeout=None, environ=None):
    """Runs the oracle's client and returns (exit code, output). Output has any key wiped out."""
    argv, env = client_command(settings, command, args, on, environ)
    keys = [k for k in _keys(settings, env).values() if k]
    for key in keys:
        logs.add_secret(key)
    log = logs.get("oracle")
    log.info(f"oracle client: {' '.join(argv[3:])}")       # the console addresses and options; keys are in env
    started = time.monotonic()
    try:
        done = subprocess.run(argv, capture_output=True, text=True, env=env, cwd=str(oracle_folder(settings)),
                              timeout=timeout or TIMEOUTS.get(command, 600))
    except subprocess.TimeoutExpired:
        log.warning(f"oracle client {command}: stopped after {timeout or TIMEOUTS.get(command, 600)} s")
        console_use.record(settings.data_path, command, argv[4:], ok=False)
        return 124, f"the oracle's {command} took longer than {timeout or TIMEOUTS.get(command, 600)} s and was stopped"
    # The use counts (console_use.json in the data folder): numbers and dates only, never an address or key.
    console_use.record(settings.data_path, command, argv[4:], ok=done.returncode == 0, table=ops_table(settings))
    output = _scrub((done.stdout + done.stderr).strip(), keys)
    log.info(f"oracle client {command}: exit code {done.returncode}, {time.monotonic() - started:.1f} s")
    (log.warning if done.returncode else log.debug)(f"oracle client {command} output:\n{output[-8000:]}")
    return done.returncode, output


# --------------------------------------------------------------------------- building and installing, in-window
# The oracle's own build engine (BuilderBackend in its ps3_oracle_core.py) does the real work: downloading its
# toolchains into its folder, building the console programs, sending the PS3 package through webMAN MOD, copying
# the 360 program to a USB stick. garlic-queue's Consoles tab drives it directly, so no second window or web page is
# needed. It runs on Linux (or WSL 2), like the oracle's tools.
CORE = "ps3_oracle_core.py"
SIMPLE_PATH = re.compile(r"[A-Za-z0-9/._+@-]+")    # what make and the console SDKs can handle (launch_common.sh)
SETTING_KEYS = ("ps3_ip", "port", "ftp_user", "ftp_pass", "x360_ip", "x360_port", "x360_usb", "use_ps3", "use_360")
SECRET_KEYS = ("api_key", "x360_key", "ftp_pass")
_BUILDERS = {}


def builder_problem(settings):
    """Why the build steps can't run here, or None."""
    problem = oracle_problem(settings)
    if problem:
        return problem
    if not sys.platform.startswith("linux"):
        return ("building and installing the console programs needs Linux, or WSL 2 with Ubuntu on Windows (the "
                "consoles' tools are Linux programs). Testing works everywhere.")
    folder = oracle_folder(settings)
    if not (folder / CORE).is_file():
        return f"the oracle folder has no {CORE}: get a complete copy of the oracle"
    if not SIMPLE_PATH.fullmatch(str(folder.resolve())):
        return (f"the console tools can't build in a folder whose path has spaces or special characters ({folder}). "
                "Move the garlic-queue folder somewhere simple, such as ~/garlic-queue, and open it from there")
    return None


def builder(settings):
    """The oracle's build engine for this folder (one per folder, kept for the life of the window)."""
    problem = builder_problem(settings)
    if problem:
        raise ValueError(problem)
    folder = oracle_folder(settings).resolve()
    if str(folder) not in _BUILDERS:
        import importlib.util
        spec = importlib.util.spec_from_file_location(f"oracle_core_{len(_BUILDERS)}", folder / CORE)
        module = importlib.util.module_from_spec(spec)
        writing = sys.dont_write_bytecode
        sys.dont_write_bytecode = True           # leave no cache files in the oracle's folder
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = writing
        _BUILDERS[str(folder)] = module.BuilderBackend()
    return _BUILDERS[str(folder)]


def builder_saved(settings):
    """True once the oracle's settings were saved (by its builder or this window)."""
    folder = oracle_folder(settings)
    return bool(folder and (folder / BUILDER_CONFIG).is_file())


def secrets_in(cfg):
    """The values that must never be shown (keys, the webMAN password), for wiping them from output. They are also
    kept out of the logs."""
    found = [str(cfg.get(k, "")) for k in SECRET_KEYS if len(str(cfg.get(k, ""))) >= 4]
    for secret in found:
        logs.add_secret(secret)
    return found


def runtime_ready(settings):
    env = oracle_folder(settings) / ".runtime" / "env" / "bin"
    return (env / "make").is_file() and (env / "python").is_file()


def prepare_runtime(settings, log):
    """The oracle's portable runtime (Python, make and helpers, in its own .runtime folder; nothing system-wide),
    made by the oracle's own launch_common.sh, which first checks the folder (no spaces, a Linux drive, free
    space, not root). `log(line)` gets each line. Returns True when it is ready."""
    folder = oracle_folder(settings)
    if runtime_ready(settings):
        return True
    script = 'DIR="$1"; . "$DIR/launch_common.sh"; preflight; setup_runtime 0'
    log("Setting up the oracle's portable tools in its .runtime folder (first time only, a few minutes)...")
    proc = subprocess.Popen(["bash", "-c", script, "launch_common.sh", str(folder)], cwd=str(folder),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    for line in proc.stdout:
        log(line.rstrip())
    proc.wait()
    ok = proc.returncode == 0 and runtime_ready(settings)
    log("[OK] portable tools ready." if ok else "[FAIL] the portable tools couldn't be set up (see above).")
    return ok
