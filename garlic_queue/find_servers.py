"""Find my model servers: the model servers on this PC's own home network (llama-server, the Windows suite in
windows-llm-server/, LM Studio, Ollama, Garlic LLM, ...), and whether a server in the settings has moved to a new
address (a laptop that got a new address from the router, for example).

How it stays safe, with the same rules as Find my consoles:
- It searches only this PC's own private networks, at most the 254 addresses around each of its own addresses.
  Container and virtual-machine bridges and VPN tunnels are skipped.
- Every address is first asked for its health or model list without any key. Only machines that answer like a
  model server are kept.
- A key from the settings is sent only to a machine found that way, only to ask whether it is that server
  (GET .../models), and only when that server isn't answering at its saved address. Keys are never printed.
- A planned server (enabled = false) whose key is already on this PC is paired the same way: the found server that
  accepts its key (and lists its model) is it, and saving writes its address and enabled = true. So setting up a
  second PC is: run its setup, copy its key here, press Find. Nobody types an address.
"""
import copy
import ipaddress
import json
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request


PORTS = (8080, 1234, 11434, 8000)    # llama-server and the Windows suite, LM Studio, Ollama, vLLM
CONNECT_SECONDS = 0.5                 # nothing listening: known in half a second
ANSWER_SECONDS = 4                    # a model server answers its health page at once, even while busy
RECHECK_SECONDS = 1                   # a saved server that misses one question is asked once more after this
# The PS3 / Xbox 360 instruction oracle answers every page but its start page with a key error, so without this
# check it looks like a model server that needs a key (owner 12-08: Find listed the PS3 as a "new model server").
ORACLE_TITLE = b"<title>Instruction oracle</title>"
WORKERS = 64
PRIVATE = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
NOT_HOME_IFACE = re.compile(r"(lo|docker|br-|virbr|veth|vnet|vmnet|vboxnet|cni|flannel|podman|lxc|lxd|tun|tap|wg|"
                            r"ppp|tailscale|zt|nordlynx|proton|ipsec|utun)", re.I)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No proxy (the search is for this network) and no redirects (a key must never follow one somewhere else).
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)


def is_home_address(host):
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(address in net for net in PRIVATE) and not address.is_loopback


def local_subnets():
    """This PC's own private networks, at most a /24 around each of its addresses (never the internet)."""
    addresses = set()
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=3).stdout
        for iface, address in re.findall(r"^\d+:\s+(\S+)\s+inet (\d+\.\d+\.\d+\.\d+)/\d+", out, re.M):
            if not NOT_HOME_IFACE.match(iface):
                addresses.add(address)
    except (OSError, subprocess.SubprocessError):
        pass
    if not addresses:   # Windows, macOS or no `ip` tool: ask which address a home-network packet would leave from
        for net in PRIVATE:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect((str(next(net.hosts())), 9))      # sends nothing: only picks the route
                    addresses.add(s.getsockname()[0])
            except OSError:
                pass
    nets = []
    for address in sorted(addresses):
        if is_home_address(address):
            net = ipaddress.IPv4Network(f"{address}/24", strict=False)
            if net not in nets:
                nets.append(net)
    return nets


def _get(url, key=None, timeout=ANSWER_SECONDS, opener=None):
    """(HTTP status, parsed JSON or None). A key goes only in the Authorization header."""
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with (opener or _OPENER.open)(request, timeout=timeout) as r:
            status, body = r.status, r.read(262144)
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read(65536) if e.fp else b""
    try:
        return status, json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return status, None


def _page(url, timeout=ANSWER_SECONDS, opener=None):
    """The first 64 KB of a page that answers 200 (no key sent), else b""."""
    request = urllib.request.Request(url, method="GET")
    try:
        with (opener or _OPENER.open)(request, timeout=timeout) as r:
            return r.read(65536) if r.status == 200 else b""
    except (OSError, ValueError):       # HTTPError is an OSError too
        return b""


def is_console_oracle(root, opener=None):
    """True for the instruction oracle on a PS3 or Xbox 360: its start page (no key needed) names it."""
    return ORACLE_TITLE in _page(root + "/", opener=opener)


def model_names(listing):
    """The model ids in an OpenAI-style (/v1/models) or Ollama (/api/tags) listing."""
    if not isinstance(listing, dict):
        return []
    items = listing.get("data") if isinstance(listing.get("data"), list) else listing.get("models")
    names = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if isinstance(name, str) and name and len(name) <= 200:
                names.append(name)
    return names


