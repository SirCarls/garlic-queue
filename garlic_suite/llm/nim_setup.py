#!/usr/bin/env python3
"""nim_setup_manager.py — Easy, Safe, Robust NVIDIA NIM Setup & Client Manager.

Follows the unified Garlic Suite design standard:
  - Portable & zero-PATH / zero-Registry (folder-local or user-private 0600 key storage).
  - Fail-closed safety: disabled by default (remote_apis_enabled = False), obeys
    SuiteKillSwitch (SUITE_OFF.flag / GARLIC_SUITE_OFF=1), HTTPS-only allowlist
    (integrate.api.nvidia.com), O_NOFOLLOW atomic writes, and nvapi-* log redaction.
  - Robust 2026 NVIDIA NIM handling:
      * Live GET /v1/models discovery & caching (avoids retired 404/410 model IDs
        like EOL deepseek-ai/deepseek-r1 or dropped nemotron-70b presets).
      * Explicit diagnostics for HTTP 400 (tools unsupported on model), 401 (bad key
        or stray whitespace), 402 (credits exhausted), 403 (Public API Endpoints
        permission missing), 404/410 (retired/missing model), 429 (40 RPM cap), and
        500/502/503/504 (transient upstream timeout).
      * Client-side request pacing (max_concurrency=1, min_interval_sec=2.0) +
        bounded Retry-After exponential backoff + automatic failover signal to
        local LAN / PS4 workers.
      * Dual-mode support: Hosted NVIDIA NIM (HTTPS) OR Local NIM container
        (http://127.0.0.1:8000/v1).
  - Preserves 100% raw-math passthrough (ORACLE_EXEC without rigor/keep/avoid).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

NIM_HOSTED_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_LOCAL_BASE_URL = "http://127.0.0.1:8000/v1"
ALLOWED_REMOTE_NIM_HOSTS: frozenset[str] = frozenset({"integrate.api.nvidia.com"})
ALLOWED_LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
RETRYABLE_HTTP_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
RETIRED_OR_MISSING_CODES: frozenset[int] = frozenset({404, 410})
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

_SECRET_RE = re.compile(r"\b(nvapi-[A-Za-z0-9_-]{6,}|sk-[A-Za-z0-9_-]{6,})\b")
_BEARER_RE = re.compile(r"(?i)(Authorization\s*:\s*Bearer\s+)([^\s\"',;]+)")
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

# Curated fallback hints only — live /v1/models always takes precedence.
RECOMMENDED_NIM_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "meta/llama-3.3-70b-instruct",
        "label": "Llama 3.3 70B Instruct (General + Tool Calling)",
        "context_tokens": 32768,
        "reply_tokens": 2048,
        "supports_tools": True,
    },
    {
        "id": "qwen/qwen2.5-coder-32b-instruct",
        "label": "Qwen 2.5 Coder 32B Instruct (Chat-Only Code, No Tools)",
        "context_tokens": 32768,
        "reply_tokens": 2048,
        "supports_tools": False,
    },
    {
        "id": "qwen/qwen3-coder-480b-a35b-instruct",
        "label": "Qwen3 Coder 480B MoE (Heavy Code — Uses More Credits)",
        "context_tokens": 32768,
        "reply_tokens": 2048,
        "supports_tools": True,
    },
)

KNOWN_RETIRED_MODELS: frozenset[str] = frozenset({
    "deepseek-ai/deepseek-r1",
    "nvidia/llama-3.1-nemotron-70b-instruct",
})


def mask_secrets(text: str) -> str:
    """Scrub nvapi-*, sk-*, and Bearer headers from logs and error messages."""
    s = _SECRET_RE.sub("[REDACTED_KEY]", str(text or ""))
    return _BEARER_RE.sub(r"\1[REDACTED_KEY]", s)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks cleanly."""
    return _THINK_RE.sub("", str(text or "")).strip()


def is_raw_math_passthrough(job: Mapping[str, Any] | None) -> bool:
    """True when an ORACLE_EXEC job has no rigor/keep/avoid constraints."""
    if not isinstance(job, Mapping):
        return True
    has_rigor = job.get("rigor") is not None and str(job.get("rigor", "")).strip() != ""
    return not (has_rigor or bool(job.get("keep")) or bool(job.get("avoid")))


