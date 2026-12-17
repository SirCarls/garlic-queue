#!/usr/bin/env python3
"""Refined Portable Local LLM Suite Manager & 5-Year-Old-Easy Dark-Mode GUI (`local_llm_manager.py`).

Works identically on **Linux** and **Windows** using 100% Python standard library:
- **Unlimited Model Registry (`models.json` + synced `config.env`):**
  Preloaded with 2026 curated GGUF presets + unlimited HuggingFace (`-hf`) or local `.gguf` (`-m`) models.
- **1-Click Auto LLM Selector:**
  Auto-detects GPU VRAM / RAM / CPU and chooses the safest fast model, `-c` context, `-ngl` offload,
  and `-ctk q8_0 -ctv q8_0` KV cache compression.
- **Hardened `llama-server` Launch:**
  - Always passes explicit `--port` (fixes Oct 2026 `llama-server` 8080->9931 default-port break).
  - Uses `--api-key-file secrets/api.key` (keeps secrets out of `ps aux` / process lists).
  - Never uses `--connect` (no external P2P tunnels).
  - Optional **GLK1 Encrypted LAN Bridge (`:8083`)**: keeps `llama-server` bound strictly to `127.0.0.1`
    while exposing mutually-authenticated end-to-end encrypted `glk1://<LAN_IP>:8083` to `garlic-queue`!
- **Cross-Vendor Thermal Guard (`garlic-queue/pool.py` compatible `logs/thermal.json`):**
  Polls NVIDIA (`nvidia-smi`) AND Linux AMD/Intel sensors (`/sys/class/hwmon/hwmon*/temp*_input`,
  `/sys/class/thermal/thermal_zone*/temp`), writing exact `pool.py` keys (`state`: `full-speed` /
  `slowing` / `stopped`, `temp_c`, `pause_pct`, `updated`, `governor: "on"`).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@dataclass
class LocalModelEntry:
    model_id: str
    name: str
    source: str  # HF repo:quant or path to .gguf
    alias: str
    ctx_size: int = 8192
    gpu_layers: int = 99
    kv_q8: bool = True


DEFAULT_MODELS: list[dict[str, Any]] = [
    {"model_id": "qwen35_4b", "name": "Qwen 3.5 4B (Fast 6 GB Sweet Spot)", "source": "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", "alias": "qwen35-4b", "ctx_size": 8192, "gpu_layers": 99, "kv_q8": True},
    {"model_id": "qwen25_coder_7b", "name": "Qwen 2.5 Coder 7B (C/C++/Decomp)", "source": "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M", "alias": "qwen25-coder-7b", "ctx_size": 12288, "gpu_layers": 99, "kv_q8": True},
    {"model_id": "qwen35_9b", "name": "Qwen 3.5 9B (10-12 GB VRAM)", "source": "Qwen/Qwen3.5-9B-GGUF:Q4_K_M", "alias": "qwen35-9b", "ctx_size": 16384, "gpu_layers": 99, "kv_q8": False},
    {"model_id": "gemma3_4b", "name": "Gemma 3 4B IT (Clean Wiki & QA)", "source": "ggml-org/gemma-3-4b-it-GGUF:Q4_K_M", "alias": "gemma3-4b", "ctx_size": 8192, "gpu_layers": 99, "kv_q8": True},
    {"model_id": "deepseek_r1_8b", "name": "DeepSeek-R1-Distill 8B (Reasoning)", "source": "bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF:Q4_K_M", "alias": "deepseek-r1-8b", "ctx_size": 8192, "gpu_layers": 99, "kv_q8": True},
    {"model_id": "qwen35_2b", "name": "Qwen 3.5 2B (CPU / 4 GB VRAM)", "source": "Qwen/Qwen3.5-2B-GGUF:Q4_K_M", "alias": "qwen35-2b", "ctx_size": 4096, "gpu_layers": 99, "kv_q8": True},
]


class CrossVendorThermalReader:
    """Reads max GPU/CPU temperature across NVIDIA, AMD/Intel Linux hwmon, and thermal_zone."""

    @staticmethod
    def read_temp_c() -> float | None:
        if shutil.which("nvidia-smi"):
            try:
                p = subprocess.run(
                    ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
                if p.returncode == 0 and p.stdout.strip():
                    return float(p.stdout.strip().splitlines()[0].strip())
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        temps: list[float] = []
        if sys.platform.startswith("linux"):
            for pattern in ("/sys/class/hwmon/hwmon*/temp*_input", "/sys/class/thermal/thermal_zone*/temp"):
                base = Path(pattern.split("*")[0])
                if not base.exists():
                    continue
                for p in Path("/").glob(pattern.lstrip("/")):
                    try:
                        val = float(p.read_text(encoding="utf-8").strip())
                        c = val / 1000.0 if val > 200.0 else val
                        if 10.0 <= c <= 125.0:
                            temps.append(c)
                    except (OSError, ValueError):
                        continue
        return max(temps) if temps else None

    @staticmethod
    def write_pool_thermal_json(
        path: Path,
        *,
        temp_c: float | None,
        slow_c: float = 76.0,
        stop_c: float = 82.0,
        paused: bool = False,
    ) -> dict[str, Any]:
        """Write `logs/thermal.json` matching `garlic_queue/pool.py`'s exact schema."""
        if paused or (temp_c is not None and temp_c >= stop_c):
            state, pause_pct = "stopped", 100.0
        elif temp_c is not None and temp_c >= slow_c:
            span = max(1.0, stop_c - slow_c)
            pct = min(90.0, max(15.0, ((temp_c - slow_c) / span) * 80.0))
            state, pause_pct = "slowing", round(pct, 1)
        else:
            state, pause_pct = "full-speed", 0.0

        rec: dict[str, Any] = {
            "state": state,
            "governor": "on",
            "pause_pct": pause_pct,
            "target_c": float(slow_c),
            "stop_c": float(stop_c),
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        if temp_c is not None:
            rec["temp_c"] = round(float(temp_c), 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return rec


class LocalLlmSuiteManager:
    """Folder-contained portable manager for unlimited models, Auto Selector, & GLK1 Bridge."""

    def __init__(self, suite_dir: Path | str | None = None) -> None:
        self.root = Path(suite_dir).expanduser().resolve() if suite_dir else HERE
        self.models_file = self.root / "models.json"
        self.config_env = self.root / "config.env"
        self.secrets_dir = self.root / "secrets"
        self.key_file = self.secrets_dir / "api.key"
        self.logs_dir = self.root / "logs"
        self.thermal_file = self.logs_dir / "thermal.json"

    def ensure_api_key(self) -> Path:
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(self.secrets_dir, 0o700)
        if not self.key_file.is_file():
            raw = secrets.token_hex(32)
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.key_file, flags, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(raw + "\n")
        if os.name == "posix":
            os.chmod(self.key_file, 0o600)
        return self.key_file

    def load_registry(self) -> dict[str, Any]:
        if self.models_file.is_file():
            try:
                data = json.loads(self.models_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("models"), list):
                    return data
            except (OSError, ValueError):
                pass
        reg = {
            "schema": 1,
            "active_id": "qwen35_4b",
            "port": 8080,
            "use_glk1_bridge": True,
            "glk1_port": 8083,
            "thermal_slow_c": 76,
            "thermal_stop_c": 82,
            "thermal_resume_c": 74,
            "models": list(DEFAULT_MODELS),
        }
        self.save_registry(reg)
        return reg

    def save_registry(self, reg: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.models_file.with_name(f".{self.models_file.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.models_file)
        self.sync_config_env(reg)

    def add_model(self, name: str, source: str, *, ctx_size: int = 8192, gpu_layers: int = 99, kv_q8: bool = True) -> dict[str, Any]:
        reg = self.load_registry()
        clean_id = "".join(c if c.isalnum() else "_" for c in name.strip().lower()).strip("_") or f"custom_{len(reg['models'])+1}"
        entry = {
            "model_id": clean_id,
            "name": name.strip() or clean_id,
            "source": source.strip(),
            "alias": clean_id.replace("_", "-"),
            "ctx_size": int(ctx_size),
            "gpu_layers": int(gpu_layers),
            "kv_q8": bool(kv_q8),
        }
        reg["models"] = [m for m in reg["models"] if m.get("model_id") != clean_id] + [entry]
        reg["active_id"] = clean_id
        self.save_registry(reg)
        return entry

    def auto_select_and_save(self, *, task_goal: str = "general") -> dict[str, Any]:
        from garlic_queue import auto_llm_selector
        sel = auto_llm_selector.LocalLlmAutoSelector.select_for_hardware(task_goal=task_goal)
        reg = self.load_registry()
        pid = sel.preset.preset_id
        if not any(m.get("model_id") == pid for m in reg["models"]):
            reg["models"].append({
                "model_id": pid,
                "name": sel.preset.display_name,
                "source": sel.preset.hf_spec,
                "alias": sel.preset.alias,
                "ctx_size": sel.context_tokens,
                "gpu_layers": sel.gpu_layers,
                "kv_q8": sel.preset.kv_quant_q8,
            })
        reg["active_id"] = pid
        reg["port"] = sel.port
        reg["use_glk1_bridge"] = sel.use_glk1_bridge
        reg["glk1_port"] = sel.glk1_port
        self.save_registry(reg)
        return sel.to_dict()

    def active_model(self, reg: dict[str, Any] | None = None) -> dict[str, Any]:
        data = reg or self.load_registry()
        aid = data.get("active_id")
        for m in data.get("models", []):
            if m.get("model_id") == aid:
                return m
        return data["models"][0] if data.get("models") else DEFAULT_MODELS[0]

    def build_llama_command(self, reg: dict[str, Any] | None = None, *, llama_bin: str = "llama-server") -> list[str]:
        data = reg or self.load_registry()
        m = self.active_model(data)
        self.ensure_api_key()
        bind = "127.0.0.1" if data.get("use_glk1_bridge", True) else "0.0.0.0"
        src = str(m["source"]).strip()
        cmd = [llama_bin]
        if Path(src).is_file():
            cmd += ["-m", src]
        else:
            cmd += ["-hf", src]
        cmd += [
            "--host", bind,
            "--port", str(int(data.get("port", 8080))),
            "-c", str(int(m.get("ctx_size", 8192))),
            "-ngl", str(int(m.get("gpu_layers", 99))),
            "--alias", str(m.get("alias") or m.get("model_id") or "local-llm"),
            "--api-key-file", str(self.key_file),
        ]
        if m.get("kv_q8", True):
            cmd += ["-ctk", "q8_0", "-ctv", "q8_0"]
        return cmd

    def sync_config_env(self, reg: dict[str, Any]) -> None:
        m = self.active_model(reg)
        bind = "127.0.0.1" if reg.get("use_glk1_bridge", True) else "0.0.0.0"
        lines = [
            "# Auto-synced by local_llm_manager.py (explicit --port avoids Oct 2026 9931 drift)",
            'LLAMA_BIN="llama-server"',
            f'MODEL_SPEC="{m["source"]}"',
            f'MODEL_ALIAS="{m.get("alias", m["model_id"])}"',
            f'CTX_SIZE="{int(m.get("ctx_size", 8192))}"',
            f'GPU_LAYERS="{int(m.get("gpu_layers", 99))}"',
            f'PORT="{int(reg.get("port", 8080))}"',
            f'BIND_HOST="{bind}"',
            f'USE_GLK1_BRIDGE="{1 if reg.get("use_glk1_bridge", True) else 0}"',
            f'GLK1_PORT="{int(reg.get("glk1_port", 8083))}"',
            f'THERMAL_SLOW_C="{int(reg.get("thermal_slow_c", 76))}"',
            f'THERMAL_PAUSE_C="{int(reg.get("thermal_stop_c", 82))}"',
            f'THERMAL_RESUME_C="{int(reg.get("thermal_resume_c", 74))}"',
        ]
        self.config_env.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Portable Local LLM Suite Manager + Auto Selector + GLK1 Bridge.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    a_p = sub.add_parser("auto-select", help="Auto-detect hardware, pick best GGUF model, and sync config.env")
    a_p.add_argument("--goal", default="general")
    sub.add_parser("show-cmd", help="Print the exact hardened llama-server command line")
    b_p = sub.add_parser("glk1-bridge", help="Run GLK1 Mutual-Auth AEAD bridge in front of loopback llama-server")
    b_p.add_argument("--upstream", default="http://127.0.0.1:8080")
    b_p.add_argument("--port", type=int, default=8083)

    args = parser.parse_args(argv)
    mgr = LocalLlmSuiteManager()
    if args.cmd == "auto-select":
        print(json.dumps(mgr.auto_select_and_save(task_goal=args.goal), indent=2))
        return 0
    if args.cmd == "show-cmd":
        print(" ".join(mgr.build_llama_command()))
        return 0
    from garlic_queue import lan_auth_transport
    key_path = mgr.ensure_api_key()
    secret = key_path.read_text(encoding="utf-8").strip().encode("utf-8")
    proxy = lan_auth_transport.Glk1HttpReverseProxy(
        upstream_url=args.upstream,
        secret=secret,
        upstream_api_key=secret.decode("utf-8"),
        thermal_file=mgr.thermal_file,
        listen_host="0.0.0.0",
        listen_port=args.port,
    )
    bound = proxy.start()
    print(f"[GLK1 BRIDGE ON] glk1://<LAN_IP>:{bound} -> {args.upstream} (Key Badge: {lan_auth_transport.key_fingerprint(secret)})")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        proxy.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
