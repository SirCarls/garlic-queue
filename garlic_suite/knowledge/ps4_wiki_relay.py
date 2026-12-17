#!/usr/bin/env python3
"""Strict PS4 Garlic-LLM Wikipedia-Only Clarification Relay (verified against garlicllm.dev v1.22).

Pipeline enforced on every PS4 Garlic-LLM request:
    PROMPT -> AI_ASKS_CLARIFICATION -> script_lookup -> WIKIPEDIA_CLARIFICATION

Verified upstream protocol details (garlicllm.dev & github.com/leonardo-alegria/garlic-llm v1.22):
- Runs Qwen3.5-9B (65,536 ctx with 2nd 512 MiB block; 32,768 without) or Ternary Bonsai 2.5 27B
  (32,768 ctx with 2nd block; 8,192 without, 1 layer omitted, no MTP) on the PS4 GPU offline.
- Endpoints (enabled via L3 or Settings -> API and web chat -> Turn on when Garlic opens):
    * GET  /health               (no API key, answers immediately: {"status":"ok","busy":bool,"waiting":int})
    * GET  /v1/models            (reports context_length and, on 9B+27B PKG, which model is `loaded`)
    * GET  /openapi.json         (no API key, OpenAPI 3.1 schema)
    * POST /v1/chat/completions  (OpenAI chat; API passes messages verbatim with NO default system prompt)
- Optional API key: Settings -> API and web chat -> Require a key (or /data/garlic_api_key.txt on PS4),
  sent as `Authorization: Bearer <key>` on /v1/* endpoints.
- Queue & switching behavior:
    * 1 active request at a time, up to 8 queued; more return HTTP 503 (`code: "busy"`, `Retry-After: 5`).
    * On dual 9B+27B PKG, naming the unloaded model (or any name containing `9b`/`27b`) returns HTTP 503
      (`code: "model_loading"`, `Retry-After`) while the PS4 restarts (~60s for 27B, ~90s for 9B).
      Therefore ALWAYS omit `model` unless intentionally switching models!
- Context, prefill, thinking & KV-cache prefix reuse:
    * Exceeding context returns HTTP 400 (`code: "context_length_exceeded"`).
    * Long prompts prefill slowly on base PS4 (9B: ~8 min for 30K, ~23 min for 60K), BUT Garlic LLM
      caches the prefix it already read — appending Turn 2 without mutating Turn 0/1 avoids re-reading!
    * Thinking is controlled per-request via `chat_template_kwargs: {"enable_thinking": false|true}`
      (or `/no_think` / `/think`); reasoning is returned separately in `reasoning_content`, and
      `max_tokens` counts answer tokens only.
    * Pressing Circle (O) on the PS4 controller stops generation and returns partial text with
      `finish_reason: "length"`.
- Strict Zero-Host-Access Invariant:
    * The PS4 runs 100% offline. It CANNOT see PC files, CANNOT mount/read `.zim` archives, and
      CANNOT execute host scripts.
    * Even though Garlic LLM v1.22's HTTP API can parse OpenAI `tools` definitions, this relay
      NEVER sends `tools`, `functions`, `tool_choice`, shell instructions, or `.zim` paths to the PS4.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.knowledge.zim_broker import ZimKnowledgeBroker
from garlic_suite.knowledge.zim_reader import PureZimArchive


PS4_WIKI_ONLY_SYSTEM_PROMPT = (
    "You are an offline assistant running on a PlayStation 4 (Garlic LLM). "
    "You have NO internet access, CANNOT see any files or folders, and CANNOT run host scripts or tools. "
    "If you need an exact factual detail from Wikipedia before answering, DO NOT guess. "
    "Instead, reply with ONLY one line in this exact format and stop:\n"
    "NEED_WIKI: <exact Wikipedia topic> [lang=en]\n"
    "The user's PC will look up that topic and send you a [WIKIPEDIA_CLARIFICATION] block. "
    "Once you receive [WIKIPEDIA_CLARIFICATION], answer the original question clearly and concisely."
)

_NEED_WIKI_RE = re.compile(
    r"^\s*NEED_WIKI\s*:\s*([^\r\n\[\]]+?)(?:\s*\[lang=([a-z]{2,3})\])?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_PATH_SCRUB_RE = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s\"']*?\.zim(?:[a-z]{2})?", re.IGNORECASE)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass
class Ps4RelayConfig:
    host: str = "192.168.1.20"
    port: int = 8080
    api_key_env: str = "GARLIC_PS4_API_KEY"
    model: str = ""  # ALWAYS leave blank on dual 9B+27B PKG unless intentionally triggering a 60-90s restart
    timeout_sec: int = 1800
    max_wiki_rounds: int = 2
    max_excerpt_chars: int = 900
    max_reply_tokens: int = 512
    enable_thinking: bool | None = False  # False avoids wasted thinking on NEED_WIKI turns; None defers to PS4 Settings
    busy_retry_attempts: int = 4
    busy_retry_wait_sec: float = 5.0  # Matches Garlic LLM's default Retry-After: 5
    max_retry_sleep_sec: float = 100.0  # Caps wait if model_loading returns ~60-90s Retry-After
    allow_model_switch_wait: bool = False  # Fail fast on unexpected 503 model_loading unless explicitly allowed


def _default_lan_opener(req: urllib.request.Request, timeout: float = 5.0) -> Any:
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)


class Ps4GarlicWikiRelay:
    """Host-side PS4 Garlic-LLM client enforcing strict Wikipedia-only clarification with zero host exposure."""

    def __init__(
        self,
        cfg: Ps4RelayConfig,
        zim_paths: list[str | Path] | None = None,
        *,
        suite_root: str | Path | None = None,
        opener: Callable[..., Any] = _default_lan_opener,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not is_private_or_loopback(cfg.host):
            raise ValueError(f"PS4 Garlic LLM must be on a private LAN / loopback address, got: {cfg.host!r}")
        self.cfg = cfg
        self.killswitch = MasterKillSwitch(suite_root)
        self._opener = opener
        self._sleep = sleep_fn
        self.broker = ZimKnowledgeBroker(zim_paths or [], max_excerpt_chars=cfg.max_excerpt_chars)
        self.broker.scan_zims()

    @property
    def base_url(self) -> str:
        return f"http://{self.cfg.host}:{self.cfg.port}"

    def _headers(self, *, include_auth: bool = True) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if include_auth and self.cfg.api_key_env:
            key = os.environ.get(self.cfg.api_key_env, "").strip()
            if key:
                h["Authorization"] = f"Bearer {key}"
        return h

    def check_health(self, timeout_sec: float = 4.0) -> dict[str, Any]:
        """Calls Garlic LLM's fast, unauthenticated /health endpoint (answers immediately even while busy)."""
        try:
            req = urllib.request.Request(f"{self.base_url}/health", headers={"Accept": "application/json"})
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read().decode("utf-8"))
            return {
                "ok": True,
                "endpoint": self.base_url,
                "busy": bool(data.get("busy", False)),
                "waiting": int(data.get("waiting", 0)),
                "health": data,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "endpoint": self.base_url, "error": str(exc)}

    def fetch_models_info(self, timeout_sec: float = 5.0) -> dict[str, Any]:
        """Queries GET /v1/models for real context_length (65536/32768/8192) and loaded model."""
        try:
            req = urllib.request.Request(f"{self.base_url}/v1/models", headers=self._headers(include_auth=True))
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read().decode("utf-8"))
            models = data.get("data") or []
            loaded_id = ""
            ctx_len = 0
            for m in models:
                if not isinstance(m, dict):
                    continue
                if m.get("loaded") or not loaded_id:
                    loaded_id = str(m.get("id") or loaded_id)
                    if m.get("context_length"):
                        ctx_len = int(m["context_length"])
            return {"ok": True, "loaded": loaded_id, "context_length": ctx_len, "raw": data}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def build_sanitized_ps4_payload(
        self,
        messages: list[dict[str, str]],
        *,
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        """Builds a strict plain-text OpenAI payload for PS4 Garlic-LLM: NEVER includes tools/scripts/paths."""
        clean_msgs: list[dict[str, str]] = []
        for m in messages:
            role = str(m.get("role", "user"))
            if role not in ("system", "user", "assistant"):
                role = "user"
            content = _PATH_SCRUB_RE.sub("<wiki-archive>", str(m.get("content", "")))
            clean_msgs.append({"role": role, "content": content})

        payload: dict[str, Any] = {
            "messages": clean_msgs,
            "max_tokens": int(self.cfg.max_reply_tokens),
            "temperature": 0.2,
            "stream": False,
        }
        think_flag = self.cfg.enable_thinking if enable_thinking is None else enable_thinking
        if think_flag is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": bool(think_flag)}
        if self.cfg.model.strip():
            payload["model"] = self.cfg.model.strip()

        # Hard invariant: PS4 Garlic LLM receives ZERO tool schemas or script execution hooks
        assert "tools" not in payload and "functions" not in payload and "tool_choice" not in payload
        return payload

    @staticmethod
    def _parse_http_error_code(exc: urllib.error.HTTPError) -> tuple[str, str]:
        body = ""
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            body = ""
        err_code = ""
        try:
            parsed = json.loads(body)
            err_obj = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err_obj, dict):
                err_code = str(err_obj.get("code") or "")
            elif isinstance(parsed, dict):
                err_code = str(parsed.get("code") or "")
        except ValueError:
            pass
        return err_code.lower(), body[:300]

    @staticmethod
    def _parse_retry_after(exc: urllib.error.HTTPError, default_wait: float, max_wait: float) -> float:
        raw = ""
        try:
            if exc.headers is not None:
                raw = str(exc.headers.get("Retry-After") or "").strip()
        except Exception:  # noqa: BLE001
            raw = ""
        try:
            val = float(raw)
            if val > 0:
                return min(max_wait, val)
        except ValueError:
            pass
        return min(max_wait, max(0.5, float(default_wait)))

    def _call_ps4_http(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        self.killswitch.assert_running()
        payload = self.build_sanitized_ps4_payload(messages)
        body = json.dumps(payload).encode("utf-8")
        url = f"{self.base_url}/v1/chat/completions"

        last_err: Exception | None = None
        for attempt in range(max(1, self.cfg.busy_retry_attempts)):
            self.killswitch.assert_running()
            req = urllib.request.Request(url, data=body, headers=self._headers(include_auth=True), method="POST")
            try:
                with self._opener(req, timeout=self.cfg.timeout_sec) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                raw_text = str(msg.get("content") or "")
                reasoning = str(msg.get("reasoning_content") or "")
                finish_reason = str(choice.get("finish_reason") or "stop")
                return {
                    "text": _THINK_RE.sub("", raw_text).strip(),
                    "reasoning_content": reasoning,
                    "finish_reason": finish_reason,
                    "truncated": finish_reason == "length",
                }
            except urllib.error.HTTPError as exc:
                last_err = exc
                err_code, err_body = self._parse_http_error_code(exc)
                if exc.code == 400 and err_code == "context_length_exceeded":
                    raise RuntimeError(
                        f"PS4 Garlic LLM context_length_exceeded (shorten prompt or excerpt): {err_body}"
                    ) from exc
                if exc.code == 503:
                    if err_code == "model_loading" and not self.cfg.allow_model_switch_wait:
                        raise RuntimeError(
                            "PS4 Garlic LLM returned 503 model_loading (dual-model restart takes ~60-90s). "
                            "Leave `model` blank unless intentionally switching between 9B and 27B."
                        ) from exc
                    if attempt + 1 < self.cfg.busy_retry_attempts:
                        wait = self._parse_retry_after(
                            exc,
                            self.cfg.busy_retry_wait_sec * (attempt + 1),
                            self.cfg.max_retry_sleep_sec,
                        )
                        self._sleep(wait)
                        continue
                raise
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                raise
        raise RuntimeError(f"PS4 Garlic LLM busy after retries: {last_err}")

    @staticmethod
    def parse_wiki_request(ps4_reply: str) -> dict[str, str] | None:
        """Extracts ONLY `NEED_WIKI: <topic> [lang=xx]` — rejects any script/tool/SO/shell syntax."""
        m = _NEED_WIKI_RE.search(ps4_reply or "")
        if not m:
            return None
        topic = m.group(1).strip()
        lang = (m.group(2) or "en").lower()
        if any(bad in topic for bad in ("../", "..\\", ";", "|", "$(", "`")):
            return None
        return {"topic": topic, "lang": lang}

    def _script_lookup_wikipedia(
        self,
        topic: str,
        lang: str,
        zim_fetcher: Callable[[Any, str], str] | None = None,
    ) -> dict[str, Any]:
        """Host-side script_lookup stage: ONLY reads local/SMB Wikipedia .zim archives (never StackOverflow/files)."""
        entry = self.broker.pick_best_zim("wikipedia", lang)
        if entry is None:
            return {
                "found": False,
                "clarification_text": (
                    "[WIKIPEDIA_CLARIFICATION]\n"
                    f"No offline Wikipedia ({lang}) archive is currently mounted on the host. "
                    "Answer concisely using only what you know and state if uncertain."
                ),
            }
        try:
            if zim_fetcher is not None:
                raw_html = zim_fetcher(entry, topic)
                title = topic
            else:
                hit = self.broker.lookup_cached(entry, topic)
                if not hit or not hit.get("html"):
                    return {
                        "found": False,
                        "clarification_text": (
                            "[WIKIPEDIA_CLARIFICATION]\n"
                            f"No Wikipedia article matched '{topic}'. Answer concisely without guessing."
                        ),
                    }
                raw_html = str(hit["html"])
                title = str(hit.get("title") or topic)
            compact = self.broker.compact_html(raw_html, topic, budget_chars=self.cfg.max_excerpt_chars)
            safe_excerpt = _PATH_SCRUB_RE.sub("<wiki-archive>", compact)
            return {
                "found": True,
                "title": title,
                "lang": entry.lang,
                "clarification_text": (
                    f"[WIKIPEDIA_CLARIFICATION topic=\"{title}\" lang=\"{entry.lang}\"]\n"
                    f"{safe_excerpt}\n\n"
                    "Now answer the user's original question concisely using this clarification."
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "found": False,
                "clarification_text": (
                    "[WIKIPEDIA_CLARIFICATION]\n"
                    f"Host Wikipedia lookup encountered a read issue ({type(exc).__name__}). "
                    "Answer concisely without guessing."
                ),
            }

    def ask(
        self,
        prompt: str,
        *,
        llm_transport: Callable[[list[dict[str, str]]], str | dict[str, Any]] | None = None,
        zim_fetcher: Callable[[Any, str], str] | None = None,
    ) -> dict[str, Any]:
        """Executes strict 4-stage flow while preserving exact message prefix for Garlic LLM KV-cache reuse."""
        self.killswitch.assert_running()

        def _invoke(msgs: list[dict[str, str]]) -> dict[str, Any]:
            if llm_transport is not None:
                out = llm_transport(msgs)
                if isinstance(out, dict):
                    return {
                        "text": str(out.get("text") or ""),
                        "finish_reason": str(out.get("finish_reason") or "stop"),
                        "truncated": bool(out.get("truncated", False)),
                    }
                return {"text": str(out), "finish_reason": "stop", "truncated": False}
            return self._call_ps4_http(msgs)

        # Prefix is appended-only so Garlic LLM reuses its KV cache across clarification turns!
        messages: list[dict[str, str]] = [
            {"role": "system", "content": PS4_WIKI_ONLY_SYSTEM_PROMPT},
            {"role": "user", "content": prompt.strip()},
        ]
        pipeline_trace: list[dict[str, Any]] = [{"stage": "PROMPT", "chars": len(prompt.strip())}]
        seen_topics: set[tuple[str, str]] = set()

        for round_idx in range(self.cfg.max_wiki_rounds + 1):
            turn = _invoke(messages)
            reply = turn["text"]
            req = self.parse_wiki_request(reply)
            if req is None:
                pipeline_trace.append({
                    "stage": "FINAL_ANSWER",
                    "round": round_idx,
                    "chars": len(reply),
                    "finish_reason": turn["finish_reason"],
                })
                return {
                    "ok": True,
                    "answer": reply,
                    "finish_reason": turn["finish_reason"],
                    "truncated": turn["truncated"],
                    "wiki_lookups": len(seen_topics),
                    "pipeline": "PROMPT->AI_ASKS_CLARIFICATION->script_lookup->WIKIPEDIA_CLARIFICATION",
                    "trace": pipeline_trace,
                }

            pipeline_trace.append({"stage": "AI_ASKS_CLARIFICATION", "round": round_idx, **req})
            key = (req["lang"], req["topic"].lower())
            if key in seen_topics or round_idx >= self.cfg.max_wiki_rounds:
                messages.append({"role": "assistant", "content": reply})
                messages.append({
                    "role": "user",
                    "content": "[WIKIPEDIA_CLARIFICATION]\nLookup limit reached. Provide your concise final answer now.",
                })
                final_turn = _invoke(messages)
                pipeline_trace.append({
                    "stage": "FINAL_ANSWER_CAP",
                    "chars": len(final_turn["text"]),
                    "finish_reason": final_turn["finish_reason"],
                })
                return {
                    "ok": True,
                    "answer": final_turn["text"],
                    "finish_reason": final_turn["finish_reason"],
                    "truncated": final_turn["truncated"],
                    "wiki_lookups": len(seen_topics),
                    "pipeline": "PROMPT->AI_ASKS_CLARIFICATION->script_lookup->WIKIPEDIA_CLARIFICATION",
                    "trace": pipeline_trace,
                }

            seen_topics.add(key)
            lookup = self._script_lookup_wikipedia(req["topic"], req["lang"], zim_fetcher=zim_fetcher)
            pipeline_trace.append({"stage": "script_lookup", "found": lookup["found"], "topic": req["topic"]})
            pipeline_trace.append({"stage": "WIKIPEDIA_CLARIFICATION", "injected_chars": len(lookup["clarification_text"])})
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": lookup["clarification_text"]})

        return {"ok": False, "answer": "", "trace": pipeline_trace}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Strict PS4 Garlic-LLM Wikipedia-Only Clarification Relay.")
    parser.add_argument("--host", default="192.168.1.20", help="PS4 private-LAN IP (press L3 in Garlic LLM)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--zim-dir", action="append", default=[], help="Local or SMB folder containing Wikipedia .zim files")
    parser.add_argument("--health", action="store_true", help="Check PS4 Garlic LLM /health status")
    parser.add_argument("--models", action="store_true", help="Query PS4 Garlic LLM /v1/models (context_length & loaded)")
    parser.add_argument("--prompt", default="", help="Send a prompt through the PS4 Wikipedia clarification relay")
    args = parser.parse_args(argv)

    relay = Ps4GarlicWikiRelay(Ps4RelayConfig(host=args.host, port=args.port), zim_paths=args.zim_dir)
    if args.models:
        print(json.dumps(relay.fetch_models_info(), indent=2))
        return 0
    if args.health or not args.prompt:
        print(json.dumps(relay.check_health(), indent=2))
        return 0
    print(json.dumps(relay.ask(args.prompt), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