def check_kill_switch(sentinel_path: Path | None = None) -> tuple[bool, str]:
    """Fail-closed check of GARLIC_SUITE_OFF env var or SUITE_OFF.flag sentinel."""
    env_val = os.environ.get("GARLIC_SUITE_OFF", "").strip().lower()
    if env_val in {"1", "true", "yes", "on", "off", "stop"}:
        return True, f"GARLIC_SUITE_OFF={env_val}"
    if sentinel_path is None:
        base = (
            Path(os.environ["APPDATA"]) / "garlic-queue"
            if os.name == "nt" and os.environ.get("APPDATA")
            else Path.home() / ".config" / "garlic-queue"
        )
        sentinel_path = base / "SUITE_OFF.flag"
    if sentinel_path.is_file() and not sentinel_path.is_symlink():
        return True, f"Master OFF flag present: {sentinel_path.name}"
    return False, "ready"


def atomic_write_text(path: Path, content: str, *, mode: int = 0o600) -> Path:
    """Symlink-safe (O_NOFOLLOW) atomic write with fsync."""
    path = Path(path).expanduser()
    if path.is_symlink():
        raise RuntimeError(f"Refusing to write through symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def validate_nim_key_format(raw_key: str) -> tuple[bool, str, str]:
    """Normalize whitespace and check nvapi-* prefix without echoing the key."""
    cleaned = "".join((raw_key or "").split())
    if not cleaned:
        return False, "", "API key is empty."
    if not cleaned.startswith("nvapi-"):
        return False, cleaned, "NVIDIA NIM keys start with 'nvapi-'. Check build.nvidia.com -> API Keys."
    if len(cleaned) < 20:
        return False, cleaned, "API key looks truncated (too short)."
    return True, cleaned, "Key format looks valid (nvapi-***)."


def validate_nim_base_url(base_url: str, *, remote_apis_enabled: bool) -> tuple[bool, str, str]:
    """Allow either local NIM container (loopback) or allowlisted HTTPS NIM (opt-in)."""
    raw = (base_url or "").strip().rstrip("/")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    scheme = (parsed.scheme or "").lower()
    if parsed.username or parsed.password:
        return False, "blocked", "URLs with embedded credentials are forbidden."
    if host in ALLOWED_LOCAL_HOSTS and scheme in {"http", "https"}:
        return True, "local_nim", f"Local NIM endpoint allowed ({raw})."
    if scheme != "https":
        return False, "blocked", "Hosted NVIDIA NIM requires https:// (plain http:// is blocked)."
    if host not in ALLOWED_REMOTE_NIM_HOSTS:
        return False, "blocked", f"Host {host!r} is not in the NVIDIA NIM allowlist."
    if not remote_apis_enabled:
        return False, "blocked", "Remote cloud APIs are OFF by default (enable remote_apis_enabled explicitly)."
    return True, "remote_nim", f"Hosted NVIDIA NIM allowed ({raw})."


def diagnose_nim_http_error(code: int, body_text: str, model: str = "") -> dict[str, Any]:
    """Turn raw NIM HTTP errors into actionable, secret-free guidance."""
    safe_body = mask_secrets(body_text)[:300]
    if code == 400:
        hint = (
            f"Bad request for model {model!r}. If tools were sent, note that some NIM models "
            "(such as qwen/qwen2.5-coder-32b-instruct) reject OpenAI 'tools' — set supports_tools=False."
        )
        return {"status": "bad_request", "http_code": 400, "retryable": False, "failover_local": False, "advice": hint, "detail": safe_body}
    if code == 401:
        return {
            "status": "auth_error",
            "http_code": 401,
            "retryable": False,
            "failover_local": True,
            "advice": "Invalid or expired nvapi- key (check for stray spaces or regenerate at build.nvidia.com).",
            "detail": safe_body,
        }
    if code == 402:
        return {
            "status": "credits_exhausted",
            "http_code": 402,
            "retryable": False,
            "failover_local": True,
            "advice": "NVIDIA NIM free credits are exhausted. Check build.nvidia.com/account/usage or fail over to local LLMs.",
            "detail": safe_body,
        }
    if code == 403:
        return {
            "status": "forbidden_org_permission",
            "http_code": 403,
            "retryable": False,
            "failover_local": True,
            "advice": "HTTP 403 Forbidden: key may work on /v1/models but lack 'Public API Endpoints' permission on your NVIDIA Developer org.",
            "detail": safe_body,
        }
    if code in RETIRED_OR_MISSING_CODES:
        return {
            "status": "model_retired_or_missing",
            "http_code": code,
            "retryable": False,
            "failover_local": True,
            "advice": f"Model {model!r} returned HTTP {code} (retired/EOL or not in catalog). Click 'Fetch Live Models' (/v1/models) to pick an active model.",
            "detail": safe_body,
        }
    if code == 429:
        return {
            "status": "rate_limited",
            "http_code": 429,
            "retryable": True,
            "failover_local": True,
            "advice": "HTTP 429 rate limit (~40 RPM on free NIM). Pacing will back off automatically or fall back to local LAN/PS4 workers.",
            "detail": safe_body,
        }
    if code in {500, 502, 503, 504}:
        return {
            "status": "upstream_transient",
            "http_code": code,
            "retryable": True,
            "failover_local": True,
            "advice": f"Transient NVIDIA NIM server error (HTTP {code}). Retrying with backoff or failing over to local servers.",
            "detail": safe_body,
        }
    return {
        "status": "http_error",
        "http_code": code,
        "retryable": False,
        "failover_local": True,
        "advice": f"Unexpected HTTP {code} from NVIDIA NIM.",
        "detail": safe_body,
    }


@dataclass
class NimConfig:
    enabled: bool = False  # Fail-closed OFF by default
    remote_apis_enabled: bool = False
    mode: str = "hosted"  # "hosted" | "local_container"
    base_url: str = NIM_HOSTED_BASE_URL
    model: str = "meta/llama-3.3-70b-instruct"
    fallback_models: list[str] = field(default_factory=lambda: ["qwen/qwen2.5-coder-32b-instruct"])
    supports_tools: bool = True
    context_tokens: int = 32768
    reply_tokens: int = 2048
    timeout_sec: float = 90.0
    max_concurrency: int = 1
    min_request_interval_sec: float = 2.0  # Stays safely under 40 RPM (~30 RPM max)
    api_key_env: str = "NVIDIA_API_KEY"
    api_key_file: str = ""
    strip_think: bool = True
    cached_models: list[str] = field(default_factory=list)
    cached_models_ts: float = 0.0


class NimSetupManager:
    """Unified, portable manager for NIM setup, key storage, live catalog, and paced calls."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        keys_dir: Path | str | None = None,
        sentinel_path: Path | None = None,
        opener: Callable[..., Any] = urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.config_path = self.data_dir / "nim_config.json"
        self.keys_dir = (
            Path(keys_dir).expanduser().resolve()
            if keys_dir is not None
            else self.data_dir / "secrets"
        )
        self.default_key_path = self.keys_dir / "nvidia_nim.key"
        self.sentinel_path = sentinel_path
        self._opener = opener
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._pace_lock = threading.Lock()
        self._last_request_t = 0.0
        self.config = self.load_config()

    def load_config(self) -> NimConfig:
        if self.config_path.is_file() and not self.config_path.is_symlink():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                valid = {k: v for k, v in raw.items() if k in NimConfig.__dataclass_fields__}
                return NimConfig(**valid)
            except (OSError, ValueError, TypeError):
                pass
        return NimConfig(api_key_file=str(self.default_key_path))

    def save_config(self, cfg: NimConfig | None = None) -> Path:
        if cfg is not None:
            self.config = cfg
        payload = asdict(self.config)
        # Never allow raw secrets in nim_config.json
        for k, v in list(payload.items()):
            if isinstance(v, str) and "nvapi-" in v:
                raise ValueError(f"Refusing to persist raw API key inside {self.config_path.name} (field {k})")
        return atomic_write_text(self.config_path, json.dumps(payload, indent=2, sort_keys=True) + "\n", mode=0o600)

    def save_api_key(self, raw_key: str) -> tuple[bool, str, Path | None]:
        ok, cleaned, msg = validate_nim_key_format(raw_key)
        if not ok:
            return False, msg, None
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(self.keys_dir, 0o700)
            except OSError:
                pass
        dest = atomic_write_text(self.default_key_path, cleaned + "\n", mode=0o600)
        self.config.api_key_file = str(dest)
        self.save_config()
        return True, f"Saved NVIDIA NIM key privately to {dest.name} (chmod 600).", dest

    def load_api_key(self) -> str:
        candidates = [self.config.api_key_file, str(self.default_key_path)]
        for c in candidates:
            if not c:
                continue
            p = Path(c).expanduser()
            if p.is_file() and not p.is_symlink():
                val = "".join(p.read_text(encoding="utf-8").split())
                if val:
                    return val
        for env_name in (self.config.api_key_env, "NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"):
            if env_name:
                val = "".join(os.environ.get(env_name, "").split())
                if val:
                    return val
        return ""

    def render_garlic_queue_toml_snippet(self) -> str:
        """Render a secret-free [servers.nvidia_nim] block for garlic-queue settings.toml."""
        lines = [
            "# Paced optional NVIDIA NIM fallback (keep local LAN/PS4 servers above this in server_order)",
            "[servers.nvidia_nim]",
            f'kind = "{"nvidia_nim" if self.config.mode == "hosted" else "nim_local"}"',
            f"enabled = {'true' if self.config.enabled else 'false'}",
            f"base_url = {json.dumps(self.config.base_url)}",
            f"model = {json.dumps(self.config.model)}",
            f"api_key_env = {json.dumps(self.config.api_key_env)}",
            f"api_key_file = {json.dumps(self.config.api_key_file)}",
            f"max_concurrency = {int(self.config.max_concurrency)}",
            f"min_request_interval_seconds = {float(self.config.min_request_interval_sec):.1f}",
            f"timeout_seconds = {int(self.config.timeout_sec)}",
            f"supports_tools = {'true' if self.config.supports_tools else 'false'}",
        ]
        return "\n".join(lines) + "\n"

    def _enforce_pacing(self) -> None:
        interval = max(0.0, float(self.config.min_request_interval_sec))
        if interval <= 0:
            return
        with self._pace_lock:
            now = self._clock()
            if self._last_request_t > 0:
                wait = interval - (now - self._last_request_t)
                if wait > 0:
                    self._sleep(wait)
            self._last_request_t = self._clock()

    def _preflight(self) -> tuple[bool, dict[str, Any] | None]:
        off, reason = check_kill_switch(self.sentinel_path)
        if off:
            return False, {"ok": False, "status": "suite_off", "error": f"Master OFF active: {reason}"}
        if not self.config.enabled:
            return False, {"ok": False, "status": "disabled", "error": "NVIDIA NIM is disabled (opt-in OFF by default)."}
        ok_url, scope, url_msg = validate_nim_base_url(
            self.config.base_url,
            remote_apis_enabled=self.config.remote_apis_enabled,
        )
        if not ok_url:
            return False, {"ok": False, "status": "blocked_network", "error": url_msg}
        key = self.load_api_key()
        if scope == "remote_nim" and not key:
            return False, {
                "ok": False,
                "status": "missing_key",
                "error": "No NVIDIA NIM API key found. Save an nvapi- key or set NVIDIA_API_KEY.",
            }
        return True, {"scope": scope, "api_key": key}

    def fetch_live_models(self, *, ttl_sec: float = 900.0, force: bool = False) -> dict[str, Any]:
        """Query GET /v1/models so users pick live catalog IDs instead of retired 404/410 presets."""
        ok, pre = self._preflight()
        if not ok:
            return pre or {"ok": False, "status": "blocked"}
        assert pre is not None
        now = time.time()
        if not force and self.config.cached_models and (now - self.config.cached_models_ts) < ttl_sec:
            return {"ok": True, "cached": True, "models": list(self.config.cached_models)}

        url = self.config.base_url.rstrip("/") + "/models"
        headers = {"Accept": "application/json"}
        if pre["api_key"]:
            headers["Authorization"] = f"Bearer {pre['api_key']}"
        req = Request(url, headers=headers, method="GET")
        try:
            with self._opener(req, timeout=min(30.0, float(self.config.timeout_sec))) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            data = json.loads(raw)
            ids = sorted({str(m.get("id", "")).strip() for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")})
            self.config.cached_models = ids
            self.config.cached_models_ts = now
            self.save_config()
            return {"ok": True, "cached": False, "count": len(ids), "models": ids}
        except HTTPError as exc:
            body = exc.read(4096).decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            diag = diagnose_nim_http_error(exc.code, body, self.config.model)
            return {"ok": False, **diag}
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            return {"ok": False, "status": "network_error", "error": mask_secrets(str(exc))}

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """Send a paced, retry-hardened chat request with automatic retired-model fallback."""
        ok, pre = self._preflight()
        if not ok:
            return pre or {"ok": False, "status": "blocked"}
        assert pre is not None

        candidates = [model or self.config.model] + [
            m for m in self.config.fallback_models if m and m != (model or self.config.model)
        ]
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if pre["api_key"]:
            headers["Authorization"] = f"Bearer {pre['api_key']}"

        last_err: dict[str, Any] = {"ok": False, "status": "unknown", "error": "No models attempted"}
        for target_model in candidates:
            payload: dict[str, Any] = {
                "model": target_model,
                "messages": messages,
                "temperature": float(temperature),
                "max_tokens": min(self.config.reply_tokens, max(16, int(max_tokens))) if max_tokens else self.config.reply_tokens,
                "stream": False,
            }
            if tools and self.config.supports_tools:
                payload["tools"] = tools

            req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            for attempt in range(max_retries + 1):
                off, reason = check_kill_switch(self.sentinel_path)
                if off:
                    return {"ok": False, "status": "suite_off", "error": f"Master OFF triggered: {reason}"}
                self._enforce_pacing()
                try:
                    with self._opener(req, timeout=float(self.config.timeout_sec)) as resp:
                        raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
                    parsed = json.loads(raw)
                    choices = parsed.get("choices") or []
                    msg = (choices[0].get("message") or {}) if (choices and isinstance(choices[0], dict)) else {}
                    text = str(msg.get("content") or "")
                    if self.config.strip_think:
                        text = strip_thinking(text)
                    return {
                        "ok": True,
                        "status": "ok",
                        "model": target_model,
                        "scope": pre["scope"],
                        "text": text,
                        "reasoning_content": str(msg.get("reasoning_content") or ""),
                    }
                except HTTPError as exc:
                    body = exc.read(4096).decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
                    diag = diagnose_nim_http_error(exc.code, body, target_model)
                    last_err = {"ok": False, "model": target_model, **diag}
                    if exc.code in RETRYABLE_HTTP_CODES and attempt < max_retries:
                        retry_after = 0.0
                        try:
                            retry_after = float(exc.headers.get("Retry-After", "0") or 0)
                        except (AttributeError, ValueError, TypeError):
                            retry_after = 0.0
                        backoff = min(30.0, max(retry_after, float(2 ** attempt)))
                        self._sleep(backoff)
                        continue
                    if exc.code in RETIRED_OR_MISSING_CODES:
                        break  # Try next fallback model automatically
                    return last_err
                except (URLError, TimeoutError, OSError, ValueError) as exc:
                    last_err = {"ok": False, "status": "network_error", "model": target_model, "failover_local": True, "error": mask_secrets(str(exc))}
                    if attempt < max_retries:
                        self._sleep(min(10.0, float(2 ** attempt)))
                        continue
                    return last_err
        return last_err

    def doctor(self, *, run_live_probe: bool = False) -> dict[str, Any]:
        """One-call diagnostic report with ONE clear next step (safe read-only unless run_live_probe=True)."""
        off, reason = check_kill_switch(self.sentinel_path)
        key = self.load_api_key()
        key_ok, _, key_msg = validate_nim_key_format(key) if key else (False, "", "No API key configured.")
        url_ok, scope, url_msg = validate_nim_base_url(
            self.config.base_url,
            remote_apis_enabled=self.config.remote_apis_enabled,
        )
        warnings: list[str] = []
        if self.config.model in KNOWN_RETIRED_MODELS:
            warnings.append(f"Selected model {self.config.model!r} is retired/EOL on NIM; switch via /v1/models.")
        if self.config.model == "qwen/qwen2.5-coder-32b-instruct" and self.config.supports_tools:
            warnings.append("qwen/qwen2.5-coder-32b-instruct rejects OpenAI 'tools' on NIM; set supports_tools=False.")

        report: dict[str, Any] = {
            "ok": (not off) and self.config.enabled and url_ok and (scope == "local_nim" or key_ok),
            "kill_switch_off": off,
            "kill_switch_reason": reason,
            "enabled": self.config.enabled,
            "remote_apis_enabled": self.config.remote_apis_enabled,
            "scope": scope,
            "url_ok": url_ok,
            "url_message": url_msg,
            "key_present": bool(key),
            "key_ok": key_ok,
            "key_message": key_msg,
            "model": self.config.model,
            "warnings": warnings,
        }
        if run_live_probe and report["ok"]:
            models_res = self.fetch_live_models(force=True)
            report["models_probe"] = {"ok": models_res.get("ok"), "count": models_res.get("count", 0), "status": models_res.get("status", "ok")}
            chat_res = self.chat([{"role": "user", "content": "Reply with OK"}], max_tokens=16, max_retries=0)
            report["chat_probe"] = {"ok": chat_res.get("ok"), "status": chat_res.get("status"), "advice": chat_res.get("advice", "")}
            report["ok"] = bool(models_res.get("ok") and chat_res.get("ok"))
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe, portable NVIDIA NIM setup & diagnostics.")
    parser.add_argument("--data-dir", default="./local_llm_data", help="Portable folder-local config directory")
    parser.add_argument("--doctor", action="store_true", help="Run read-only NIM health check")
    parser.add_argument("--live-probe", action="store_true", help="Also probe live /v1/models and 1-token chat")
    parser.add_argument("--print-toml", action="store_true", help="Print secret-free [servers.nvidia_nim] snippet")
    args = parser.parse_args(argv)
    mgr = NimSetupManager(args.data_dir)
    if args.print_toml:
        print(mgr.render_garlic_queue_toml_snippet())
        return 0
    res = mgr.doctor(run_live_probe=args.live_probe)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
