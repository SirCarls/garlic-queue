"""A small client for OpenAI-compatible & `GLK1` end-to-end encrypted chat servers.

Standard library only. Supports:
- `glk1://<LAN_IP>:<PORT>`: Mutually-authenticated (`HMAC-SHA256` 3-way handshake), end-to-end
  encrypted (`BLAKE2b-512` CTR + `HMAC-SHA256` AEAD) local/LAN tunnel with zero plaintext on the wire.
- `http://` / `https://`: OpenAI-compatible servers (PS4 Garlic-LLM, llama.cpp, vLLM, LM Studio, Ollama)
  with automatic system-proxy bypass on private RFC 1918 LAN & loopback addresses.
"""
from __future__ import annotations

import http.client
import http.client
import ipaddress
import json
import logging
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from . import backends, killswitch, logs

NETWORK_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException)

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>", re.IGNORECASE)
_THINK_CLOSE_RE = re.compile(r"</think>", re.IGNORECASE)


class LLMError(RuntimeError):
    pass


class KillswitchError(LLMError, killswitch.KillswitchEngaged):
    """Raised when Master Killswitch blocks a model request."""


class ServerTimedOut(LLMError):
    pass


class ServerUnavailable(LLMError):
    def __init__(self, message, retry_after=None, retryable=False):
        super().__init__(message)
        self.retry_after = retry_after
        self.retryable = retryable


DROPPED = (
    ConnectionResetError,
    ConnectionAbortedError,
    BrokenPipeError,
    http.client.RemoteDisconnected,
    http.client.IncompleteRead,
)
RETRY_PAUSE = 5


def retry_after_seconds(headers):
    try:
        value = int(str(headers.get("Retry-After", "")).strip())
    except (AttributeError, ValueError):
        return None
    return min(600, max(1, value))


class Unchecked(ServerUnavailable):
    pass


class NoAgreement(LLMError):
    pass


class ReplyCutOff(LLMError):
    pass


class PromptTooLarge(LLMError):
    def __init__(self, estimated, budget, message=None):
        hint = (
            "; the reply size alone fills the context window, so lower max_reply_tokens (or --max-tokens), or "
            "raise context_tokens if the server really has more"
            if budget <= 0
            else ""
        )
        super().__init__(message or f"prompt is about {estimated} tokens; the budget is {budget}{hint}")
        self.estimated, self.budget = estimated, budget


TOO_LARGE_CODES = ("context_length_exceeded", "exceed_context_size")


def estimate_tokens(text, chars_per_token=3.5):
    return int(len(text) / chars_per_token) + 1


def _message_text_chars(messages) -> int:
    if isinstance(messages, str):
        return len(messages)
    if not isinstance(messages, list):
        return len(str(messages or ""))
    total = 0
    for m in messages:
        if not isinstance(m, dict):
            total += len(str(m or ""))
            continue
        c = m.get("content")
        if isinstance(c, list):
            total += sum(len(str(p.get("text", ""))) for p in c if isinstance(p, dict))
        elif c is not None:
            total += len(str(c))
    return total


def strip_thinking(text):
    s = THINK_BLOCK.sub("", str(text or ""))
    matches = list(_THINK_CLOSE_RE.finditer(s))
    if matches:
        s = s[matches[-1].end() :]
    return s.strip()


def thinking_unfinished(text):
    s = str(text or "")
    opens = list(_THINK_OPEN_RE.finditer(s))
    if not opens:
        return False
    last_open_end = opens[-1].end()
    return _THINK_CLOSE_RE.search(s, last_open_end) is None


def mask_secret(text, secret):
    if not secret or not text or len(secret) < 8:
        return text
    return text.replace(secret, "[key hidden]")