def ask_host(ip, port, opener=None):
    """What answers at ip:port, without any key: None when it isn't a model server, else a dict with "address",
    "state" (ready, loading or needs a key) and "models" (the ids it lists without a key, often none)."""
    root = f"http://{ip}:{port}"
    try:
        status, health = _get(root + "/health", opener=opener)
    except (OSError, ValueError):
        return None
    llama_like = isinstance(health, dict) and ("status" in health or "error" in health)
    state = None
    if llama_like and status == 200:
        state = "ready"
    elif llama_like and status == 503:
        state = "loading"
    try:
        status, listing = _get(root + "/v1/models", opener=opener)
    except (OSError, ValueError):
        status, listing = None, None
    models = model_names(listing) if status == 200 else []
    if status == 200 and isinstance(listing, dict) and isinstance(listing.get("data"), list):
        state = state or "ready"
    elif status in (401, 403) and isinstance(listing, dict) and "error" in listing:
        state = state or "needs a key"
    if state == "needs a key" and is_console_oracle(root, opener=opener):
        return None         # a console's instruction oracle (Find my consoles lists it), not a model server
    if state is None:       # Ollama answers its own listing, not /v1/models on older versions
        try:
            status, tags = _get(root + "/api/tags", opener=opener)
        except (OSError, ValueError):
            return None
        if status != 200 or not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
            return None
        state, models = "ready", model_names(tags)
    return {"address": root, "state": state, "models": models}


def answers_at(host, port, opener=None, tries=2):
    """Whether a saved server answers at its own address. Asked twice, a second apart: a laptop can miss one
    question (busy loading a model, waking up, Wi-Fi), and one miss used to show it as "not found"."""
    for attempt in range(tries):
        if attempt:
            time.sleep(RECHECK_SECONDS)
        if ask_host(host, port, opener=opener):
            return True
    return False


def scan(nets=None, ports=PORTS, opener=None, connect=None):
    """Every model server on the given networks (default: this PC's own), sorted by address."""
    nets = local_subnets() if nets is None else nets
    connect = connect or (lambda ip, port: socket.create_connection((ip, port), timeout=CONNECT_SECONDS).close())
    todo = iter([(str(host), port) for net in nets for host in net.hosts() for port in ports])
    lock, found = threading.Lock(), []

    def worker():
        while True:
            with lock:
                item = next(todo, None)
            if item is None:
                return
            ip, port = item
            try:
                connect(ip, port)
            except OSError:
                continue            # nothing listening there: the usual case
            hit = ask_host(ip, port, opener=opener)
            if hit:
                with lock:
                    found.append(hit)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(found, key=lambda h: tuple(int(x) for x in re.findall(r"\d+", h["address"])))


def host_port(base_url):
    """(host, port) of a server address, port 80/443 when none is written."""
    scheme, _, rest = base_url.partition("://")
    hostport = rest.split("/", 1)[0]
    host, _, port = hostport.rpartition(":") if ":" in hostport else (hostport, "", "")
    return host, int(port) if port.isdigit() else (443 if scheme == "https" else 80)


def moved_address(base_url, found_address):
    """base_url with its host and port replaced by found_address's (any path such as /v1 is kept)."""
    scheme, _, rest = base_url.partition("://")
    path = rest.split("/", 1)[1] if "/" in rest else ""
    return found_address + ("/" + path if path else "")


def set_up_servers(settings):
    """[(name, settings)] for the main server and every [servers.NAME] that has an address on the home network.
    The name of the main server is "main"."""
    from .config import server_settings
    out = []
    if settings.base_url and not settings.backend_kind:
        out.append(("main", settings))
    for name in getattr(settings, "servers", {}) or {}:
        try:
            one = server_settings(settings, name)
        except ValueError:
            continue
        if one.base_url and not one.backend_kind:
            out.append((name, one))
    return [(n, s) for n, s in out if is_home_address(host_port(s.base_url)[0])]


def planned_with_key(settings):
    """[(name, settings)] for each planned server ([servers.NAME] with enabled = false) whose key is on this PC: the
    ones Find can pair. Its base_url is its own when written, else a stand-in that only its path comes from."""
    out = []
    for name, table in (getattr(settings, "planned_servers", {}) or {}).items():
        if not (table.get("api_key_file") or table.get("api_key_env")):
            continue
        one = copy.copy(settings)
        one.servers, one.planned_servers = {}, {}
        one.api_key_env = table.get("api_key_env") or ("GARLIC_QUEUE_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper()
                                                       + "_KEY")
        one.api_key_file = table.get("api_key_file", "")
        one.model = table.get("model", "")
        one.base_url = table.get("base_url") or "http://0.0.0.0:8080"
        if one.api_key:
            out.append((name, one))
    return out


def answers_with_key(address, settings, opener=None, listed=None):
    """True when the server at address accepts this server's key and (when the settings name one) lists its model.
    `listed` (a list), when given, receives the models a server that accepted the key lists, so a wrong model name
    can be told apart from a wrong key."""
    there = _with_base(settings, moved_address(settings.base_url, address))
    try:
        status, listing = _get(there.models_url, key=settings.api_key, opener=opener)
    except (OSError, ValueError):
        return False
    if status != 200:
        return False
    names = model_names(listing)
    if listed is not None:
        listed[:] = names
    return not settings.model or not names or settings.model in names


