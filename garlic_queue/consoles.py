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
from dataclasses import dataclass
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

from . import console_use, killswitch, logs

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
    if settings is None:
        return None
    folder = getattr(settings, "oracle_path", None)
    return folder if folder and (folder / CLIENT).is_file() else None


WORK_MARKS = (".ps3dev", ".runtime", ".xenondev")
WORK_NAME = "console-work"          # the shared console-work tree (also holds ps4/ from the PS4 builder)
WORK_LEAF = "console-oracle"        # this shared PS3/Xbox 360 builder's subfolder, next to ps4/
# Files XeLL Reloaded starts before xenon.elf; the first two rewrite the console's flash memory.
XELL_FIRST = ("updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux")


def usb_sticks(settings=None) -> list[tuple[str, str]]:
    """[(folder, about)] of mounted FAT32 USB sticks that pass the read-only safety checks."""
    folder = oracle_folder(settings)
    if folder is None:
        return []
    safety_py = folder / "x360_usb_safety.py"
    if not safety_py.is_file():
        return []
    import importlib.util
    spec = importlib.util.spec_from_file_location("x360_usb_safety_ro", safety_py)
    if spec is None or spec.loader is None:
        return []
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.list_usb_sticks() if hasattr(mod, "list_usb_sticks") else []


def _simple(path):
    """True when make and the console SDKs can work in this folder (no spaces or special characters)."""
    return bool(re.fullmatch(r"[A-Za-z0-9/._+@-]+", str(path)))


def _space_free_mirror():
    """The single, predictable space-free work tree used when the app's own folder can't be built in
    (for example when its path has a space). Always the same place, never scattered."""
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base).resolve() / "garlic-queue" / WORK_NAME / WORK_LEAF


def _legacy_work_dirs(settings):
    """The old default locations. Reused only when one already holds a toolchain, so upgrading an existing
    setup never re-downloads the console SDKs."""
    out = []
    try:
        out.append(Path(settings.data_path).resolve() / WORK_NAME)
    except (OSError, RuntimeError, TypeError):
        pass
    try:
        base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
        out.append(Path(base).resolve() / "garlic-queue" / WORK_NAME)
    except (OSError, RuntimeError):
        pass
    return out


def work_folder(settings):
    """Where console builds keep everything they make or download: toolchains, generated sources, the packages
    and the saved console settings. The suite's own console-oracle folder is only read, so garlic-queue can sit
    anywhere (a path with spaces, a read-only place) and a fresh copy needs no outside folder.

    The default is the app's OWN folder — APP/console-work/console-oracle, right next to the PS4 builder's
    APP/console-work/ps4 — so everything a build makes lives in one tree in the folder the app runs from. Only
    when that path can't be built in (a space in it, which the PS3/Xbox 360 SDK can't handle) does it fall back
    to one fixed space-free mirror. Order: oracle_work_dir; the oracle folder itself when already used for builds;
    an already-populated legacy work dir (so nothing re-downloads); APP/console-work/console-oracle; the mirror.
    None when there is no oracle at all."""
    code = oracle_folder(settings)
    if code is None:
        return None
    chosen = getattr(settings, "oracle_work_dir", "")
    if chosen:
        return Path(settings.resolved(chosen)).expanduser()
    code = code.resolve()
    if _simple(code) and any((code / mark).exists() for mark in WORK_MARKS):
        return code
    # Reuse an already-populated legacy work dir so an existing toolchain isn't downloaded again.
    for legacy in _legacy_work_dirs(settings):
        if _simple(legacy) and any((legacy / mark).exists() for mark in WORK_MARKS):
            return legacy
    # Default: the app's own folder (one tree next to ps4/), when its path is toolchain-safe.
    picks = []
    try:
        from . import config
        app = config.app_home()
        if app:
            picks.append(Path(app).resolve() / WORK_NAME / WORK_LEAF)
    except Exception:  # noqa: BLE001
        pass
    picks.append(_space_free_mirror())
    for pick in picks:
        if _simple(pick):
            return pick
    return picks[-1]