class _TrackedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that registers its live socket with killswitch before sending/waiting for headers."""

    def connect(self):
        if killswitch.is_engaged(None):
            raise KillswitchError(f"Master Killswitch is ON ({killswitch.reason(None) or 'blocked'}).")
        super().connect()
        self._ks_token = killswitch.register_transfer(self, label=f"http://{self.host}:{self.port}", kind="http")

    def close(self):
        tok = getattr(self, "_ks_token", None)
        if tok is not None:
            self._ks_token = None
            killswitch.unregister_transfer(tok)
        super().close()


class _TrackedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that registers its live socket with killswitch before sending/waiting for headers."""

    def connect(self):
        if killswitch.is_engaged(None):
            raise KillswitchError(f"Master Killswitch is ON ({killswitch.reason(None) or 'blocked'}).")
        super().connect()
        self._ks_token = killswitch.register_transfer(self, label=f"https://{self.host}:{self.port}", kind="https")

    def close(self):
        tok = getattr(self, "_ks_token", None)
        if tok is not None:
            self._ks_token = None
            killswitch.unregister_transfer(tok)
        super().close()


class _TrackedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_TrackedHTTPConnection, req)


class _TrackedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_TrackedHTTPSConnection, req, context=self._context, check_hostname=self._check_hostname)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_TrackedHTTPHandler, _TrackedHTTPSHandler, _NoRedirects)
_LAN_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), _TrackedHTTPHandler, _TrackedHTTPSHandler, _NoRedirects
)


def is_glk1_url(url: str) -> bool:
    return str(url or "").strip().lower().startswith("glk1://")


def ask_glk1_endpoint(url: str, payload: dict, *, api_key: str = "", timeout: float = 30.0) -> dict:
    """Send an end-to-end encrypted, mutually-authenticated `GLK1` AEAD request."""
    if killswitch.is_engaged(None):
        raise KillswitchError(f"Master Killswitch is ON ({killswitch.reason(None) or 'blocked'}).")
    from . import lan_auth_transport
    parts = urllib.parse.urlsplit(url.strip())
    host = parts.hostname or ""
    port = parts.port or 8083
    secret = lan_auth_transport.resolve_app_secret(api_key or None)
    cli = lan_auth_transport.AuthenticatedLanClient(host=host, port=port, secret=secret, timeout=timeout)
    return cli.request_json(payload)


def _is_private_or_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return bool(ip.is_loopback or ip.is_private)
    except ValueError:
        return False


class _TrackedHTTPResponse:
    """Thin proxy around a urllib response that registers with killswitch for instant abort on engage."""

    def __init__(self, resp, url: str):
        self._resp = resp
        self._token = killswitch.register_transfer(resp, label=url, kind="http")

    def __getattr__(self, name):
        return getattr(self._resp, name)

    def __enter__(self):
        self._resp.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            return self._resp.__exit__(exc_type, exc, tb)
        finally:
            killswitch.unregister_transfer(self._token)

    def close(self):
        try:
            self._resp.close()
        finally:
            killswitch.unregister_transfer(self._token)


def _default_open(req, timeout=10):
    if killswitch.is_engaged(None):
        raise KillswitchError(f"Master Killswitch is ON ({killswitch.reason(None) or 'blocked'}).")
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    opener = _LAN_OPENER if _is_private_or_loopback_url(url) else _OPENER
    resp = opener.open(req, timeout=timeout)
    return _TrackedHTTPResponse(resp, url)


def _error_detail(body):
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, AttributeError):
        text = body.decode("utf-8", errors="replace").strip() if isinstance(body, bytes) else ""
        return " ".join(text.split())[:300]
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        err = err.get("message") or err.get("type")
    if err is None and isinstance(data, dict):
        err = data.get("message") or data.get("detail")
    return " ".join(str(err).split())[:300] if err else ""


