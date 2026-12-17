"""Several servers as one: every request goes to the highest-priority server that is free right now."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.request

from . import crosscheck, killswitch, logs, server_use
from .client import (
    Client,
    KillswitchError,
    LLMError,
    NETWORK_ERRORS,
    NoAgreement,
    PromptTooLarge,
    ServerTimedOut,
    ServerUnavailable,
    Unchecked,
    _default_open,
    ask_glk1_endpoint,
    is_glk1_url,
)
from .config import server_settings

HEALTH_TIMEOUT = 3
UP_FOR = 30
OFF_FOR = 60
THERMAL_FOR = 15
THERMAL_STATES = ("full-speed", "fan-grace", "slowing", "stopped", "unthrottled")
THERMAL_STALE = 30
THERMAL_STALE_CLOCK = 300
POLL_MIN = 0.1
POLL = 0.5


def _replace_atomic(tmp, target) -> None:
    for attempt in range(25):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == 24:
                raise
            time.sleep(0.04)


class _Slot:
    def __init__(self, path) -> None:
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
    def __init__(self, handle) -> None:
        self.handle = handle

    def release(self) -> None:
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
    def __init__(self, name, settings, client, slots_dir, clock, needs_key=False) -> None:
        self.name, self.s, self.client, self.clock = name, settings, client, clock
        self.slots = [_Slot(slots_dir / f"{name}-{i}.lock") for i in range(settings.slots)]
        self._health_file = slots_dir / f"{name}.health"
        self._thermal_file = slots_dir / f"{name}.thermal"
        self.needs_key = needs_key

    @property
    def unpaired(self) -> bool:
        return self.needs_key and not self.s.api_key

    @property
    def title(self) -> str:
        return (self.s.server_name or self.name) if self.name != "main" else (self.s.server_name or "Model")

    @property
    def label(self) -> str:
        return f"{self.title} ({self.s.model})" if self.s.model else self.title

    def busy(self) -> bool:
        for slot in self.slots:
            held = slot.try_take()
            if held:
                held.release()
                return False
        return True

    def fits(self, messages, max_tokens, enable_thinking, reasoning_effort=None) -> bool:
        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking
        if enable_thinking is None and reasoning_effort and self.s.enable_thinking:
            switch = "off" if reasoning_effort == "none" else "on"
        payload = crosscheck.with_final_hint(messages) if self.s.cross_check else messages
        try:
            self.client.check_size(payload, self.client.reply_tokens(max_tokens, switch))
            return True
        except PromptTooLarge:
            return False

    def _remembered(self):
        try:
            word, when = self._health_file.read_text(encoding="ascii").split()
            return word == "on", float(when)
        except (OSError, ValueError):
            return None, 0.0

    def remember(self, on: bool) -> None:
        try:
            tmp = self._health_file.with_name(f".{self._health_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(f"{'on' if on else 'off'} {time.time():.0f}\n", encoding="ascii")
            _replace_atomic(tmp, self._health_file)
        except OSError:
            pass

    def is_on(self, opener=None) -> bool:
        from . import killswitch
        if killswitch.is_engaged(self.s):
            return False
        root = self.s.server_root.rstrip("/")
        if is_glk1_url(root):
            on, when = self._remembered()
            age = time.time() - when
            if on is not None and age < (UP_FOR if on else OFF_FOR):
                return on
            try:
                res = ask_glk1_endpoint(root, {"op": "health"}, api_key=self.s.api_key, timeout=HEALTH_TIMEOUT)
                on = bool(isinstance(res, dict) and res.get("ok"))
            except Exception:  # noqa: BLE001
                on = False
            self.remember(on)
            return on

        if not self.s.health_path:
            return True
        on, when = self._remembered()
        age = time.time() - when
        if on is not None and age < (UP_FOR if on else OFF_FOR):
            return on
        request = urllib.request.Request(root + self.s.health_path, method="GET")
        try:
            with (opener or _default_open)(request, timeout=HEALTH_TIMEOUT) as r:
                on = 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            on = e.code == 404
        except (*NETWORK_ERRORS, ValueError):
            on = False
        self.remember(on)
        return on

    def thermal(self, opener=None):
        from . import killswitch
        if killswitch.is_engaged(self.s):
            return None
        if not self.s.thermal_path:
            return None
        try:
            saved = json.loads(self._thermal_file.read_text(encoding="utf-8"))
            if time.time() - float(saved.get("_asked", 0)) < THERMAL_FOR:
                return saved.get("state") and saved or None
        except (OSError, ValueError, AttributeError):
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        root = self.s.server_root.rstrip("/")
        state, track = {}, {}
        try:
            if is_glk1_url(root):
                data = ask_glk1_endpoint(root, {"op": "thermal"}, api_key=self.s.api_key, timeout=HEALTH_TIMEOUT)
            else:
                headers = {"Accept": "application/json"}
                key = self.s.api_key
                if key:
                    headers["Authorization"] = "Bearer " + key
                request = urllib.request.Request(root + self.s.thermal_path, headers=headers, method="GET")
                with (opener or _default_open)(request, timeout=HEALTH_TIMEOUT) as r:
                    data = json.loads(r.read(65536).decode("utf-8", errors="replace"))
            if isinstance(data, dict) and str(data.get("state", "")) in THERMAL_STATES:
                updated = data.get("updated") if isinstance(data.get("updated"), str) else ""
                seen = float(saved.get("_seen", 0)) if updated and saved.get("_updated") == updated else time.time()
                track = {"_updated": updated, "_seen": seen}
                if not stale_report(updated, unchanged_for=time.time() - seen):
                    state = {"state": str(data["state"])}
                    for k in ("temp_c", "pause_pct", "target_c", "stop_c", "ram_free_mb", "ram_total_mb"):
                        if isinstance(data.get(k), (int, float)) and not isinstance(data.get(k), bool):
                            state[k] = float(data[k])
                    if "ram_low" in data:
                        state["ram_low"] = bool(data["ram_low"])
                    if str(data.get("governor", "")).lower() in ("on", "off"):
                        state["governor"] = str(data["governor"]).lower()
        except Exception:  # noqa: BLE001
            state = {}
        try:
            tmp = self._thermal_file.with_name(f".{self._thermal_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(dict(state, _asked=time.time(), **track)), encoding="utf-8")
            _replace_atomic(tmp, self._thermal_file)
        except OSError:
            pass
        return state or None

    def cooling(self, opener=None) -> bool:
        t = self.thermal(opener)
        if not t:
            return False
        return t.get("state") == "stopped" or bool(t.get("ram_low"))

    def take_slot(self):
        for slot in self.slots:
            held = slot.try_take()
            if held:
                return held
        return None


def stale_report(updated, now=None, unchanged_for=None) -> bool:
    if not isinstance(updated, str) or not updated.strip():
        return False
    text = re.sub(r"(\.\d{6})\d+", r"\1", updated.strip()).replace("Z", "+00:00")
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
    heat = {id(m): m.thermal(opener) for m in members}
    places = [i for i, m in enumerate(members) if heat[id(m)]]
    ordered = sorted(
        (members[i] for i in places),
        key=lambda m: (unguarded(heat[id(m)]), heat[id(m)].get("pause_pct", 0.0)),
    )
    out = list(members)
    for i, m in zip(places, ordered):
        out[i] = m
    return out


def unguarded(t) -> bool:
    return bool(t) and (t.get("state") == "unthrottled" or t.get("governor") == "off")


def thermal_words(t) -> str:
    if not t:
        return ""
    temp = f"{t['temp_c']:.0f} °C" if t.get("temp_c") is not None and t.get("temp_c", -1) >= 0 else ""
    ram = ""
    if t.get("ram_free_mb") is not None and t.get("ram_total_mb"):
        ram = f" (RAM free {t['ram_free_mb'] / 1024:.1f}/{t['ram_total_mb'] / 1024:.1f} GB)"
    if t.get("ram_low"):
        return f"paused: low free RAM{ram}".strip()
    if t["state"] == "stopped":
        return f"stopped to cool down{f' ({temp})' if temp else ''}; questions go to the others"
    if t["state"] == "slowing":
        pause = f", holding back {t['pause_pct']:.0f}%" if t.get("pause_pct") else ""
        return f"{temp} slowing to stay cool{pause}{ram}".strip()
    if t["state"] == "fan-grace":
        return f"{temp} warm, giving the fans time to catch up{ram}".strip()
    if unguarded(t):
        return f"{temp} heat governor off; asked after the others{ram}".strip()
    return f"{temp} full speed{ram}".strip()


class ServerPool:
    def __init__(self, settings, slots_dir=None, order=None, opener=None, clock=time.monotonic, sleep=time.sleep) -> None:
        self.s = settings
        self.sleep, self.clock, self._opener = sleep, clock, opener
        folder = Path(slots_dir or settings.resolved(settings.slots_dir) or Path(settings.data_path) / "slots")
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        members = [Member("main", settings, Client(settings, opener=opener), folder, clock)]
        for name in settings.servers:
            one = server_settings(settings, name)
            names_a_key = any(k in settings.servers[name] for k in ("api_key_file", "api_key_env"))
            members.append(Member(name, one, Client(one, opener=opener), folder, clock, needs_key=names_a_key))
        by_name = {m.name: m for m in members}
        if order:
            unknown = [n for n in order if n not in by_name]
            if unknown:
                raise ValueError(f"no server named {', '.join(unknown)}")
            members = [by_name[n] for n in order]
        elif getattr(settings, "server_order", None):
            ordered = [by_name[n] for n in settings.server_order if n in by_name]
            for m in members:
                if m not in ordered:
                    ordered.append(m)
            members = ordered
        self.members = members
        for m in members:
            m.client.activity = (folder, m.name)
        self.planned = [
            (name, (table.get("model") or ""))
            for name, table in (getattr(settings, "planned_servers", None) or {}).items()
        ]
        self._local = threading.local()

    def _primary_member(self):
        usable = [m for m in self.members if not m.unpaired]
        if not usable:
            return self.members[0]
        for m in usable:
            if m.is_on(self._opener) and not m.cooling(self._opener):
                return m
        return usable[0]

    @property
    def client(self):
        return self._primary_member().client

    def context_tokens(self):
        usable = [m for m in self.members if not m.unpaired] or self.members
        return max(m.client.context_tokens() for m in usable)

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        return self.client.reply_tokens(max_tokens, enable_thinking)

    def prompt_budget(self, max_reply_tokens=None):
        usable = [m for m in self.members if not m.unpaired] or self.members
        return max(m.client.prompt_budget(max_reply_tokens) for m in usable)

    def check_size(self, messages, max_reply_tokens=None):
        usable = [m for m in self.members if not m.unpaired] or self.members
        last_err = None
        for m in usable:
            try:
                return m.client.check_size(messages, max_reply_tokens)
            except PromptTooLarge as e:
                last_err = e
        if last_err is not None:
            raise last_err
        return self.client.check_size(messages, max_reply_tokens)

    def has_free_slot_for(self, est_tokens, server=None) -> bool:
        """Fast non-blocking check: is any matching online, cool, paired server free right now that can fit est_tokens?"""
        target = str(server or "").strip() or None
        for m in self.members:
            if target and m.name != target:
                continue
            if m.unpaired or m.busy() or not m.is_on(self._opener) or m.cooling(self._opener):
                continue
            if est_tokens <= m.client.prompt_budget():
                return True
        return False

    @property
    def total_slots(self) -> int:
        return sum(len(m.slots) for m in self.members)

    @property
    def last_server(self):
        return getattr(self._local, "member", None)

    @property
    def last_check(self):
        return getattr(self._local, "check", None)

    def status(self):
        out = []
        for m in self.members:
            state = (
                "not paired"
                if m.unpaired
                else "off"
                if not m.is_on(self._opener)
                else "cooling"
                if m.cooling(self._opener)
                else "busy"
                if m.busy()
                else "ready"
            )
            out.append((m.title, m.s.model, state))
        out += [(name, model, "not set up") for name, model in self.planned]
        return out

    def _has_online_checker_for(self, primary, messages, kw) -> bool:
        hinted = crosscheck.with_final_hint(messages)
        for m in self.members:
            if m is primary or m.unpaired:
                continue
            if not m.is_on(self._opener) or m.cooling(self._opener):
                continue
            if m.fits(hinted, kw.get("max_tokens"), kw.get("enable_thinking"), kw.get("reasoning_effort")):
                return True
        return False

    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None,
             server=None, cross_check=None):
        if killswitch.is_engaged(self.s):
            why = killswitch.reason(self.s) or "Master Killswitch is ON"
            raise KillswitchError(f"Master Killswitch is ON — stopped server pool ({why}).")
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        target = str(server or "").strip()
        if target.lower() in ("", "auto", "auto (priority order)"):
            target = None
        if target:
            matched = [m for m in self.members if m.name == target]
            if not matched:
                known = ", ".join(m.name for m in self.members)
                raise LLMError(f"target server {target!r} is not configured (available: {known})")
            pool_members = matched
        else:
            pool_members = self.members
        usable = [m for m in pool_members if not m.unpaired]
        if not usable:
            raise ServerUnavailable(
                "no server can be asked: " + ", ".join(m.label for m in pool_members) + " (not paired: the key isn't there yet)",
                None,
            )
        candidates = [m for m in usable if m.fits(messages, max_tokens, enable_thinking, reasoning_effort)]
        if not candidates:
            usable[0].client.check_size(messages, usable[0].client.reply_tokens(max_tokens, enable_thinking))
            raise PromptTooLarge(0, 0)
        kw = dict(
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            enable_thinking=enable_thinking,
        )
        self._local.check = None
        member, answer = self._first_answer(candidates, messages, kw, force_cross=cross_check)
        do_cross = member.s.cross_check if cross_check is None else bool(cross_check)
        if do_cross:
            return self._cross_checked(member, answer, messages, kw)
        return answer

    def _first_answer(self, candidates, messages, kw, force_cross=None):
        log = logs.get("pool")
        candidates = list(candidates)
        last_unavailable, too_large, timed_out = None, None, None
        deadline = self.clock() + self.s.slot_wait_seconds
        wait_step = POLL_MIN
        while candidates:
            on = prefer_cooler(
                [m for m in candidates if m.is_on(self._opener) and not m.cooling(self._opener)],
                self._opener,
            )
            if not on:
                break
            for member in on:
                do_cross = member.s.cross_check if force_cross is None else bool(force_cross)
                if do_cross and not self._has_online_checker_for(member, messages, kw):
                    crosscheck.record(self.folder, member.name, "unchecked")
                    last_unavailable = Unchecked(
                        f"{member.label} requires cross-check, but no second server is online right now; "
                        "skipped inference to avoid wasting compute",
                        60,
                    )
                    candidates.remove(member)
                    break
                slot = member.take_slot()
                if slot is None:
                    continue
                try:
                    asked = crosscheck.with_final_hint(messages) if do_cross else messages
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
                    server_use.record(self.folder, member.name, False)
                    raise
                finally:
                    slot.release()
                candidates.remove(member)
                break
            else:
                if self.clock() >= deadline:
                    raise ServerUnavailable(f"every server is busy (waited {self.s.slot_wait_seconds} s for a free one)", 30)
                self.sleep(wait_step)
                wait_step = min(POLL, wait_step * 1.5)
        if last_unavailable is not None:
            raise last_unavailable
        if too_large is not None:
            raise too_large
        if timed_out is not None:
            raise timed_out
        raise ServerUnavailable("no server is on right now: " + ", ".join(m.label for m in self.members) + " (off)", None)

    def _cross_checked(self, first, answer, messages, kw):
        log = logs.get("pool")
        hinted = crosscheck.with_final_hint(messages)
        others = [
            m
            for m in self.members
            if m is not first
            and not m.unpaired
            and m.fits(hinted, kw.get("max_tokens"), kw.get("enable_thinking"), kw.get("reasoning_effort"))
        ]
        try:
            second_member, second = self._first_answer(others, hinted, kw)
        except (ServerUnavailable, ServerTimedOut, PromptTooLarge) as e:
            crosscheck.record(self.folder, first.name, "unchecked")
            raise Unchecked(
                f"{first.label} answered, but no other server could check it ({e}); its answer isn't used on its own",
                60,
            ) from None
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
            raise NoAgreement(
                f"{first.label} and {second_member.label} gave different answers and no third server could answer ({e}); neither is used"
            ) from None
        with_first = crosscheck.agree(_text(answer), _text(third))
        with_second = not with_first and crosscheck.agree(_text(second), _text(third))
        if not (with_first or with_second):
            for m in (first, second_member, third_member):
                crosscheck.record(self.folder, m.name, "disputed")
            raise NoAgreement(
                f"{first.label}, {second_member.label} and {third_member.label} gave three different answers; none is used"
            )
        winner, loser = (first, second_member) if with_first else (second_member, first)
        for m in (winner, third_member):
            crosscheck.record(self.folder, m.name, "agreed")
        crosscheck.record(self.folder, loser.name, "overruled")
        log.info(f"{first.label} and {second_member.label} differ; {third_member.label} agrees with {winner.label}")
        self._local.member = winner
        self._local.check = f"{winner.title} and {third_member.title} agreed ({loser.title} differed)"
        return answer if with_first else second


def _text(reply):
    return reply[0] if isinstance(reply, tuple) else reply


def make_client(settings, **kwargs):
    if settings.servers:
        return ServerPool(settings, **kwargs)
    client = Client(settings, opener=kwargs.get("opener"))
    client.activity = (activity_folder(settings, kwargs.get("slots_dir")), "main")
    return client


def activity_folder(settings, slots_dir=None) -> Path:
    return Path(slots_dir or settings.resolved(settings.slots_dir) or Path(settings.data_path) / "slots")