def _with_base(settings, base_url):
    import copy
    one = copy.copy(settings)
    one.base_url = base_url
    return one


def match(settings, found, opener=None):
    """For each set-up server: ("here", address) when it answers at its saved address, ("moved", new base_url) when
    it answers with its own key at an address the search found, ("off", None) otherwise. Plus the found servers
    that aren't any set-up server ("new"). Keys go only to found servers, only for a server not at its address."""
    servers = set_up_servers(settings)
    saved = {}
    for name, one in servers:
        host, port = host_port(one.base_url)
        saved[name] = f"http://{host}:{port}"
    found_addresses = [h["address"] for h in found]
    claimed = set(saved.values()) & set(found_addresses)
    results = {}
    for name, one in servers:
        if saved[name] in found_addresses:
            results[name] = ("here", saved[name])
            continue
        host, port = host_port(one.base_url)
        if answers_at(host, port, opener=opener):   # outside the searched networks, on another port, or it missed
                                                     # the search's one question
            results[name] = ("here", saved[name])
            continue
        results[name] = ("off", None)
        if not one.api_key:
            continue                # no key, no way to tell which found server it is
        for hit in found:
            if hit["address"] in claimed:
                continue
            if hit["models"] and one.model and one.model not in hit["models"]:
                continue            # it lists its models without a key, and this one's model isn't among them
            if answers_with_key(hit["address"], one, opener=opener):
                results[name] = ("moved", moved_address(one.base_url, hit["address"]))
                claimed.add(hit["address"])
                break
    for name, one in planned_with_key(settings):     # pairing: a planned server whose key is here
        results[name] = ("not found", None)
        for hit in found:
            if hit["address"] in claimed:
                continue
            if hit["models"] and one.model and one.model not in hit["models"]:
                continue
            listed = []
            if answers_with_key(hit["address"], one, opener=opener, listed=listed):
                results[name] = ("paired", moved_address(one.base_url, hit["address"]))
                claimed.add(hit["address"])
                break
            if listed:          # the key works there, the model name doesn't: say so instead of "not found"
                results[name] = ("wrong model", f"{hit['address']} lists {', '.join(listed[:4])}, not {one.model}")
    new = [h for h in found if h["address"] not in claimed]
    return results, new


def find(settings, opener=None, nets=None, connect=None):
    """Search (the usual ports plus every set-up server's own) and match: (results, new) as match() gives them."""
    ports = sorted(set(PORTS) | {host_port(s.base_url)[1] for _, s in set_up_servers(settings)})
    return match(settings, scan(nets=nets, ports=ports, opener=opener, connect=connect), opener=opener)


def save_moved(settings, results, path):
    """Writes each moved server's new address into the settings file, and a paired planned server's address with
    enabled = true. Returns the names it changed."""
    from .config import set_value_in_file, set_server_value_in_file
    changed = []
    for name, (state, where) in results.items():
        if state not in ("moved", "paired"):
            continue
        if name == "main":
            set_value_in_file(path, "base_url", where)
        else:
            set_server_value_in_file(path, name, "base_url", where)
            if state == "paired":
                set_server_value_in_file(path, name, "enabled", True)
        changed.append(name)
    return changed


def report_lines(results, new, saved=True):
    """Plain lines for the window and the terminal. Never a key."""
    lines = []
    for name, (state, where) in results.items():
        title = "Main server" if name == "main" else f"Server {name}"
        if state == "here":
            lines.append(f"[OK] {title}: answering at its address ({where}).")
        elif state == "moved":
            lines.append(f"[OK] {title}: found at a new address, {where}. "
                         + ("The settings now use it." if saved else "Not saved (--no-save)."))
        elif state == "paired":
            lines.append(f"[OK] {title}: its key works on the server at {where}. "
                         + ("Saved and switched on (enabled = true)." if saved else "Not saved (--no-save)."))
        elif state == "wrong model":
            lines.append(f"[!!] {title}: its key works, but the server at {where}. Put the right name in its model "
                         "line in the settings, then run Find again.")
        elif state == "not found":
            lines.append(f"[--] {title}: planned, and its key is here, but no server on your network accepts it yet "
                         "(is that PC on, with START.bat running?).")
        else:
            lines.append(f"[--] {title}: not found on your network (off, asleep, or not running its server).")
    for hit in new:
        models = ", ".join(hit["models"][:4]) or "its models are listed only with its key"
        lines.append(f"[NEW] A model server at {hit['address']} ({hit['state']}; {models}). To use it, add it on the "
                     "Connect tab, or as a [servers.NAME] table (README section 9e).")
    if not results and not new:
        lines.append("[--] No model server answered on your network.")
    return lines
