"""Unified Local LLM (PS4 Garlic-LLM / llama.cpp / Ollama / LM Studio) + NVIDIA NIM Router."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, asdict
from typing import Any, Callable


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass
class LlmEndpoint:
    name: str
    provider: str  # ps4_garlic_llm | llama_cpp | ollama | lm_studio | nvidia_nim | openai_compat
    base_url: str
    model: str = ""
    api_key_env: str = ""  # Store ONLY env var name, never raw key in config!
    context_tokens: int = 8192  # hard_context_limit (probed live from /v1/models when available)
    soft_prompt_budget_tokens: int = 4096  # avoids 8-23 min base-PS4 prefill stalls while allowing valid diffs
    enable_thinking: bool | None = None
    timeout_sec: int = 120
    priority: int = 10
    offline_only: bool = False


DEFAULT_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "ps4_garlic_llm": {
        "base_url": "http://<ps4-lan-ip>:8080/v1",
        "model": "",  # Leave blank on multi-model PS4 installs unless switching intentionally
        "context_tokens": 65536,  # Live /v1/models reports 65536 (9B w/ 2nd block), 32768, or 8192
        "soft_prompt_budget_tokens": 4096,
        "enable_thinking": False,
        "timeout_sec": 1800,
        "offline_only": True,
        "note": "Single foreground request slot; handles 503 busy/model_loading; use Ps4GarlicWikiRelay for Wikipedia-only lookup.",
    },
    "llama_cpp_local": {
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "local",
        "context_tokens": 8192,
        "soft_prompt_budget_tokens": 6144,
        "timeout_sec": 300,
        "offline_only": True,
    },
    "ollama_local": {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5-coder:7b",
        "context_tokens": 8192,
        "soft_prompt_budget_tokens": 6144,
        "timeout_sec": 300,
        "offline_only": True,
    },
    "nvidia_nim": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "model": "meta/llama-3.3-70b-instruct",
        "api_key_env": "NVIDIA_API_KEY",
        "context_tokens": 32768,
        "soft_prompt_budget_tokens": 16384,
        "timeout_sec": 90,
        "offline_only": False,
        "note": "Optional cloud API (OFF by default). Handles HTTP 404/410 EOL models & 429/5xx failover.",
    },
}


class LlmRouter:
    """Routes chat completions across prioritized local & optional NIM endpoints with safe failover."""

    def __init__(
        self,
        endpoints: list[LlmEndpoint] | None = None,
        *,
        opener: Callable[..., Any] = urllib.request.urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.endpoints = sorted(endpoints or [], key=lambda e: e.priority)
        self._opener = opener
        self._sleep = sleep_fn

    @staticmethod
    def strip_thinking(text: str) -> str:
        return _THINK_RE.sub("", text or "").strip()

    @staticmethod
    def chat_url(base_url: str) -> str:
        b = base_url.rstrip("/")
        return b if b.endswith("/chat/completions") else (f"{b}/chat/completions" if b.endswith("/v1") else f"{b}/v1/chat/completions")

    def build_request_payload(
        self,
        ep: LlmEndpoint,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if ep.model:
            payload["model"] = ep.model
        if ep.enable_thinking is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": bool(ep.enable_thinking)}
        return payload

    def ask_with_failover(
        self,
        messages: list[dict[str, str]],
        *,
        allow_cloud: bool = False,
        max_tokens: int = 512,
        ps4_busy_retries: int = 1,
    ) -> dict[str, Any]:
        errors: list[dict[str, str]] = []
        for ep in self.endpoints:
            if not allow_cloud and not ep.offline_only:
                continue
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if ep.api_key_env:
                secret = os.environ.get(ep.api_key_env, "").strip()
                if not secret:
                    errors.append({"endpoint": ep.name, "error": f"missing_env_key:{ep.api_key_env}"})
                    continue
                headers["Authorization"] = f"Bearer {secret}"
            url = self.chat_url(ep.base_url)
            body = json.dumps(self.build_request_payload(ep, messages, max_tokens=max_tokens)).encode("utf-8")
            attempts = (1 + max(0, int(ps4_busy_retries))) if ep.provider == "ps4_garlic_llm" else 1
            for attempt in range(attempts):
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                try:
                    with self._opener(req, timeout=ep.timeout_sec) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    content = data["choices"][0]["message"]["content"]
                    return {"ok": True, "endpoint": ep.name, "provider": ep.provider, "content": self.strip_thinking(content)}
                except urllib.error.HTTPError as exc:
                    err_body = exc.read(1024).decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
                    if exc.code == 503 and "model_loading" in err_body.lower():
                        errors.append({"endpoint": ep.name, "error": "http_503_model_loading_restarting"})
                        break
                    if exc.code == 503 and attempt + 1 < attempts:
                        ra = 5.0
                        try:
                            ra = min(30.0, max(0.5, float(exc.headers.get("Retry-After", "5") or 5)))
                        except Exception:  # noqa: BLE001
                            ra = 5.0
                        self._sleep(ra)
                        continue
                    reason = f"http_{exc.code}_eol_model" if exc.code in (404, 410) else f"http_{exc.code}"
                    errors.append({"endpoint": ep.name, "error": reason})
                    break
                except Exception as exc:  # noqa: BLE001
                    errors.append({"endpoint": ep.name, "error": str(exc)})
                    break
        return {"ok": False, "status": "Not assessed", "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect local LLM & NVIDIA NIM provider presets.")
    parser.add_argument("--presets", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(DEFAULT_PROVIDER_PRESETS, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
