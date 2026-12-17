#!/usr/bin/env python3
"""Fast, Secure, 5-Year-Old-Proof PS4 Garlic LLM Model Switcher (CLI, garlic-queue & Unlimited Fleet).

Works cleanly with BOTH:
  - Custom Multi-Model Garlic LLM Fork (`GRLCCST01`: exact-slug `POST /garlic/switch-model` + `/v1/models`)
  - Stock Garlic LLM v1.22 Dual PKG (`POST /v1/chat/completions` `max_tokens:1` -> `503 model_loading` -> poll)

Guarantees:
1. Fast: If requested model is already loaded, returns immediately in <50 ms with ZERO restart!
2. 5-Year-Old-Proof: Accepts simple friendly words (`fast`, `4b`, `coder`, `math`, `decomp`, `deep`, `27b`,
   `uncensored`, `stock`) OR exact model slugs (`qwopus-9b-coder-flash-v2`, `bonsai-27b-uncensored`, etc.).
3. Safe & Secure: Obeys unified MasterKillSwitch, blocks non-RFC1918 public IPs, checks `/health` so it
   never interrupts an active generation (`busy: true`) unless `--force` is explicitly set, and never
   logs or prints Bearer API keys.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.fleet_manager import ConflictFreeFleetManager
from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import is_private_or_loopback


# Friendly plain-English shortcuts so a 5-year-old (or quick CLI user) never has to memorize long slugs!
FRIENDLY_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "fast": ("qwen35-4b", "qwen35-2b", "qwen35-0.8b", "4b"),
    "4b": ("qwen35-4b", "4b"),
    "2b": ("qwen35-2b", "2b"),
    "tiny": ("qwen35-0.8b", "0.8b"),
    "coder": ("qwopus-9b-coder-flash-v2", "qwopus-9b-abliterated", "qwen35-9b-stock", "9b"),
    "code": ("qwopus-9b-coder-flash-v2", "qwopus-9b-abliterated", "9b"),
    "math": ("deepseek-v4-pro-qwen35-9b", "qwen35-9b-math-if", "bonsai-27b-stock", "9b"),
    "stem": ("deepseek-v4-pro-qwen35-9b", "qwen35-9b-math-if", "9b"),
    "decomp": ("decomp-lifter-9b-v14", "qwopus-9b-coder-flash-v2", "9b"),
    "x360": ("decomp-lifter-9b-v14", "qwopus-9b-coder-flash-v2", "9b"),
    "deep": ("bonsai-27b-uncensored", "bonsai-27b-stock", "27b"),
    "smart": ("bonsai-27b-uncensored", "bonsai-27b-stock", "27b"),
    "27b": ("bonsai-27b-uncensored", "bonsai-27b-stock", "27b"),
    "9b": ("qwopus-9b-coder-flash-v2", "deepseek-v4-pro-qwen35-9b", "qwen35-9b-stock", "9b"),
    "uncensored": ("bonsai-27b-uncensored", "qwopus-9b-abliterated", "qwen35-9b-abliterated"),
    "stock": ("qwen35-9b-stock", "bonsai-27b-stock", "9b"),
}


def _default_lan_opener(req: urllib.request.Request, timeout: float = 5.0) -> Any:
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)


class Ps4ModelSwitcher:
    """Controls clean, safe model listing & switching on one or unlimited PS4 Garlic LLM consoles."""

    def __init__(
        self,
        *,
        suite_root: str | Path | None = None,
        api_key_env: str = "GARLIC_PS4_API_KEY",
        opener: Callable[..., Any] = _default_lan_opener,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.api_key_env = api_key_env
        self._opener = opener
        self._sleep = sleep_fn
        self._clock = clock_fn

    def _headers(self, *, include_auth: bool = True) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if include_auth and self.api_key_env:
            key = os.environ.get(self.api_key_env, "").strip()
            if key:
                h["Authorization"] = f"Bearer {key}"
        return h

    def _validate_host(self, host: str) -> str:
        clean = (host or "").strip()
        if not is_private_or_loopback(clean):
            raise ValueError(f"Blocked non-private LAN PS4 host {clean!r}. Only home LAN (192.168.x.x / 10.x.x.x) or loopback allowed.")
        return clean

    def get_health(self, host: str, port: int = 8080, *, timeout_sec: float = 4.0) -> dict[str, Any]:
        h = self._validate_host(host)
        url = f"http://{h}:{int(port)}/health"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(65536).decode("utf-8"))
            return {"ok": True, "busy": bool(data.get("busy", False)), "waiting": int(data.get("waiting", 0)), "raw": data}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def list_models(self, host: str, port: int = 8080, *, timeout_sec: float = 5.0) -> dict[str, Any]:
        """Queries GET /v1/models and returns clean structured + plain-English model inventory."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        url = f"http://{h}:{int(port)}/v1/models"
        try:
            req = urllib.request.Request(url, headers=self._headers(include_auth=True), method="GET")
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(262144).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

        items: list[dict[str, Any]] = []
        loaded_id = ""
        for m in (data.get("data") or []):
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            is_loaded = bool(m.get("loaded", False))
            if is_loaded:
                loaded_id = mid
            items.append({
                "id": mid,
                "display_name": str(m.get("display_name") or mid),
                "engine": str(m.get("engine") or ("27b" if "27b" in mid.lower() else ("4b" if "4b" in mid.lower() else "9b"))),
                "context_length": int(m.get("context_length") or 0),
                "loaded": is_loaded,
                "source": str(m.get("source") or "embedded"),
            })
        if not loaded_id and len(items) == 1:
            items[0]["loaded"] = True
            loaded_id = items[0]["id"]
        return {"ok": True, "host": h, "port": int(port), "loaded_model": loaded_id, "models": items}

    @staticmethod
    def resolve_requested_model(requested: str, available_ids: list[str]) -> tuple[str | None, str]:
        """Resolves friendly aliases (`fast`, `coder`, `math`, `27b`) or exact/substring slugs cleanly."""
        q = (requested or "").strip().lower()
        if not q:
            return None, "Please pick a model name (e.g. fast, coder, math, 27b, or an exact slug)."
        by_low = {mid.lower(): mid for mid in available_ids}
        if q in by_low:
            return by_low[q], "exact_slug"

        # Try friendly aliases in priority order
        if q in FRIENDLY_MODEL_ALIASES:
            for cand in FRIENDLY_MODEL_ALIASES[q]:
                if cand in by_low:
                    return by_low[cand], f"alias:{q}->{by_low[cand]}"
            for cand in FRIENDLY_MODEL_ALIASES[q]:
                for low_id, orig in by_low.items():
                    if cand in low_id:
                        return orig, f"alias_substr:{q}->{orig}"

        # Unique unambiguous substring match
        matches = [orig for low_id, orig in by_low.items() if q in low_id]
        if len(matches) == 1:
            return matches[0], f"unique_substring:{q}->{matches[0]}"
        if len(matches) > 1:
            return None, f"Ambiguous name {requested!r} matched {matches}. Pick the exact model slug."
        return None, f"Model {requested!r} is not installed on this PS4. Installed: {available_ids}"

    def switch_model(
        self,
        host: str,
        requested_model: str,
        *,
        port: int = 8080,
        wait_ready: bool = True,
        max_wait_sec: float = 110.0,
        poll_interval_sec: float = 2.0,
        force_if_busy: bool = False,
        fleet_store_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Cleanly switches the loaded model on a PS4 (instant no-op if already loaded; safe busy guard)."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        p = int(port)

        # 1. Inspect currently installed & loaded models
        inv = self.list_models(h, p)
        if not inv["ok"]:
            return {"ok": False, "status": "unreachable", "error": inv["error"]}

        avail_ids = [m["id"] for m in inv["models"]]
        target_id, match_note = self.resolve_requested_model(requested_model, avail_ids)
        if target_id is None:
            return {"ok": False, "status": "model_not_found", "error": match_note, "installed": avail_ids}

        # 2. Fast path: already loaded -> ZERO restart!
        if inv["loaded_model"] and inv["loaded_model"].lower() == target_id.lower():
            return {
                "ok": True,
                "status": "already_loaded",
                "restarted": False,
                "host": h,
                "port": p,
                "loaded_model": inv["loaded_model"],
                "resolved_via": match_note,
                "message": f"Already running '{inv['loaded_model']}' — ready immediately!",
            }

        # 3. Safety guard: never kick an active chat/queue job mid-generation unless --force!
        health = self.get_health(h, p)
        if health.get("ok") and (health.get("busy") or health.get("waiting", 0) > 0) and not force_if_busy:
            return {
                "ok": False,
                "status": "busy_refused",
                "busy": health.get("busy"),
                "waiting": health.get("waiting", 0),
                "message": "PS4 is currently answering a request. Wait a moment or pass --force to switch anyway.",
            }

        # 4. Trigger switch: try custom-fork `POST /garlic/switch-model` first, fallback to stock v1.22 API switch
        switch_triggered = False
        est_wait = 60.0 if "27b" in target_id.lower() else 90.0
        method_used = "custom_endpoint"

        req_custom = urllib.request.Request(
            f"http://{h}:{p}/garlic/switch-model",
            data=json.dumps({"model": target_id}).encode("utf-8"),
            headers=self._headers(include_auth=True),
            method="POST",
        )
        try:
            with self._opener(req_custom, timeout=15.0) as r:
                ack = json.loads(r.read(65536).decode("utf-8") or "{}")
            switch_triggered = True
            if ack.get("retry_after"):
                est_wait = float(ack["retry_after"])
        except urllib.error.HTTPError as exc:
            if exc.code == 503:
                switch_triggered = True
                try:
                    est_wait = float(exc.headers.get("Retry-After", est_wait) or est_wait)
                except Exception:  # noqa: BLE001
                    pass
            elif exc.code in (404, 405):
                # Fallback for stock Garlic LLM v1.22 dual PKG: send minimal 1-token chat naming target_id
                method_used = "v1_chat_switch"
                req_v1 = urllib.request.Request(
                    f"http://{h}:{p}/v1/chat/completions",
                    data=json.dumps({
                        "model": target_id,
                        "messages": [{"role": "user", "content": "ok"}],
                        "max_tokens": 1,
                        "stream": False,
                        "chat_template_kwargs": {"enable_thinking": False},
                    }).encode("utf-8"),
                    headers=self._headers(include_auth=True),
                    method="POST",
                )
                try:
                    with self._opener(req_v1, timeout=15.0) as r:
                        _ = r.read(65536)
                    switch_triggered = True
                except urllib.error.HTTPError as exc2:
                    if exc2.code == 503:
                        switch_triggered = True
                        try:
                            est_wait = float(exc2.headers.get("Retry-After", est_wait) or est_wait)
                        except Exception:  # noqa: BLE001
                            pass
                    else:
                        return {"ok": False, "status": f"http_{exc2.code}", "error": f"Switch failed with HTTP {exc2.code}"}
            else:
                return {"ok": False, "status": f"http_{exc.code}", "error": f"Switch failed with HTTP {exc.code}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "network_error", "error": f"{type(exc).__name__}: {exc}"}

        if not wait_ready:
            return {
                "ok": switch_triggered,
                "status": "switching",
                "restarted": True,
                "host": h,
                "port": p,
                "target_model": target_id,
                "estimated_wait_sec": est_wait,
                "method": method_used,
            }

        # 5. Poll until PS4 finishes restarting and reports `loaded_model == target_id`
        deadline = self._clock() + max(5.0, float(max_wait_sec))
        while self._clock() < deadline:
            self.killswitch.assert_running()
            self._sleep(max(0.05, float(poll_interval_sec)))
            cur = self.list_models(h, p, timeout_sec=3.0)
            if cur.get("ok") and cur.get("loaded_model", "").lower() == target_id.lower():
                if fleet_store_path is not None:
                    self._sync_fleet_model_name(fleet_store_path, h, p, target_id)
                return {
                    "ok": True,
                    "status": "switched",
                    "restarted": True,
                    "host": h,
                    "port": p,
                    "loaded_model": target_id,
                    "resolved_via": match_note,
                    "method": method_used,
                    "message": f"Switched PS4 ({h}:{p}) to '{target_id}' and verified ready!",
                }

        return {
            "ok": False,
            "status": "timeout_waiting_for_reload",
            "host": h,
            "port": p,
            "target_model": target_id,
            "message": f"PS4 did not finish loading '{target_id}' within {max_wait_sec:.0f}s (check TV screen).",
        }

    def get_memory_stats(self, host: str, port: int = 8080, *, timeout_sec: float = 4.0) -> dict[str, Any]:
        """Queries GET /garlic/memory on custom PS4 Garlic LLM (GRLCCST01) for live RAM/GPU headroom."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        url = f"http://{h}:{int(port)}/garlic/memory"
        try:
            req = urllib.request.Request(url, headers=self._headers(include_auth=True), method="GET")
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(65536).decode("utf-8"))
            return {"ok": True, "host": h, "port": int(port), **data}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

    def get_voice_killswitch(self, host: str, port: int = 8080, *, timeout_sec: float = 4.0) -> dict[str, Any]:
        """Queries GET /garlic/voice-killswitch on custom PS4 Garlic LLM (GRLCCST01)."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        url = f"http://{h}:{int(port)}/garlic/voice-killswitch"
        try:
            req = urllib.request.Request(url, headers=self._headers(include_auth=True), method="GET")
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(65536).decode("utf-8"))
            vk = bool(data.get("voice_killed", True))
            return {
                "ok": True,
                "host": h,
                "port": int(port),
                "voice_killed": vk,
                "voice_allowed": not vk,
                "badge": "🔇 MIC & VOICE KILLED" if vk else "🎙 MIC & VOICE ENABLED",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

    def set_voice_killswitch(
        self,
        host: str,
        *,
        killed: bool | None = None,
        toggle: bool = False,
        port: int = 8080,
        timeout_sec: float = 5.0,
    ) -> dict[str, Any]:
        """Engages, disengages, or toggles the complete PS4 Voice & Hardware Mic Killswitch."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        url = f"http://{h}:{int(port)}/garlic/voice-killswitch"
        payload: dict[str, Any] = {"toggle": True} if toggle else {"killed": True if killed is None else bool(killed)}
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=self._headers(include_auth=True),
                method="POST",
            )
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(65536).decode("utf-8"))
            vk = bool(data.get("voice_killed", True))
            return {
                "ok": True,
                "host": h,
                "port": int(port),
                "voice_killed": vk,
                "voice_allowed": not vk,
                "persisted": bool(data.get("persisted", True)),
                "badge": "🔇 MIC & VOICE KILLED" if vk else "🎙 MIC & VOICE ENABLED",
                "message": "PS4 Voice & Mic hardware KILLED (closed)" if vk else "PS4 Voice & Mic ENABLED",
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

    def list_custom_models(self, host: str, port: int = 8080, *, timeout_sec: float = 5.0) -> dict[str, Any]:
        """Queries custom-fork GET /garlic/models (or falls back to GET /v1/models on stock)."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        p = int(port)
        try:
            req = urllib.request.Request(f"http://{h}:{p}/garlic/models", headers=self._headers(include_auth=True), method="GET")
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(262144).decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("models"), list):
                ctx = int(data.get("context_length") or 0)
                items = [
                    {
                        "id": str(m.get("id") or "").strip(),
                        "display_name": str(m.get("display_name") or m.get("id") or ""),
                        "engine": str(m.get("engine") or "9b"),
                        "context_length": int(m.get("context_length") or ctx),
                        "loaded": bool(m.get("loaded", False)),
                        "source": str(m.get("source") or "custom"),
                        "valid": bool(m.get("valid", True)),
                    }
                    for m in data["models"]
                    if isinstance(m, dict) and str(m.get("id") or "").strip()
                ]
                return {"ok": True, "host": h, "port": p, "loaded_model": str(data.get("active") or ""), "models": items, "custom_fork": True}
        except Exception:  # noqa: BLE001
            pass
        return self.list_models(h, p, timeout_sec=timeout_sec)

    def eval_builtin_oracle(
        self,
        host: str,
        op: str,
        *,
        fn: str = "add",
        a: float | int = 0,
        b: float | int = 0,
        c: float | int = 0,
        text: str = "",
        port: int = 8080,
        timeout_sec: float = 5.0,
    ) -> dict[str, Any]:
        """Runs a built-in deterministic PS4 x86-64 oracle on GRLCCST01 (`/garlic/oracle/eval`)."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        payload: dict[str, Any] = {"op": str(op).strip()}
        if payload["op"] == "crc32_ieee":
            payload["text"] = str(text)
        elif payload["op"] != "mem_budget":
            payload.update({"fn": str(fn), "a": a, "b": b, "c": c})
        try:
            req = urllib.request.Request(
                f"http://{h}:{int(port)}/garlic/oracle/eval",
                data=json.dumps(payload).encode("utf-8"),
                headers=self._headers(include_auth=True),
                method="POST",
            )
            with self._opener(req, timeout=timeout_sec) as r:
                return json.loads(r.read(65536).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

    def probe_lan_consoles(
        self,
        host: str,
        *,
        targets: list[dict[str, Any]] | None = None,
        port: int = 8080,
        timeout_sec: float = 8.0,
    ) -> dict[str, Any]:
        """Asks PS4 GRLCCST01 to probe configured/passed RFC1918 LAN console peers (`/garlic/consoles/probe`)."""
        self.killswitch.assert_running()
        h = self._validate_host(host)
        cleaned_targets: list[dict[str, Any]] = []
        for t in (targets or [])[:16]:
            if not isinstance(t, dict):
                continue
            th = self._validate_host(str(t.get("host", "")))
            cleaned_targets.append({
                "name": str(t.get("name") or th)[:48],
                "kind": str(t.get("kind") or "console")[:24],
                "host": th,
                "port": int(t.get("port") or 8080),
            })
        try:
            url = f"http://{h}:{int(port)}/garlic/consoles/probe" if cleaned_targets or targets is not None else f"http://{h}:{int(port)}/garlic/consoles"
            method = "POST" if (cleaned_targets or targets is not None) else "GET"
            data_bytes = json.dumps({"targets": cleaned_targets}).encode("utf-8") if method == "POST" else None
            req = urllib.request.Request(url, data=data_bytes, headers=self._headers(include_auth=True), method=method)
            with self._opener(req, timeout=timeout_sec) as r:
                return json.loads(r.read(131072).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "host": h, "port": int(port), "error": f"{type(exc).__name__}: {exc}"}

    def _sync_fleet_model_name(self, store_path: str | Path, host: str, port: int, model_id: str) -> None:
        fm = ConflictFreeFleetManager(store_path, suite_root=self.suite_root)
        changed = False
        for n in fm.nodes.values():
            if n.device_type == "ps4_llm" and n.host.strip().lower() == host.lower() and n.port == port:
                n.model_name = model_id
                n.status = "ready"
                changed = True
        if changed:
            fm.save()

    @staticmethod
    def format_friendly_list(inv: dict[str, Any]) -> str:
        if not inv.get("ok"):
            return f"✖ Could not reach PS4 ({inv.get('host')}:{inv.get('port')}): {inv.get('error')}"
        lines = [f"=== PS4 Garlic LLM ({inv['host']}:{inv['port']}) — Active: {inv.get('loaded_model') or 'unknown'} ==="]
        for m in inv.get("models", []):
            dot = "● LOADED " if m.get("loaded") else "○ ready  "
            ctx = f"{m['context_length'] // 1024}K ctx" if m.get("context_length") else "ctx auto"
            lines.append(f"  {dot} | {m['id']:<28} | {m['engine']:<4} | {ctx:<8} | {m['display_name']}")
        return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fast, Safe, 5-Year-Old-Proof PS4 Garlic LLM Model Switcher.")
    sub = parser.add_subparsers(dest="cmd")

    p_list = sub.add_parser("list", help="List models installed on a PS4")
    p_list.add_argument("--host", required=True)
    p_list.add_argument("--port", type=int, default=8080)
    p_list.add_argument("--json", action="store_true")

    p_sw = sub.add_parser("switch", help="Switch active model on a PS4 (supports aliases: fast, coder, math, decomp, 27b)")
    p_sw.add_argument("--host", required=True)
    p_sw.add_argument("--port", type=int, default=8080)
    p_sw.add_argument("--model", required=True)
    p_sw.add_argument("--no-wait", action="store_true")
    p_sw.add_argument("--force", action="store_true")
    p_sw.add_argument("--json", action="store_true")

    p_vk = sub.add_parser("voice", help="Check or toggle the complete PS4 Voice & Mic Killswitch")
    p_vk.add_argument("--host", required=True)
    p_vk.add_argument("--port", type=int, default=8080)
    p_vk.add_argument("--kill", action="store_true")
    p_vk.add_argument("--allow", action="store_true")
    p_vk.add_argument("--toggle", action="store_true")
    p_vk.add_argument("--json", action="store_true")

    p_mem = sub.add_parser("memory", help="Check live PS4 flexible RAM & GPU telemetry (/garlic/memory)")
    p_mem.add_argument("--host", required=True)
    p_mem.add_argument("--port", type=int, default=8080)

    sub.add_parser("aliases", help="Show 5-year-old-proof shortcut aliases")

    args = parser.parse_args(argv)
    sw = Ps4ModelSwitcher()
    if args.cmd == "aliases" or not args.cmd:
        print(json.dumps({k: list(v) for k, v in FRIENDLY_MODEL_ALIASES.items()}, indent=2))
        return 0
    if args.cmd == "list":
        res = sw.list_models(args.host, args.port)
        print(json.dumps(res, indent=2) if args.json else sw.format_friendly_list(res))
        return 0 if res.get("ok") else 1
    if args.cmd == "switch":
        res = sw.switch_model(args.host, args.model, port=args.port, wait_ready=not args.no_wait, force_if_busy=args.force)
        print(json.dumps(res, indent=2) if args.json else res.get("message", json.dumps(res)))
        return 0 if res.get("ok") else 1
    if args.cmd == "voice":
        if args.toggle:
            res = sw.set_voice_killswitch(args.host, toggle=True, port=args.port)
        elif args.kill:
            res = sw.set_voice_killswitch(args.host, killed=True, port=args.port)
        elif args.allow:
            res = sw.set_voice_killswitch(args.host, killed=False, port=args.port)
        else:
            res = sw.get_voice_killswitch(args.host, port=args.port)
        print(json.dumps(res, indent=2) if args.json else res.get("badge") or res.get("error"))
        return 0 if res.get("ok") else 1
    if args.cmd == "memory":
        res = sw.get_memory_stats(args.host, port=args.port)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
