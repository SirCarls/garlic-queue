"""A small client for OpenAI-compatible chat servers (llama.cpp's llama-server, vLLM, LM Studio, Ollama's /v1, ...).

Standard library only. The key, if any, goes in the Authorization header and is never logged or written to disk.
"""
import http.client
import json
import logging
import re
import socket
import time
import urllib.error
import urllib.request

from . import backends, logs

# Everything a broken or wrong server can make urllib raise. http.client.HTTPException covers a server on the
# wrong port that doesn't speak HTTP at all (BadStatusLine and friends).
NETWORK_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException)

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMError(RuntimeError):
    pass


class ServerTimedOut(LLMError):
    """The server took the question but didn't answer within timeout_seconds. On its own it's the request's
    failure (as before); in a pool of servers the next server is asked instead, since a PC can be busy with its own
    use (garlic_queue/pool.py)."""


class ServerUnavailable(LLMError):
    """The server can't be reached or says it's busy (connection refused, HTTP 429/502/503/504): nothing is wrong
    with the job itself, so the queue waits and tries again instead of counting a failure. retry_after: the seconds
    the server asked us to wait (its Retry-After header), or None. retryable: an HTTP 503 or a connection the server
    dropped mid-request, which the `retries` setting sends again (a refused connection means it's off: not retried)."""

    def __init__(self, message, retry_after=None, retryable=False):
        super().__init__(message)
        self.retry_after = retry_after
        self.retryable = retryable


# Connections the server dropped mid-request (a reset, or it closed without answering): a restart or an overloaded
# server, worth one more try with `retries` (coordinator 2026-12-08: one retry on a reset or 503 for the laptops).
DROPPED = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, http.client.RemoteDisconnected,
           http.client.IncompleteRead)
RETRY_PAUSE = 5          # seconds before sending again, unless the server's Retry-After says (at most 30)


def retry_after_seconds(headers):
    """The Retry-After header as whole seconds (1..600), or None. HTTP dates and nonsense are ignored."""
    try:
        value = int(str(headers.get("Retry-After", "")).strip())
    except (AttributeError, ValueError):
        return None
    return min(600, max(1, value))


class Unchecked(ServerUnavailable):
    """A cross_check answer that no second server could check (all the others off or busy): not used on its own.
    Like any ServerUnavailable the queue tries again later; a caller can also settle it another way."""


class NoAgreement(LLMError):
    """A question asked with cross_check got different final answers from the servers, and no two of them agreed
    (garlic_queue/crosscheck.py). Asking again won't help: settle it another way (a calculator, a test, a person)."""


class ReplyCutOff(LLMError):
    """The model used every reply token before giving an answer (thinking models spend tokens thinking first)."""


class PromptTooLarge(LLMError):
    def __init__(self, estimated, budget, message=None):
        hint = ("; the reply size alone fills the context window, so lower max_reply_tokens (or --max-tokens), or "
                "raise context_tokens if the server really has more") if budget <= 0 else ""
        super().__init__(message or f"prompt is about {estimated} tokens; the budget is {budget}{hint}")
        self.estimated, self.budget = estimated, budget


# Error codes servers use when a request doesn't fit their context window (OpenAI and Garlic LLM:
# context_length_exceeded; llama.cpp: exceed_context_size_error).
TOO_LARGE_CODES = ("context_length_exceeded", "exceed_context_size")


def estimate_tokens(text, chars_per_token=3.5):
    """Deliberately rough and cheap: characters / ratio, rounded up. Errs on the large side for code."""
    return int(len(text) / chars_per_token) + 1


def strip_thinking(text):
    """Removes <think>...</think> blocks. Some chat templates put the opening <think> in the prompt, so the reply
    starts mid-thought and only has the closing tag: everything up to the last </think> is thinking then too."""
    text = THINK_BLOCK.sub("", text)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


def thinking_unfinished(text):
    """True when a <think> block opens and never closes: the reply ran out of tokens while still thinking."""
    last_open = text.rfind("<think>")
    return last_open != -1 and text.find("</think>", last_open) == -1


