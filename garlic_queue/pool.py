"""Several servers as one: every request goes to a server that is free right now (README section 9e).

The main server is the one in the settings (base_url and the rest); more come from [servers.NAME] tables. Each
server works on `slots` requests at once. A slot is a lock file in the pool's slots folder, so separate programs
sharing that folder (several queue runners, scripts calling garlic-queue) never send one server more than it takes,
and a program that crashes lets go of its slot at once (the operating system drops the lock).

For each request, in order (main first, then the extra servers in the settings file's order, unless an order is
given):
  - a server whose table names a key that isn't there yet (its api_key_file missing or empty) is "not paired":
    skipped, since it could only answer 401;
  - a server whose health_path doesn't answer (refused, timed out, still loading) is off: skipped, and asked again
    after a minute. The main server is never skipped this way unless it has a health_path of its own;
  - a server the question doesn't fit (its context window, its reply tokens and thinking tokens) is skipped;
  - the first of the rest with a free slot gets the request. When all are busy, the request waits for a slot, up to
    slot_wait_seconds, then gives up as "busy" (ServerUnavailable), which queues treat as "wait and try again";
  - a server that turns out to be off (connection refused, HTTP 503), says the question is too big, or doesn't
    answer within its timeout_seconds (a PC busy with its own use) is dropped for this request and the next one is
    tried; a timeout is passed on only when no other server could answer. Any other failure (a wrong key, a cut-off
    answer) is the request's own:
    it is passed on as it is, so a bad answer is never hidden by asking somewhere else.
The pool answers like a Client (chat, prompt_budget, context_tokens, s), so a queue doesn't know it's a pool.
"""
import datetime
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import crosscheck, logs, server_use
from .client import (Client, LLMError, NETWORK_ERRORS, NoAgreement, PromptTooLarge, ServerTimedOut, ServerUnavailable,
                     Unchecked, _OPENER)
from .config import server_settings

HEALTH_TIMEOUT = 3          # seconds: a server on the LAN answers /health at once when it's on
UP_FOR = 30                 # seconds a "the server is on" answer is believed
OFF_FOR = 60                # seconds a server found off is skipped before it is asked again
THERMAL_FOR = 15            # seconds a laptop's heat state is believed
THERMAL_STATES = ("full-speed", "fan-grace", "slowing", "stopped", "unthrottled")   # what the Windows suite writes
# A heat report that stopped changing is a leftover, e.g. the "stopped" a hard stop writes before a restart. The suite
# rewrites it every 2 s (laptop thread, 2026-12-08: "use a 30 s stale cutoff"), so one whose time is over 30 s old
# AND hasn't changed for 30 s on this PC's own clock is stale; 300 s by the clocks alone, in case the PCs' clocks
# differ (then a live report still changes, so it's never dropped for the difference alone).
THERMAL_STALE = 30
THERMAL_STALE_CLOCK = 300
POLL = 0.5                  # seconds between looks for a free slot


class _Slot:
    """One lock file. try_take() gives a _Held while one request is being answered, or None when it's taken."""

    def __init__(self, path):
        self.path = path

    def try_take(self):
        handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return None
        return _Held(handle)


class _Held:
    """A taken slot; its own open file, so threads of one program never let go of each other's slots."""

    def __init__(self, handle):
        self.handle = handle

    def release(self):
        if self.handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.handle.close()
            self.handle = None