def config_folder(settings):
    """The folder holding the saved console settings (builder_config.json): the work folder, or the oracle folder
    when an older setup saved them there and the work folder has none yet."""
    code, work = oracle_folder(settings), work_folder(settings)
    if work is not None and not (work / BUILDER_CONFIG).is_file() and code is not None \
            and (code / BUILDER_CONFIG).is_file():
        return code
    return work if work is not None else code


def oracle_problem(settings):
    """A plain sentence on why the oracle can't be used, or None when it can."""
    if settings.oracle_path is None:
        return ("not found: this copy of garlic-queue has no console-oracle folder; set oracle_dir to the oracle's "
                "folder (the Consoles tab does it), see README section 9b")
    if not oracle_folder(settings):
        return f"oracle_dir doesn't point at the oracle's folder (no {CLIENT.as_posix()} there): {settings.oracle_path}"
    return None


def _builder_config(settings):
    folder = config_folder(settings)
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


def all_consoles(settings, environ=None):
    """Unlimited map of all configured consoles: legacy `ps3`/`x360` plus any `[consoles.<id>]` tables."""
    environ = os.environ if environ is None else environ
    saved = _builder_config(settings) if oracle_folder(settings) else {}
    out = {}
    for cid, entry in consoles(settings, environ).items():
        merged = dict(entry)
        merged.setdefault("id", cid)
        merged.setdefault("type", cid)
        merged.setdefault("label", entry.get("name", cid))
        merged.setdefault("enabled", True)
        out[cid] = merged
    extra = getattr(settings, "consoles", None) or {}
    if isinstance(extra, dict):
        for cid, tbl in extra.items():
            if not isinstance(tbl, dict):
                continue
            ctype = str(tbl.get("type") or cid).strip().lower()
            addr = str(tbl.get("url") or "").strip()
            key_env = str(tbl.get("api_key_env") or f"GARLIC_CONSOLE_{re.sub(r'[^A-Za-z0-9]', '_', str(cid)).upper()}_KEY")
            key_file = str(tbl.get("api_key_file") or "").strip()
            has_key = bool(environ.get(key_env)) or (bool(key_file) and Path(settings.resolved(key_file)).is_file())
            out[str(cid)] = {
                "id": str(cid),
                "which": ctype,
                "type": ctype,
                "name": str(tbl.get("label") or NAMES.get(ctype, str(cid))),
                "label": str(tbl.get("label") or str(cid)),
                "address": addr,
                "url": private_url(addr) if addr else None,
                "key_from": key_env if environ.get(key_env) else (key_file if has_key else None),
                "api_key_env": key_env,
                "api_key_file": key_file,
                "enabled": bool(tbl.get("enabled", True)),
                "ftp_user": str(tbl.get("ftp_user") or "anonymous"),
                "deploy_path": str(tbl.get("deploy_path") or ""),
                "usb_path": str(tbl.get("usb_path") or ""),
            }
    return out


@dataclass(frozen=True)
class ConsoleUnit:
    """Immutable OOP view of one configured console instance (supports multiple units of the same family)."""
    id: str
    family: str
    label: str
    url: str
    host: str
    port: int
    enabled: bool = True
    api_key_file: str = ""
    api_key_env: str = ""
    ftp_port: int = 21
    deploy_path: str = ""
    usb_path: str = ""


