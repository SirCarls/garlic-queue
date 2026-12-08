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

from . import logs

# Everything a broken or wrong server can make urllib raise. http.client.HTTPException covers a server on the
# wrong port that doesn't speak HTTP at all (BadStatusLine and friends).
NETWORK_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException)

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMError(RuntimeError):
    pass


class ServerUnavailable(LLMError):
    """The server can't be reached or says it's busy (connection refused, HTTP 429/502/503/504): nothing is wrong
    with the job itself, so the queue waits and tries again instead of counting a failure. retry_after: the seconds
    the server asked us to wait (its Retry-After header), or None."""

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_after_seconds(headers):
    """The Retry-After header as whole seconds (1..600), or None. HTTP dates and nonsense are ignored."""
    try:
        value = int(str(headers.get("Retry-After", "")).strip())
    except (AttributeError, ValueError):
        return None
    return min(600, max(1, value))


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
    def __init__(self, settings, opener=None):
        self.s = settings
        self._opener = opener or _OPENER.open
        self._context = None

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
    def chat(self, messages, max_tokens=None, temperature=None, reasoning_effort=None):
        """chat_once, with one log line per request: where it went, how big, how long, how it ended. The question
        and the answer are only logged with debug on."""
        log = logs.get("client")
        size = sum(len(m.get("content") or "") for m in messages) if isinstance(messages, list) else len(messages)
        started = time.monotonic()
        try:
            answer, seconds = self.chat_once(messages, max_tokens, temperature, reasoning_effort)
        except Exception as e:
            log.warning(f"request to {self.s.chat_url} failed after {time.monotonic() - started:.1f} s "
                        f"({size} characters in): {type(e).__name__}: {e}")
            raise
        log.info(f"request to {self.s.chat_url}: {size} characters in, {len(answer)} out, {seconds:.1f} s")
        if log.isEnabledFor(logging.DEBUG):
            log.debug(f"question: {str(messages)[:4000]}")
            log.debug(f"answer: {answer[:4000]}")
        return answer, seconds

    def chat_once(self, messages, max_tokens=None, temperature=None, reasoning_effort=None):
        """Returns (answer_text, seconds). Raises LLMError on any failure, PromptTooLarge before sending.
        reasoning_effort: this call's thinking setting; None uses the settings file's."""
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        max_tokens = max_tokens or self.s.max_reply_tokens
        self.check_size(messages, max_tokens)
        body = {"messages": messages, "max_tokens": max_tokens,
                "temperature": self.s.temperature if temperature is None else temperature}
        if self.s.model:
            body["model"] = self.s.model
        effort = self.s.reasoning_effort if reasoning_effort is None else reasoning_effort
        if effort:
            body["reasoning_effort"] = effort    # only when set: see docs/LOCAL-LLMS.md, thinking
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
                                        retry_after_seconds(e.headers) if e.headers else None) from None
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
            raise LLMError(f"the server didn't answer within {self.s.timeout_seconds} s; it may be busy or slow. "
                           "Raise timeout_seconds, or lower max_reply_tokens") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise LLMError(f"the server didn't answer within {self.s.timeout_seconds} s") from None
            raise ServerUnavailable(f"could not reach the server ({type(e.reason).__name__}): is it running, "
                                    "and is base_url right?") from None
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