class Member:
    """One server of the pool."""

    def __init__(self, name, settings, client, slots_dir, clock, needs_key=False):
        self.name, self.s, self.client, self.clock = name, settings, client, clock
        self.slots = [_Slot(slots_dir / f"{name}-{i}.lock") for i in range(settings.slots)]
        self._health_file = slots_dir / f"{name}.health"
        self._thermal_file = slots_dir / f"{name}.thermal"
        # Its table names a key (api_key_file or api_key_env) but the key isn't there yet: "not paired". It isn't
        # asked (it would only answer 401, which fails the question), just like a server that's off.
        self.needs_key = needs_key

    @property
    def unpaired(self):
        return self.needs_key and not self.s.api_key

    @property
    def title(self):
        """The name people see: [servers.NAME]'s NAME, or server_name for the main server ("Model" if unset)."""
        return self.name if self.name != "main" else (self.s.server_name or "Model")

    @property
    def label(self):
        """For messages and logs: the server's name and model, never its address or key."""
        return f"{self.title} ({self.s.model})" if self.s.model else self.title

    def busy(self):
        """True when every slot is taken right now (by this program or another sharing the slots folder)."""
        for slot in self.slots:
            held = slot.try_take()
            if held:
                held.release()
                return False
        return True

    def fits(self, messages, max_tokens, enable_thinking):
        try:
            self.client.check_size(messages, self.client.reply_tokens(max_tokens, enable_thinking))
            return True
        except PromptTooLarge:
            return False

    # --------------------------------------------------------------- health
    def _remembered(self):
        """(on, when) from the shared health file, so short-lived programs don't each ask again."""
        try:
            word, when = self._health_file.read_text(encoding="ascii").split()
            return word == "on", float(when)
        except (OSError, ValueError):
            return None, 0.0

    def remember(self, on):
        try:
            self._health_file.write_text(f"{'on' if on else 'off'} {time.time():.0f}\n", encoding="ascii")
        except OSError:
            pass

    def is_on(self, opener=None):
        """True unless the server's health_path says it's off. Never sends the key (health needs none)."""
        if not self.s.health_path:
            return True
        on, when = self._remembered()
        age = time.time() - when
        if on is not None and age < (UP_FOR if on else OFF_FOR):
            return on
        request = urllib.request.Request(self.s.server_root.rstrip("/") + self.s.health_path, method="GET")
        try:
            with (opener or _OPENER.open)(request, timeout=HEALTH_TIMEOUT) as r:
                on = 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            on = e.code == 404          # no health page at that path: the server is on, it just doesn't have one
        except (*NETWORK_ERRORS, ValueError):
            on = False
        self.remember(on)
        return on

    # -------------------------------------------------------------- thermal
    def thermal(self, opener=None):
        """A laptop's heat state from its thermal_path (the Windows suite's /thermal.json under -Lan), or None when it
        has none: {"temp_c", "pause_pct", "state" (THERMAL_STATES), "target_c", "stop_c", "governor"}. Asked with
        this server's own key, only at its own address, at most every THERMAL_FOR seconds (shared file)."""
        if not self.s.thermal_path:
            return None
        try:
            saved = json.loads(self._thermal_file.read_text(encoding="utf-8"))
            if time.time() - float(saved.get("_asked", 0)) < THERMAL_FOR:
                return saved.get("state") and saved or None
        except (OSError, ValueError, AttributeError):
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        headers = {"Accept": "application/json"}
        key = self.s.api_key
        if key:
            headers["Authorization"] = "Bearer " + key
        request = urllib.request.Request(self.s.server_root.rstrip("/") + self.s.thermal_path, headers=headers,
                                         method="GET")
        state, track = {}, {}
        try:
            with (opener or _OPENER.open)(request, timeout=HEALTH_TIMEOUT) as r:
                data = json.loads(r.read(65536).decode("utf-8", errors="replace"))
            if isinstance(data, dict) and str(data.get("state", "")) in THERMAL_STATES:
                updated = data.get("updated") if isinstance(data.get("updated"), str) else ""
                seen = float(saved.get("_seen", 0)) if updated and saved.get("_updated") == updated else time.time()
                track = {"_updated": updated, "_seen": seen}
                if not stale_report(updated, unchanged_for=time.time() - seen):
                    state = {"state": str(data["state"])}
                    for k in ("temp_c", "pause_pct", "target_c", "stop_c"):
                        if isinstance(data.get(k), (int, float)) and not isinstance(data.get(k), bool):
                            state[k] = float(data[k])
                    if str(data.get("governor", "")).lower() in ("on", "off"):
                        state["governor"] = str(data["governor"]).lower()
        except (urllib.error.HTTPError, *NETWORK_ERRORS, ValueError):
            state = {}
        try:
            self._thermal_file.write_text(json.dumps(dict(state, _asked=time.time(), **track)), encoding="utf-8")
        except OSError:
            pass
        return state or None

    def cooling(self, opener=None):
        """True when the laptop says it stopped to cool down: skipped like a server that's off."""
        t = self.thermal(opener)
        return bool(t) and t.get("state") == "stopped"

    # ---------------------------------------------------------------- slots
    def take_slot(self):
        for slot in self.slots:
            held = slot.try_take()
            if held:
                return held
        return None