class ConsoleFleet:
    """OOP fleet registry for multiple consoles of the same or different families."""

    def __init__(self, settings, environ=None):
        self.settings = settings
        self.environ = environ
        self._raw = all_consoles(settings, environ)
        self._units: dict[str, ConsoleUnit] = {}
        for cid, info in self._raw.items():
            url = str(info.get("url") or "").strip()
            parts = urllib.parse.urlsplit(url) if url else None
            host = (parts.hostname or "") if parts else ""
            port = int(parts.port or 8080) if (parts and parts.port) else 8080
            fam = str(info.get("type") or cid).strip().lower()
            default_ftp = 2121 if fam == "ps4" else (5000 if fam == "switch" else 21)
            self._units[cid] = ConsoleUnit(
                id=cid,
                family=fam,
                label=str(info.get("label") or cid),
                url=url,
                host=host,
                port=port,
                enabled=bool(info.get("enabled", True)),
                api_key_file=str(info.get("api_key_file") or ""),
                api_key_env=str(info.get("api_key_env") or ""),
                ftp_port=int(info.get("ftp_port") or default_ftp),
                deploy_path=str(info.get("deploy_path") or ""),
                usb_path=str(info.get("usb_path") or ""),
            )

    def units(self, *, enabled_only: bool = False) -> list[ConsoleUnit]:
        items = list(self._units.values())
        return [u for u in items if u.enabled] if enabled_only else items

    def get(self, console_id: str) -> ConsoleUnit | None:
        return self._units.get(str(console_id or "").strip().lower())

    def by_family(self, family: str, *, enabled_only: bool = False) -> list[ConsoleUnit]:
        fam = str(family or "").strip().lower()
        return [u for u in self.units(enabled_only=enabled_only) if u.family == fam or u.id == fam]

    def resolve_key(self, console_id: str) -> str:
        u = self.get(console_id)
        env_map = os.environ if self.environ is None else self.environ
        if u is not None:
            if u.api_key_env and env_map.get(u.api_key_env):
                return env_map[u.api_key_env].strip()
            if u.api_key_file:
                try:
                    return Path(self.settings.resolved(u.api_key_file)).read_text(encoding="utf-8-sig").splitlines()[0].strip()
                except (OSError, IndexError):
                    pass
        keys_map = _keys(self.settings, self.environ)
        cid = str(console_id or "").strip().lower()
        fam = u.family if u is not None else cid
        return keys_map.get(cid) or keys_map.get(fam) or ""

    def pick_unit(
        self,
        target: str,
        *,
        busy: set[str] | frozenset[str] = frozenset(),
        killed: set[str] | frozenset[str] = frozenset(),
        exact_only: bool = False,
    ) -> str | None:
        """Pick an available concrete unit ID for `target` (exact unit ID or family like 'ps3'/'x360')."""
        t = str(target or "").strip().lower()
        if not t:
            return None
        blocked = set(busy) | set(killed)
        exact = self.get(t)
        if exact_only:
            if exact is not None:
                return exact.id if (exact.enabled and exact.id not in blocked) else None
            return t if t not in blocked else None
        family_units = self.by_family(t, enabled_only=True)
        if exact is not None and (t not in ("ps3", "x360", "ps4", "ps5", "ps2", "xbox", "switch", "wiiu") or len(family_units) <= 1):
            return exact.id if (exact.enabled and exact.id not in blocked) else None
        for u in family_units:
            if u.id not in blocked:
                return u.id
        if not family_units and t not in blocked:
            return t
        return None


def fleet(settings, environ=None) -> ConsoleFleet:
    """Return an OOP ConsoleFleet for `settings`."""
    return ConsoleFleet(settings, environ)


def detect_conflicts(settings, environ=None):
    """Detect IP:port, ID, or slot collisions across unlimited configured console oracles (zero silent overwrites)."""
    items = all_consoles(settings, environ)
    by_endpoint = {}
    conflicts = []
    for cid, info in items.items():
        if not info.get("enabled", True):
            continue
        url = info.get("url")
        if url:
            ep = url.rstrip("/").lower()
            if ep in by_endpoint:
                other = by_endpoint[ep]
                conflicts.append(
                    f"Console conflict: '{cid}' and '{other}' both point to {ep}; give each console its own IP or port."
                )
            else:
                by_endpoint[ep] = cid
    return conflicts