def mask_secret(text, secret):
    """Replaces every copy of the key in text, so it can never reach the screen, a report or the tally.
    Very short placeholder keys (some servers accept any word, like "none") are left alone: hiding them would
    garble ordinary words in answers, and they protect nothing."""
    if not secret or not text or len(secret) < 8:
        return text
    return text.replace(secret, "[key hidden]")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would send the key to wherever the server points, and turn a POST into a
    GET. The user is told the new address instead, and can put it in base_url if they trust it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


def _error_detail(body):
    """The server's own error message, if its reply carries one (OpenAI, llama.cpp, Ollama and vLLM shapes)."""
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, AttributeError):
        text = body.decode("utf-8", errors="replace").strip() if isinstance(body, bytes) else ""
        return " ".join(text.split())[:300]
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]  # Google's APIs can wrap the error in a one-item list
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        err = err.get("message") or err.get("type")
    if err is None and isinstance(data, dict):
        err = data.get("message") or data.get("detail")
    return " ".join(str(err).split())[:300] if err else ""


class Client:
    def __init__(self, settings, opener=None, sleep=time.sleep):
        self.s = settings
        self._opener = opener or _OPENER.open
        self._context = None
        self._sleep = sleep
        # (folder, server name): where this server's requests are noted for the window's Models tab
        # (server_activity.py). The pool and make_client set it; None notes nothing.
        self.activity = None

    # ------------------------------------------------------------------ http
    def _headers(self):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.s.api_key:
            h["Authorization"] = "Bearer " + self.s.api_key
        return h

    def _get_json(self, url, timeout=10):
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        with self._opener(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    # --------------------------------------------------------------- context
    def context_tokens(self):
        """The server's context window: config value, else llama.cpp /props, else /v1/models metadata, else fallback."""
        if self.s.context_tokens:
            return self.s.context_tokens
        if self.s.backend_kind:
            # A program or an MCP tool has no address to ask: its window is whatever the settings say.
            return self.s.fallback_context_tokens
        if self._context:
            return self._context
        root = self.s.server_root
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
                # The entry for our model first, then a loaded one (servers like Garlic LLM list models that
                # aren't running), then the rest.
                listed.sort(key=lambda m: (m.get("id") != self.s.model if self.s.model else True,
                                           m.get("loaded") is False))
                for m in listed:
                    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
                    # Only values that describe the RUNNING server (vLLM's max_model_len, a server's n_ctx,
                    # Garlic LLM's context_length). n_ctx_train (what the model was trained with) is often larger
                    # than the server allows.
                    found = m.get("max_model_len") or meta.get("n_ctx") or m.get("context_length")
                    if isinstance(found, int) and found > 0:
                        break
                    found = None
            except (*NETWORK_ERRORS, ValueError, AttributeError):
                pass
        self._context = int(found) if found else self.s.fallback_context_tokens
        return self._context

    def prompt_budget(self, max_reply_tokens=None):
        reply = max_reply_tokens or self.s.max_reply_tokens
        return max(0, self.context_tokens() - reply - self.s.safety_margin_tokens)

    def check_size(self, messages, max_reply_tokens=None):
        """Raises PromptTooLarge instead of sending something the server would refuse or truncate."""
        text = "".join(m.get("content", "") for m in messages)
        # Each message also costs a few tokens of formatting (role markers) in the model's chat template.
        est = estimate_tokens(text, self.s.chars_per_token) + 8 * len(messages)
        budget = self.prompt_budget(max_reply_tokens)
        if budget <= 0:
            raise PromptTooLarge(est, 0)
        if est > budget or (self.s.max_input_chars and len(text) > self.s.max_input_chars):
            raise PromptTooLarge(est, budget)
        return est

    # ------------------------------------------------------------------ chat
    @property
    def where(self):
        """Where questions go, for logs and messages: the chat address, or a backend's safe label (README 9d)."""
        return backends.label(self.s.backend) if self.s.backend_kind else self.s.chat_url

    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        """chat_once, with one log line per request: where it went, how big, how long, how it ended. The question
        and the answer are only logged with debug on."""
        log = logs.get("client")
        size = sum(len(m.get("content") or "") for m in messages) if isinstance(messages, list) else len(messages)
        started = time.monotonic()
        noted = self._note_start(messages)
        try:
            answer, seconds = self._chat_with_retries(log, size, started, messages, max_tokens, temperature,
                                                      reasoning_effort, enable_thinking)
        except PromptTooLarge:
            self._note_end(noted, forget=True)      # never sent: a pool asks the next server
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
        server_activity.finished(folder, name, request_id, answer=answer, error=error, keys=(self.s.api_key,),
                                 forget=forget)

    def _chat_with_retries(self, log, size, started, messages, max_tokens, temperature, reasoning_effort,
                           enable_thinking):
        """chat_once, sent again (`retries` times) after an HTTP 503 or a dropped connection."""
        tries = 0
        while True:
            try:
                answer, seconds = self.chat_once(messages, max_tokens, temperature, reasoning_effort,
                                                 enable_thinking)
                break
            except ServerUnavailable as e:
                if not e.retryable or tries >= max(0, int(getattr(self.s, "retries", 0) or 0)):
                    log.warning(f"request to {self.where} failed after {time.monotonic() - started:.1f} s "
                                f"({size} characters in): {type(e).__name__}: {e}")
                    raise
                tries += 1
                wait = min(30, e.retry_after or RETRY_PAUSE)
                log.info(f"request to {self.where}: {e}; sending it again in {wait} s (retry {tries} of "
                         f"{self.s.retries})")
                self._sleep(wait)
            except Exception as e:
                log.warning(f"request to {self.where} failed after {time.monotonic() - started:.1f} s "
                            f"({size} characters in): {type(e).__name__}: {e}")
                raise
        return answer, seconds

    def reply_tokens(self, max_tokens=None, enable_thinking=None):
        """The max_tokens actually sent: the answer's own tokens, plus thinking_tokens on a server that thinks first
        (its thinking counts against max_tokens on most servers, so without the extra room it never gets to answer)."""
        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking
        extra = self.s.thinking_tokens if switch != "off" else 0
        return (max_tokens or self.s.max_reply_tokens) + extra

    def chat_once(self, messages, max_tokens=None, temperature=None, reasoning_effort=None, enable_thinking=None):
        """Returns (answer_text, seconds). Raises LLMError on any failure, PromptTooLarge before sending.
        reasoning_effort: this call's thinking setting; None uses the settings file's. enable_thinking: "on", "off"
        or "" (leave it to the server) for this call; None uses the settings file's."""
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking
        if enable_thinking is None and reasoning_effort and self.s.enable_thinking:
            # This call's own think choice ("Think harder", --think) also flips a server that thinks by its
            # template switch: none = off, any effort = on.
            switch = "off" if reasoning_effort == "none" else "on"
        max_tokens = self.reply_tokens(max_tokens, switch)
        self.check_size(messages, max_tokens)
        if self.s.backend_kind:
            return self._ask_backend(messages, max_tokens)
        body = {"messages": messages, "max_tokens": max_tokens,
                "temperature": self.s.temperature if temperature is None else temperature}
        if self.s.model:
            body["model"] = self.s.model
        for name in ("top_p", "top_k", "presence_penalty"):     # sampling extras: only when set (0 = the server's)
            if getattr(self.s, name, 0):
                body[name] = getattr(self.s, name)
        effort = self.s.reasoning_effort if reasoning_effort is None else reasoning_effort
        if effort:
            body["reasoning_effort"] = effort    # only when set: see docs/LOCAL-LLMS.md, thinking
        if switch in ("on", "off"):
            # The model's own chat template switch (llama.cpp's llama-server, Garlic LLM, vLLM and others pass it to
            # the template; Qwen3-style models read enable_thinking). Only sent when set, like reasoning_effort.
            body["chat_template_kwargs"] = {"enable_thinking": switch == "on"}
        req = urllib.request.Request(self.s.chat_url, data=json.dumps(body).encode("utf-8"),
                                     headers=self._headers(), method="POST")
        started = time.monotonic()
        key = self.s.api_key
        try:
            with self._opener(req, timeout=self.s.timeout_seconds) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                where = e.headers.get("Location", "another address") if e.headers else "another address"
                raise LLMError(f"the server redirected to {mask_secret(where, key)} (HTTP {e.code}); if that's "
                               "right, put it in base_url. Redirects aren't followed, so your key stays with "
                               "the server you chose") from None
            raw_error = e.read() if e.fp else b""
            detail = mask_secret(_error_detail(raw_error), key)
            if e.code in (429, 502, 503, 504):
                raise ServerUnavailable(f"HTTP {e.code} from the server (busy, still loading a model, or rate "
                                        "limited)" + (f": {detail}" if detail else ""),
                                        retry_after_seconds(e.headers) if e.headers else None,
                                        retryable=e.code == 503) from None
            if e.code == 400 and any(c.encode() in raw_error for c in TOO_LARGE_CODES):
                # Our size estimate said it fits, the server's own count says it doesn't: the text has more tokens
                # per character than chars_per_token assumes (code and non-English text often do).
                raise PromptTooLarge(0, 0, "the server says the question doesn't fit its context window. Lower "
                                     "chars_per_token (for example to 2.5) so the size check is stricter, or "
                                     "send less" + (f": {detail}" if detail else "")) from None
            hint = {401: " (the key is missing or wrong)", 403: " (the key is missing or wrong)",
                    404: " (wrong address or model name? check base_url, and model against the server's model list)",
                    413: " (the question is too big for the server)"}.get(e.code, "")
            raise LLMError(f"HTTP {e.code} from the server{hint}" + (f": {detail}" if detail else "")) from None
        except (TimeoutError, socket.timeout):
            raise ServerTimedOut(f"the server didn't answer within {self.s.timeout_seconds} s; it may be busy or "
                                 "slow. Raise timeout_seconds, or lower max_reply_tokens") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise ServerTimedOut(f"the server didn't answer within {self.s.timeout_seconds} s") from None
            if isinstance(e.reason, DROPPED):
                raise ServerUnavailable(f"the server dropped the connection ({type(e.reason).__name__})",
                                        retryable=True) from None
            raise ServerUnavailable(f"could not reach the server ({type(e.reason).__name__}): is it running, "
                                    "and is base_url right?") from None
        except DROPPED as e:
            raise ServerUnavailable(f"the server dropped the connection ({type(e).__name__})", retryable=True) from None
        except (OSError, http.client.HTTPException) as e:
            raise ServerUnavailable(f"the connection failed ({type(e).__name__}); is base_url the right address and "
                           "port?") from None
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
                raise ReplyCutOff(f"the model used all {max_tokens} reply tokens before answering (models that "
                                  "think first need more); raise max_reply_tokens or --max-tokens, or turn "
                                  "thinking down (reasoning_effort, docs/LOCAL-LLMS.md section 10)")
            raise LLMError("the reply was empty")
        if cut_off:
            # finish_reason "length" with some text: the answer stops mid-sentence (or mid-code). On most servers,
            # thinking returned in a separate reasoning_content field counts against max_tokens too, so this is a
            # usual way a thinking model fails. A half answer is never passed on as a whole one.
            raise ReplyCutOff(f"the answer was cut off: the model reached its limit of {max_tokens} reply "
                              "tokens mid-answer (on most servers thinking counts too); raise max_reply_tokens or "
                              "--max-tokens, or turn thinking down (reasoning_effort, docs/LOCAL-LLMS.md section 10)")
        return mask_secret(answer, self.s.api_key), seconds

    def _ask_backend(self, messages, max_tokens):
        """A cmd: program or an mcp: tool answers instead of a server (README section 9d). It gets the whole
        conversation as one text; max_tokens, temperature and the thinking switches are the program's own business."""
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