def stale_report(updated, now=None, unchanged_for=None):
    """True when a heat report is a leftover: its "updated" time (ISO 8601, the Windows suite writes UTC with a Z) is
    over THERMAL_STALE seconds old and the same time has been seen for over THERMAL_STALE seconds here
    (`unchanged_for`), or it's over THERMAL_STALE_CLOCK old. On 2026-12-08 a laptop's hard stop left "stopped" in its
    report while its restarted server answered again, so the pool skipped it for good. A report without a time is
    believed (older suites); a time ahead of this PC's clock counts as fresh."""
    if not isinstance(updated, str) or not updated.strip():
        return False
    text = re.sub(r"(\.\d{6})\d+", r"\1", updated.strip()).replace("Z", "+00:00")   # 7-digit fractions -> 6
    try:
        when = datetime.datetime.fromisoformat(text)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    age = (now - when).total_seconds()
    if age <= THERMAL_STALE:
        return False
    return age > THERMAL_STALE_CLOCK or (unchanged_for is not None and unchanged_for > THERMAL_STALE)


def prefer_cooler(members, opener=None):
    """The same servers, with the ones that report their heat (laptops) put in order of how much they are holding
    back (pause_pct, lowest first) among the places they already have; the others keep their places. Laptop
    thread, 2026-12-08: prefer the server with the lower pause_pct."""
    heat = {id(m): m.thermal(opener) for m in members}
    places = [i for i, m in enumerate(members) if heat[id(m)]]
    # Laptop thread, 2026-12-08: "Send less work to a laptop with the governor off or unthrottled": asked after the
    # laptops whose governor is watching their heat.
    ordered = sorted((members[i] for i in places),
                     key=lambda m: (unguarded(heat[id(m)]), heat[id(m)].get("pause_pct", 0.0)))
    out = list(members)
    for i, m in zip(places, ordered):
        out[i] = m
    return out


def unguarded(t):
    """True when a laptop's heat governor is off (its report says governor off, or state unthrottled)."""
    return bool(t) and (t.get("state") == "unthrottled" or t.get("governor") == "off")


def thermal_words(t):
    """A laptop's heat in a few words, or "" when it doesn't report it."""
    if not t:
        return ""
    temp = f"{t['temp_c']:.0f} °C" if t.get("temp_c", -1) >= 0 else ""   # -1: not measured (written on a stop)
    if t["state"] == "stopped":
        return f"stopped to cool down{f' ({temp})' if temp else ''}; questions go to the others"
    if t["state"] == "slowing":
        pause = f", holding back {t['pause_pct']:.0f}%" if t.get("pause_pct") else ""
        return f"{temp} slowing to stay cool{pause}".strip()
    if t["state"] == "fan-grace":
        return f"{temp} warm, giving the fans time to catch up".strip()
    if unguarded(t):
        return f"{temp} heat governor off; asked after the others".strip()
    return f"{temp} full speed".strip()