class Client:
    def __init__(self, settings, opener=None, sleep=time.sleep):
        self.s = settings
        self._opener = opener or _default_open
        self._context = None
        self._sleep = sleep
        self.activity = None

    def _headers(self):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.s.api_key:
            h["Authorization"] = "Bearer " + self.s.api_key
        return h

    def _get_json(self, url, timeout=10):
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        with self._opener(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def context_tokens(self):
        if self.s.context_tokens:
            return self.s.context_tokens
        if self.s.backend_kind:
            return self.s.fallback_context_tokens
        if self._context:
            return self._context
        root = self.s.server_root
        if is_glk1_url(root):
            try:
                info = ask_glk1_endpoint(root, {"op": "models"}, api_key=self.s.api_key, timeout=10.0)
                val = info.get("context_tokens") or info.get("n_ctx")
                if isinstance(val, int) and val > 0:
                    self._context = val
                    return self._context
            except Exception:  # noqa: BLE001
                pass
            return self.s.fallback_context_tokens
        found = None
        try:
            props = self._get_json(root + "/props")
            found = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
        except (*NETWORK_ERRORS, ValueError, AttributeError):
            pass
        if not found:
            try:
                models = self._get_json(self.s.models_url)
                listed = [m for m in models.get("data", []) if isinstance(m, dict)]
                listed.sort(
                    key=lambda m: (
                        m.get("id") != self.s.model if self.s.model else True,
                        m.get("loaded") is False,
                    )
                )
                for m in listed:
                    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
                    found = m.get("max_model_len") or meta.get("n_ctx") or m.get("context_length")
                    if isinstance(found, int) and found > 0:
                        break
                    found = None
            except (*NETWORK_ERRORS, ValueError, AttributeError):
                pass
        if found:
            self._context = int(found)
            return self._context
        return self.s.fallback_context_tokens

    def prompt_budget(self, max_reply_tokens=None):
        reply = max_reply_tokens or self.s.max_reply_tokens
        return max(0, self.context_tokens() - reply - self.s.safety_margin_tokens)

    def check_size(self, messages, max_reply_tokens=None):
        parts = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                parts.append(" ".join(p.get("text", "") for p in c if isinstance(p, dict)))
            elif c:
                parts.append(str(c))
        text = "".join(parts)
        est = estimate_tokens(text, self.s.chars_per_token) + 8 * len(messages)
        budget = self.prompt_budget(max_reply_tokens)
        if budget <= 0:
            raise PromptTooLarge(est, 0)
        if est > budget or (self.s.max_input_chars and len(text) > self.s.max_input_chars):
            raise PromptTooLarge(est, budget)
        return est

    @property
    def where(self):
        return backends.label(self.s.backend) if self.s.backend_kind else self.s.chat_url

    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        if killswitch.is_engaged(self.s):
            why = killswitch.reason(self.s) or "Master Killswitch is ON"
            raise KillswitchError(f"Master Killswitch is ON — stopped before calling {self.s.server_name or 'model'} ({why}).")
        log = logs.get("client")
        size = _message_text_chars(messages)
        started = time.monotonic()
        noted = self._note_start(messages)
        try:
            answer, seconds = self._chat_with_retries(
                log, size, started, messages, max_tokens, temperature, reasoning_effort, enable_thinking
            )
        except PromptTooLarge:
            self._note_end(noted, forget=True)
            raise
        except Exception as e:
            self._note_end(noted, error=f"{type(e).__name__}: {e}")
            raise
        self._note_end(noted, answer=answer)
        log.info(f"request to {self.where}: {size} characters in, {len(answer)} out, {seconds:.1f} s")
        if log.isEnabledFor(logging.DEBUG):
            log.debug(f"question: {str(messages)[:4000]}")
            log.debug(f"answer: {answer[:4000]}")
        return answer, seconds

    def _note_start(self, messages):
        if not self.activity:
            return None
        from . import server_activity
        folder, name = self.activity
        return server_activity.started(folder, name, messages, keys=(self.s.api_key,))

    def _note_end(self, request_id, answer=None, error=None, forget=False):
        if not self.activity or request_id is None:
            return
        from . import server_activity
        folder, name = self.activity
        server_activity.finished(
            folder, name, request_id, answer=answer, error=error, keys=(self.s.api_key,), forget=forget
        )

    def _chat_with_retries(
        self, log, size, started, messages, max_tokens, temperature, reasoning_effort, enable_thinking
    ):
        tries = 0
        while True:
            if killswitch.is_engaged(self.s):
                why = killswitch.reason(self.s) or "Master Killswitch is ON"
                raise KillswitchError(f"Master Killswitch is ON — aborted {self.where} ({why}).")
            try:
                answer, seconds = self.chat_once(
                    messages, max_tokens, temperature, reasoning_effort, enable_thinking
                )
                break
            except ServerUnavailable as e:
                if killswitch.is_engaged(self.s):
                    why = killswitch.reason(self.s) or "Master Killswitch is ON"
                    raise KillswitchError(f"Master Killswitch is ON — aborted {self.where} ({why}).") from None
                if not e.retryable or tries >= max(0, int(getattr(self.s, "retries", 0) or 0)):
                    log.warning(
                        f"request to {self.where} failed after {time.monotonic() - started:.1f} s "
                        f"({size} characters in): {type(e).__name__}: {e}"
                    )
                    raise
                tries += 1
                wait = min(30, e.retry_after or RETRY_PAUSE)
                log.info(
                    f"request to {self.where}: {e}; sending it again in {wait} s (retry {tries} of {self.s.retries})"
                )
                self._sleep(wait)
            except Exception as e:
                log.warning(
                    f"request to {self.where} failed after {time.monotonic() - started:.1f} s "
                    f"({size} characters in): {type(e).__name__}: {e}"
                )
                raise
        return answer, seconds

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking
        extra = self.s.thinking_tokens if switch != "off" else 0
        return (max_tokens or self.s.max_reply_tokens) + extra

    def chat_once(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking
        if enable_thinking is None and reasoning_effort and self.s.enable_thinking:
            switch = "off" if reasoning_effort == "none" else "on"
        max_tokens = self.reply_tokens(max_tokens, switch)
        self.check_size(messages, max_tokens)
        if self.s.backend_kind:
            return self._ask_backend(messages, max_tokens)
        if is_glk1_url(self.s.base_url):
            started = time.monotonic()
            key = self.s.api_key
            try:
                resp = ask_glk1_endpoint(
                    self.s.base_url,
                    {
                        "op": "chat_completions",
                        "messages": messages,
                        "max_tokens": max_tokens,
                        "temperature": self.s.temperature if temperature is None else temperature,
                        "model": self.s.model or "",
                    },
                    api_key=key,
                    timeout=float(self.s.timeout_seconds),
                )
            except PermissionError as exc:
                raise LLMError(mask_secret(f"GLK1 mutual authentication rejected: {exc}", key)) from None
            except Exception as exc:  # noqa: BLE001
                raise ServerUnavailable(mask_secret(f"GLK1 encrypted link unreachable: {exc}", key)) from None
            if not isinstance(resp, dict) or not resp.get("ok", True):
                raise LLMError(mask_secret(str(resp.get("error") if isinstance(resp, dict) else "GLK1 error"), key))
            ans = str(resp.get("answer") or "")
            if self.s.strip_thinking and ans and thinking_unfinished(ans):
                raise ReplyCutOff(f"GLK1 model used all {max_tokens} reply tokens before answering")
            if self.s.strip_thinking and ans:
                ans = strip_thinking(ans)
            if not ans.strip():
                raise LLMError("GLK1 encrypted server gave an empty answer")
            return mask_secret(ans, key), time.monotonic() - started

        body = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": self.s.temperature if temperature is None else temperature,
        }
        if self.s.model:
            body["model"] = self.s.model
        for name in ("top_p", "top_k", "presence_penalty"):
            if getattr(self.s, name, 0):
                body[name] = getattr(self.s, name)
        effort = self.s.reasoning_effort if reasoning_effort is None else reasoning_effort
        if effort:
            body["reasoning_effort"] = effort
        if switch in ("on", "off"):
            body["chat_template_kwargs"] = {"enable_thinking": switch == "on"}
        req = urllib.request.Request(
            self.s.chat_url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        started = time.monotonic()
        key = self.s.api_key
        try:
            with self._opener(req, timeout=self.s.timeout_seconds) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                where = e.headers.get("Location", "another address") if e.headers else "another address"
                raise LLMError(
                    f"the server redirected to {mask_secret(where, key)} (HTTP {e.code}); if that's "
                    "right, put it in base_url. Redirects aren't followed, so your key stays with "
                    "the server you chose"
                ) from None
            raw_error = e.read() if e.fp else b""
            detail = mask_secret(_error_detail(raw_error), key)
            if e.code in (429, 502, 503, 504):
                raise ServerUnavailable(
                    f"HTTP {e.code} from the server (busy, still loading a model, or rate limited)"
                    + (f": {detail}" if detail else ""),
                    retry_after_seconds(e.headers) if e.headers else None,
                    retryable=e.code == 503,
                ) from None
            if e.code == 400 and any(c.encode() in raw_error for c in TOO_LARGE_CODES):
                raise PromptTooLarge(
                    0,
                    0,
                    "the server says the question doesn't fit its context window. Lower "
                    "chars_per_token (for example to 2.5) so the size check is stricter, or "
                    "send less" + (f": {detail}" if detail else ""),
                ) from None
            hint = {
                401: " (the key is missing or wrong)",
                403: " (the key is missing or wrong)",
                404: " (wrong address or model name? check base_url, and model against the server's model list)",
                413: " (the question is too big for the server)",
            }.get(e.code, "")
            raise LLMError(f"HTTP {e.code} from the server{hint}" + (f": {detail}" if detail else "")) from None
        except (TimeoutError, socket.timeout):
            raise ServerTimedOut(
                f"the server didn't answer within {self.s.timeout_seconds} s; it may be busy or "
                "slow. Raise timeout_seconds, or lower max_reply_tokens"
            ) from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise ServerTimedOut(f"the server didn't answer within {self.s.timeout_seconds} s") from None
            if isinstance(e.reason, DROPPED):
                raise ServerUnavailable(
                    f"the server dropped the connection ({type(e.reason).__name__})", retryable=True
                ) from None
            raise ServerUnavailable(
                f"could not reach the server ({type(e.reason).__name__}): is it running, and is base_url right?"
            ) from None
        except DROPPED as e:
            raise ServerUnavailable(f"the server dropped the connection ({type(e).__name__})", retryable=True) from None
        except (OSError, http.client.HTTPException) as e:
            raise ServerUnavailable(
                f"the connection failed ({type(e).__name__}); is base_url the right address and port?"
            ) from None
        seconds = time.monotonic() - started
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            raise LLMError("the server's reply wasn't JSON; is base_url the address of an LLM server?") from None
        if isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("error"):
            raise LLMError("the server reported an error: " + mask_secret(_error_detail(raw), key))
        if isinstance(data, dict) and data.get("error") and not data.get("choices"):
            raise LLMError("the server reported an error: " + mask_secret(_error_detail(raw), key))
        try:
            choice = data["choices"][0]
            answer = choice["message"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("the reply had no choices[0].message.content") from None
        if answer is not None and not isinstance(answer, str):
            raise LLMError("the reply's content wasn't text")
        cut_off = choice.get("finish_reason") == "length" if isinstance(choice, dict) else False
        if self.s.strip_thinking and answer and thinking_unfinished(answer):
            cut_off, answer = True, ""
        if self.s.strip_thinking and answer:
            answer = strip_thinking(answer)
        if not answer or not answer.strip():
            if cut_off:
                raise ReplyCutOff(
                    f"the model used all {max_tokens} reply tokens before answering (models that "
                    "think first need more); raise max_reply_tokens or --max-tokens, or turn "
                    "thinking down (reasoning_effort, docs/LOCAL-LLMS.md section 10)"
                )
            raise LLMError("the reply was empty")
        if cut_off:
            raise ReplyCutOff(
                f"the answer was cut off: the model reached its limit of {max_tokens} reply "
                "tokens mid-answer (on most servers thinking counts too); raise max_reply_tokens or "
                "--max-tokens, or turn thinking down (reasoning_effort, docs/LOCAL-LLMS.md section 10)"
            )
        return mask_secret(answer, self.s.api_key), seconds

    def _ask_backend(self, messages, max_tokens):
        key = self.s.api_key
        started = time.monotonic()
        try:
            answer = backends.ask(self.s.backend, messages, self.s.timeout_seconds)
        except backends.BackendFailed as e:
            raise LLMError(mask_secret(str(e), key)) from None
        seconds = time.monotonic() - started
        answer = answer or ""
        if self.s.strip_thinking and thinking_unfinished(answer):
            raise ReplyCutOff(f"{self.where} stopped while still thinking (its answer has <think> without </think>)")
        if self.s.strip_thinking:
            answer = strip_thinking(answer)
        if not answer.strip():
            raise LLMError(f"{self.where} gave an empty answer")
        return mask_secret(answer.strip(), key), seconds