def _acquire_console_lock(settings, console_id, url=None):
    """Non-overlapping cross-process lock per console ID and endpoint (prevents two jobs colliding on 1 console)."""
    import hashlib as _hs
    slots_root = Path(settings.resolved(getattr(settings, "slots_dir", "")) or (Path(settings.data_path) / "slots"))
    slots_root.mkdir(parents=True, exist_ok=True)
    safe_cid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(console_id or "oracle"))
    lock_names = [f"console-{safe_cid}.lock"]
    if url:
        ep_hash = _hs.sha256(str(url).rstrip("/").lower().encode("utf-8")).hexdigest()[:12]
        lock_names.append(f"console-ep-{ep_hash}.lock")
    handles = []
    try:
        for name in lock_names:
            h = open(slots_root / name, "a+b")
            handles.append(h)
            if os.name == "nt":
                import msvcrt
                h.seek(0)
                msvcrt.locking(h.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(h.fileno(), fcntl.LOCK_EX)
        return handles
    except BaseException:
        for h in handles:
            try:
                h.close()
            except OSError:
                pass
        raise


def _release_console_lock(handles):
    for h in handles or ():
        try:
            if os.name == "nt":
                import msvcrt
                h.seek(0)
                msvcrt.locking(h.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(h.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                h.close()
            except OSError:
                pass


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
#   wrong-key  answered, refused the key     locked  refused too many wrong keys, waits a while
#   no-key     answered, but no key is known offline didn't answer
#   unset      no address yet                unused  not ticked on the Consoles tab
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
            sys.dont_write_bytecode = True  # leave no cache files in the oracle's folder
            sys.modules[name] = module  # its dataclasses look themselves up there while loading
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(name, None)
                raise
            finally:
                sys.dont_write_bytecode = writing
            module.table("ps3")  # the calls garlic-queue relies on must be there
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


def why_silent(host, port, port_open=None, check_webman=True):
    """Why a console with an address didn't answer its status check in time, from at most two plain connection
    tries (nothing is sent, so no key goes anywhere): "busy" when its oracle port still takes connections (the
    oracle serves one program at a time, e.g. a math feed, so it's on and fine), "app-closed" when that port is
    shut but the PS3's own web page answers (webMAN MOD on port 80: the console is on, the oracle app isn't
    open), else "offline". A loopback address (a USB-link bridge on this PC) is always "offline": the bridge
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
    if check_webman and port != 80 and port_open(str(address), 80):
        return "app-closed"
    return "offline"


def console_status(settings, which, environ=None, opener=None, timeout=3.5, port_open=None):
    """{"state": one of the words above, "model": the board it reports when online}. Sends the key only to a
    private-network address, with no proxy and no redirects. Supports both legacy `ps3`/`x360` and `[consoles.<id>]`."""
    try:
        cks = killswitch.console_status(settings, which)
        if cks["engaged"]:
            return {"state": "kill", "detail": cks["reason"] or f"{which.upper()} Killswitch ON"}
    except ValueError:
        if killswitch.is_engaged(settings):
            return {"state": "kill", "detail": killswitch.reason(settings) or "Master Killswitch ON"}
    all_found = all_consoles(settings, environ)
    found = all_found.get(which)
    if not found or not found.get("enabled", True):
        return {"state": "unused"} if found and not found.get("enabled", True) else {"state": "unset"}
    if not found["url"]:
        return {"state": "unset"}
    opener = opener or _OPENER.open
    ctype = found.get("type", which)
    keys_map = _keys(settings, environ)
    key = keys_map.get(which) or keys_map.get(ctype) or ""
    if not key and found.get("api_key_env"):
        key = (os.environ if environ is None else environ).get(found["api_key_env"], "")
    if not key and found.get("api_key_file"):
        try:
            key = Path(settings.resolved(found["api_key_file"])).read_text(encoding="utf-8-sig").splitlines()[0].strip()
        except (OSError, IndexError):
            key = ""
    try:
        if not key:
            with opener(urllib.request.Request(found["url"] + "/", method="GET"), timeout=timeout) as r:
                with killswitch.track_transfer(r, label=found["url"], kind="http", settings=settings, console_id=which):
                    r.read(256)
            return {"state": "no-key"}
        req = urllib.request.Request(found["url"] + "/api/status", headers={"X-API-Key": key}, method="GET")
        with opener(req, timeout=timeout) as r:
            with killswitch.track_transfer(r, label=found["url"] + "/api/status", kind="http", settings=settings, console_id=which):
                status = json.loads(r.read(64 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"state": {401: "wrong-key", 403: "wrong-key", 429: "locked"}.get(e.code, f"http-{e.code}")}
    except Exception:  # noqa: BLE001 - any other failure means "not answering right now": say why if we can
        parts = urllib.parse.urlsplit(found["url"])
        return {"state": why_silent(parts.hostname or "", parts.port or 80, port_open=port_open,
                                    check_webman=(ctype == "ps3"))}
    if not isinstance(status, dict):
        return {"state": "offline"}
    want = table_hash(settings, ctype)
    got = (status.get("oracle") or {}).get("hash") if isinstance(status.get("oracle"), dict) else None
    return {"state": "online" if want is None or got == want else "rebuild",
            "model": str(status.get("model") or status.get("board") or "")[:60]}


# Short words and a color level for each state: ok (green), warn (amber), bad (red), idle (grey).
LIGHT = {"online": ("ok", "online"), "rebuild": ("warn", "old app"), "wrong-key": ("warn", "wrong key"),
         "locked": ("warn", "locked out"), "no-key": ("warn", "no key"), "offline": ("bad", "offline"),
         "busy": ("ok", "online, busy with another program (it takes turns)"),
         "app-closed": ("bad", "on, but the oracle app isn't open"),
         "kill": ("bad", "stopped (Killswitch ON)"),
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
    """(argv, env) to run the oracle's client. `on` may be 'ps3', 'x360', 'both', or any concrete console_id
    from `[consoles.<id>]` (e.g. 'ps3_2', 'x360_2'). Keys go in env only."""
    folder = oracle_folder(settings)
    if not folder:
        raise ValueError(oracle_problem(settings))
    environ = dict(os.environ if environ is None else environ)
    fl = ConsoleFleet(settings, environ)
    found = consoles(settings, environ)
    args = list(args)
    if command not in ("rust", "c", "verify") and not any(a in ("--ps3", "--x360") for a in args):
        if on in (None, "", "auto"):
            on = "both" if command in ("selftest", "compare", "compare-all") else \
                 ("x360" if "x360" in found else "ps3")
        wanted = ["ps3", "x360"] if on == "both" else [str(on).strip().lower()]
        resolved_pairs: list[tuple[str, str, str]] = []  # (unit_id, family_flag, url)
        missing: list[str] = []
        for w in wanted:
            u = fl.get(w)
            if u is not None and u.url:
                flag = u.family if u.family in ("ps3", "x360") else w
                resolved_pairs.append((u.id, flag, u.url))
            elif w in found and found[w].get("url"):
                resolved_pairs.append((w, w, found[w]["url"]))
            else:
                missing.append(w)
        if command in ("compare", "compare-all") and missing:
            raise ValueError("comparing needs both consoles' addresses; missing: "
                             + ", ".join(NAMES.get(w, w) for w in missing))
        if not resolved_pairs or (on != "both" and missing):
            raise ValueError("no address for " + " or ".join(NAMES.get(w, w) for w in (missing or ["ps3"]))
                             + ": run the oracle builder, or set ps3_url / x360_url")
        for uid, flag, url in resolved_pairs:
            args += [f"--{flag}", url]
            if flag in KEY_ENV:
                ukey = fl.resolve_key(uid)
                if ukey:
                    environ[KEY_ENV[flag]] = ukey
    for which, key in _keys(settings, environ).items():
        if key and not environ.get(KEY_ENV[which]):
            environ[KEY_ENV[which]] = key
    return [sys.executable, "-I", str(folder / CLIENT), command, *args], environ


def run_client(settings, command, args=(), on=None, timeout=None, environ=None):
    """Runs the oracle's client and returns (exit code, output). Enforces Killswitch & per-console locks."""
    killswitch.assert_active(settings, f"run console oracle {command}")
    argv, env = client_command(settings, command, args, on, environ)
    fl = ConsoleFleet(settings, env)
    keys = [k for k in _keys(settings, env).values() if k]
    if on and on not in ("both", "auto", ""):
        uk = fl.resolve_key(str(on))
        if uk:
            keys.append(uk)
    for key in keys:
        logs.add_secret(key)
    log = logs.get("oracle")
    log.info(f"oracle client: {' '.join(argv[3:])}")  # the console addresses and options; keys are in env
    target_key = str(on).strip().lower() if on else ("x360" if "--x360" in argv else ("ps3" if "--ps3" in argv else "oracle"))
    if target_key == "both":
        for cid in ("ps3", "x360"):
            killswitch.assert_console_active(settings, cid, f"run console oracle {command}")
    elif target_key not in ("", "oracle", "auto"):
        killswitch.assert_console_active(settings, target_key, f"run console oracle {command}")
    u_target = fl.get(target_key)
    target_url = u_target.url if u_target is not None else (consoles(settings, env).get(target_key) or {}).get("url")
    locks = _acquire_console_lock(settings, target_key, target_url)
    started = time.monotonic()
    try:
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=str(oracle_folder(settings)),
                close_fds=True,
            )
            tag_cid = target_key if target_key not in ("", "oracle", "auto", "both") else ""
            with killswitch.track_transfer(
                proc, label=f"oracle:{command}", kind="subprocess", settings=settings, console_id=tag_cid
            ):
                out_s, err_s = proc.communicate(timeout=timeout or TIMEOUTS.get(command, 600))
            done = subprocess.CompletedProcess(argv, proc.returncode, out_s, err_s)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.communicate(timeout=2)
            except Exception:  # noqa: BLE001
                pass
            log.warning(f"oracle client {command}: stopped after {timeout or TIMEOUTS.get(command, 600)} s")
            console_use.record(settings.data_path, command, argv[4:], ok=False)
            return 124, f"the oracle's {command} took longer than {timeout or TIMEOUTS.get(command, 600)} s and was stopped"
        console_use.record(settings.data_path, command, argv[4:], ok=done.returncode == 0, table=ops_table(settings))
        output = _scrub((done.stdout + done.stderr).strip(), keys)
        log.info(f"oracle client {command}: exit code {done.returncode}, {time.monotonic() - started:.1f} s")
        (log.warning if done.returncode else log.debug)(f"oracle client {command} output:\n{output[-8000:]}")
        return done.returncode, output
    finally:
        _release_console_lock(locks)


# --------------------------------------------------------------------------- building and installing, in-window
# The oracle's own build engine (BuilderBackend in its ps3_oracle_core.py) does the real work: downloading its
# toolchains into its folder, building the console programs, sending the PS3 package through webMAN MOD, copying
# the 360 program to a USB stick. garlic-queue's Consoles tab drives it directly, so no second window or web page is
# needed. It runs on Linux (or WSL 2), like the oracle's tools.
CORE = "ps3_oracle_core.py"
SIMPLE_PATH = re.compile(r"[A-Za-z0-9/._+@-]+")  # what make and the console SDKs can handle (launch_common.sh)
SETTING_KEYS = ("ps3_ip", "port", "ftp_user", "ftp_pass", "x360_ip", "x360_port", "x360_usb", "use_ps3", "use_360", "x360_is_e")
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
    work = work_folder(settings)
    if not SIMPLE_PATH.fullmatch(str(work)):
        return (f"the console tools can't build in a folder whose path has spaces or special characters ({work}). "
                "Set oracle_work_dir in your settings to a simple folder, such as ~/garlic-queue-console-work")
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"the build folder can't be made ({work}): {e}. Set oracle_work_dir in your settings to a folder you own"
    if not os.access(work, os.W_OK):
        return f"the build folder can't be written to ({work}). Set oracle_work_dir in your settings to a folder you own"
    return None


def builder(settings):
    """The oracle's build engine for this folder (one per folder, kept for the life of the window)."""
    problem = builder_problem(settings)
    if problem:
        raise ValueError(problem)
    folder = oracle_folder(settings).resolve()
    work = work_folder(settings).resolve()
    cache_key = f"{folder}|{work}"
    if cache_key not in _BUILDERS:
        import importlib.util
        spec = importlib.util.spec_from_file_location(f"oracle_core_{len(_BUILDERS)}", folder / CORE)
        module = importlib.util.module_from_spec(spec)
        writing = sys.dont_write_bytecode
        sys.dont_write_bytecode = True  # leave no cache files in the oracle's folder
        added = str(folder) not in sys.path
        if added:
            sys.path.insert(0, str(folder))
        before = os.environ.get("GARLIC_CONSOLE_WORK_DIR")
        os.environ["GARLIC_CONSOLE_WORK_DIR"] = str(work)  # read once, as the engine loads
        if work != folder and not (work / BUILDER_CONFIG).is_file() and (folder / BUILDER_CONFIG).is_file():
            try:  # an older setup's saved console settings come along (the file stays private)
                data = (folder / BUILDER_CONFIG).read_bytes()
                fd = os.open(work / BUILDER_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
            except OSError:
                pass
        try:
            spec.loader.exec_module(module)
        finally:
            if before is None:
                os.environ.pop("GARLIC_CONSOLE_WORK_DIR", None)
            else:
                os.environ["GARLIC_CONSOLE_WORK_DIR"] = before
            if added:
                try:
                    sys.path.remove(str(folder))
                except ValueError:
                    pass
            sys.dont_write_bytecode = writing
        _BUILDERS[cache_key] = module.BuilderBackend()
    return _BUILDERS[cache_key]


def builder_saved(settings):
    """True once the oracle's settings were saved (by its builder or this window)."""
    folder = config_folder(settings)
    return bool(folder and (folder / BUILDER_CONFIG).is_file())


def secrets_in(cfg):
    """The values that must never be shown (keys, the webMAN password), for wiping them from output. They are also
    kept out of the logs."""
    found = [str(cfg.get(k, "")) for k in SECRET_KEYS if len(str(cfg.get(k, ""))) >= 4]
    for secret in found:
        logs.add_secret(secret)
    return found


def runtime_ready(settings):
    env = work_folder(settings) / ".runtime" / "env" / "bin"
    return (env / "make").is_file() and (env / "python").is_file()


def prepare_runtime(settings, log):
    """The oracle's portable runtime (Python, make and helpers, in its own .runtime folder; nothing system-wide),
    made by the oracle's own launch_common.sh, which first checks the folder (no spaces, a Linux drive, free
    space, not root). `log(line)` gets each line. Returns True when it is ready."""
    folder = oracle_folder(settings)
    work = work_folder(settings)
    if runtime_ready(settings):
        return True
    work.mkdir(parents=True, exist_ok=True)
    script = 'DIR="$1"; . "$2/launch_common.sh"; preflight; setup_runtime 0'
    log("Setting up the oracle's portable tools in its .runtime folder (first time only, a few minutes)...")
    proc = subprocess.Popen(["bash", "-c", script, "launch_common.sh", str(work), str(folder)], cwd=str(work),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    for line in proc.stdout:
        log(line.rstrip())
    proc.wait()
    ok = proc.returncode == 0 and runtime_ready(settings)
    log("[OK] portable tools ready." if ok else "[FAIL] the portable tools couldn't be set up (see above).")
    return ok


def preflight_x360_usb(usb_path, *, mod_state="stock_retail", board="auto"):
    """Fail-closed preflight check for Xbox 360 USB stick before any build/write."""
    try:
        from .builtin_modules import hv_exploit_guard_mod as _hvg
        res = _hvg.call(
            "x360_iptvhaxx_guard",
            {
                "mod_state": mod_state,
                "dashboard": "17559",
                "board": board,
                "usb_count": 1,
                "blitz_library_deleted": True,
                "rock_band_dlc_disconnected": True,
                "usb_dir": str(usb_path),
            },
        )
        if not res.get("ok"):
            reasons = "; ".join(f["message"] for f in res.get("findings", []) if f.get("severity") == "BLOCK")
            raise ValueError(reasons or "Xbox 360 USB preflight blocked")
        return res
    except ImportError:
        p = Path(str(usb_path)).expanduser()
        if not p.is_dir():
            raise ValueError(f"USB stick folder not found: {p}")
        return {"ok": True, "resolved_path": str(p.resolve())}