class ServerPool:
    def __init__(self, settings, slots_dir=None, order=None, opener=None, clock=time.monotonic, sleep=time.sleep):
        self.s = settings
        self.sleep, self.clock, self._opener = sleep, clock, opener
        folder = Path(slots_dir or settings.resolved(settings.slots_dir) or Path(settings.data_path) / "slots")
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder          # the slot locks, and the servers' answer counts (server_use.py)
        members = [Member("main", settings, Client(settings, opener=opener), folder, clock)]
        for name in settings.servers:
            one = server_settings(settings, name)
            names_a_key = any(k in settings.servers[name] for k in ("api_key_file", "api_key_env"))
            members.append(Member(name, one, Client(one, opener=opener), folder, clock, needs_key=names_a_key))
        if order:
            by_name = {m.name: m for m in members}
            unknown = [n for n in order if n not in by_name]
            if unknown:
                raise ValueError(f"no server named {', '.join(unknown)}")
            members = [by_name[n] for n in order]
        self.members = members
        for m in members:             # each server's requests, for the window's Models tab (server_activity.py)
            m.client.activity = (folder, m.name)
        # Planned servers ([servers.NAME] with enabled = false): shown by status(), never asked.
        self.planned = [(name, (table.get("model") or "")) for name, table in
                        (getattr(settings, "planned_servers", None) or {}).items()]
        self._local = threading.local()

    # Client-like answers, from the first server (the one questions are sized for)
    @property
    def client(self):
        return self.members[0].client

    def context_tokens(self):
        return self.client.context_tokens()

    def prompt_budget(self, max_reply_tokens=None):
        return self.client.prompt_budget(max_reply_tokens)

    def check_size(self, messages, max_reply_tokens=None):
        return self.client.check_size(messages, max_reply_tokens)

    @property
    def total_slots(self):
        return sum(len(m.slots) for m in self.members)

    @property
    def last_server(self):
        """The member that answered this thread's last request (None before any)."""
        return getattr(self._local, "member", None)

    @property
    def last_check(self):
        """For the last request of this thread: "A and B agreed" when it was cross-checked, else None."""
        return getattr(self._local, "check", None)

    def status(self):
        """[(title, model, state)] for status screens, state "not paired", "off", "busy" or "ready"; asks each
        health_path (no key, at most every half minute) and looks at the slot locks (no network)."""
        out = []
        for m in self.members:
            state = ("not paired" if m.unpaired else "off" if not m.is_on(self._opener) else
                     "cooling" if m.cooling(self._opener) else "busy" if m.busy() else "ready")
            out.append((m.title, m.s.model, state))
        out += [(name, model, "not set up") for name, model in self.planned]
        return out

    # ----------------------------------------------------------------- chat
    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        log = logs.get("pool")
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        usable = [m for m in self.members if not m.unpaired]
        if not usable:
            raise ServerUnavailable("no server can be asked: " + ", ".join(m.label for m in self.members)
                                    + " (not paired: the key isn't there yet)", None)
        candidates = [m for m in usable if m.fits(messages, max_tokens, enable_thinking)]
        if not candidates:
            # Too big everywhere: the first server's own size check says by how much.
            self.client.check_size(messages, self.client.reply_tokens(max_tokens, enable_thinking))
            raise PromptTooLarge(0, 0)
        kw = dict(max_tokens=max_tokens, temperature=temperature, reasoning_effort=reasoning_effort,
                  enable_thinking=enable_thinking)
        self._local.check = None
        member, answer = self._first_answer(candidates, messages, kw)
        if member.s.cross_check:
            return self._cross_checked(member, answer, messages, kw)
        return answer

    def _first_answer(self, candidates, messages, kw):
        """(member, answer) from the first server in `candidates` that is on and free (the rules in the module
        docstring). A server on trial (cross_check) is asked for a FINAL: line, so its answer can be compared."""
        log = logs.get("pool")
        candidates = list(candidates)
        last_unavailable, too_large, timed_out = None, None, None
        deadline = self.clock() + self.s.slot_wait_seconds
        while candidates:
            on = prefer_cooler([m for m in candidates if m.is_on(self._opener) and not m.cooling(self._opener)],
                               self._opener)
            if not on:
                break
            for member in on:
                slot = member.take_slot()
                if slot is None:
                    continue
                try:
                    asked = crosscheck.with_final_hint(messages) if member.s.cross_check else messages
                    answer = member.client.chat(asked, **kw)
                    self._local.member = member
                    server_use.record(self.folder, member.name, True)
                    return member, answer
                except ServerUnavailable as e:
                    log.info(f"{member.label} unavailable ({e}); trying the next server")
                    if member.s.health_path:
                        member.remember(False)
                    last_unavailable = e
                except PromptTooLarge as e:
                    log.info(f"{member.label}: the question doesn't fit there; trying the next server")
                    too_large = e
                except ServerTimedOut as e:
                    log.info(f"{member.label} didn't answer in time ({e}); trying the next server")
                    server_use.record(self.folder, member.name, False)
                    timed_out = e
                except LLMError:
                    server_use.record(self.folder, member.name, False)   # the question's own failure: passed on
                    raise
                finally:
                    slot.release()
                candidates.remove(member)
                break               # the list changed: look again from the top (a server may have freed meanwhile)
            else:
                if self.clock() >= deadline:
                    raise ServerUnavailable(
                        f"every server is busy (waited {self.s.slot_wait_seconds} s for a free one)", 30)
                self.sleep(POLL)
        if last_unavailable is not None:
            raise last_unavailable
        if too_large is not None:
            raise too_large
        if timed_out is not None:
            raise timed_out
        raise ServerUnavailable("no server is on right now: " + ", ".join(m.label for m in self.members) + " (off)",
                                None)

    def _cross_checked(self, first, answer, messages, kw):
        """An answer from a server with cross_check, used only when two servers agree (crosscheck.py): the next free
        server answers too; if the two differ, a third one answers, and the answer two of the three share is used.
        No server is the decider. Raises NoAgreement when no two agree (or the two differ and no third can answer)
        and ServerUnavailable ("try again later") when no second server can answer at all."""
        log = logs.get("pool")
        hinted = crosscheck.with_final_hint(messages)
        others = [m for m in self.members if m is not first and not m.unpaired
                  and m.fits(hinted, kw.get("max_tokens"), kw.get("enable_thinking"))]
        try:
            second_member, second = self._first_answer(others, hinted, kw)
        except (ServerUnavailable, ServerTimedOut, PromptTooLarge) as e:
            crosscheck.record(self.folder, first.name, "unchecked")
            raise Unchecked(f"{first.label} answered, but no other server could check it ({e}); its answer "
                            "isn't used on its own", 60) from None
        if crosscheck.agree(_text(answer), _text(second)):
            for m in (first, second_member):
                crosscheck.record(self.folder, m.name, "agreed")
            log.info(f"{first.label}'s answer confirmed by {second_member.label}")
            self._local.member, self._local.check = first, f"{first.title} and {second_member.title} agreed"
            return answer
        rest = [m for m in others if m is not second_member]
        try:
            third_member, third = self._first_answer(rest, hinted, kw)
        except (ServerUnavailable, ServerTimedOut, PromptTooLarge) as e:
            for m in (first, second_member):
                crosscheck.record(self.folder, m.name, "disputed")
            raise NoAgreement(f"{first.label} and {second_member.label} gave different answers and no third server "
                              f"could answer ({e}); neither is used") from None
        with_first = crosscheck.agree(_text(answer), _text(third))
        with_second = not with_first and crosscheck.agree(_text(second), _text(third))
        if not (with_first or with_second):
            for m in (first, second_member, third_member):
                crosscheck.record(self.folder, m.name, "disputed")
            raise NoAgreement(f"{first.label}, {second_member.label} and {third_member.label} gave three different "
                              "answers; none is used")
        winner, loser = (first, second_member) if with_first else (second_member, first)
        for m in (winner, third_member):
            crosscheck.record(self.folder, m.name, "agreed")
        crosscheck.record(self.folder, loser.name, "overruled")
        log.info(f"{first.label} and {second_member.label} differ; {third_member.label} agrees with {winner.label}")
        self._local.member = winner
        self._local.check = f"{winner.title} and {third_member.title} agreed ({loser.title} differed)"
        return answer if with_first else second


def _text(reply):
    """The answer's text from a chat result ((text, seconds) from a Client)."""
    return reply[0] if isinstance(reply, tuple) else reply


def make_client(settings, **kwargs):
    """A plain Client for one server, a ServerPool when the settings name more ([servers.NAME])."""
    if settings.servers:
        return ServerPool(settings, **kwargs)
    client = Client(settings, opener=kwargs.get("opener"))
    client.activity = (activity_folder(settings, kwargs.get("slots_dir")), "main")
    return client


def activity_folder(settings, slots_dir=None):
    """The slots folder: where the slot locks, the answer counts and the servers' activity live."""
    return Path(slots_dir or settings.resolved(settings.slots_dir) or Path(settings.data_path) / "slots")
