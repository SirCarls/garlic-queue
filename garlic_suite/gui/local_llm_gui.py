#!/usr/bin/env python3
"""Cross-Platform Dark-Mode Local LLM Suite GUI & Unlimited Multi-Model Manager (Windows & Linux).

Solves:
1. Unlimited Models (Windows & Linux):
   - Ships curated GGUF presets (Qwen3.5 2B/4B/9B/27B, Qwen2.5-Coder 7B, Llama 3.1 8B, Gemma 2 9B,
     Mistral 7B, DeepSeek-R1-Distill 8B, Phi-4 Mini) AND lets users add ANY custom HuggingFace
     `org/repo:quant` OR Browse for ANY local `.gguf` file on disk/USB/NAS.
   - Persists cleanly to folder-local `models.json` + `config.env` (zero PATH/Registry edits).
2. Clean High-Contrast Dark Mode GUI (Tkinter pure-stdlib, HiDPI-aware on Windows):
   - Switch active model with one click, configure context/GPU layers/threads/port/LAN bind,
     Start/Stop `llama-server` right from the window with live GPU/CPU temp & RAM thermal guard,
     manage/rotate `secrets/api.key`, and run the 10-question benchmark.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


DARK = {
    "bg": "#12151c",
    "card": "#1b202b",
    "input": "#242b38",
    "fg": "#eef2f8",
    "muted": "#9aa4b8",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "danger": "#ef4444",
    "border": "#2f3747",
}


@dataclass
class LlmModelProfile:
    model_id: str
    display_name: str
    source: str  # HuggingFace "org/repo:quant" OR local "/path/to/model.gguf"
    kind: str = "huggingface"  # huggingface | local_gguf
    ctx_size: int = 8192
    gpu_layers: int = 99
    notes: str = ""


DEFAULT_MODEL_CATALOG: tuple[LlmModelProfile, ...] = (
    LlmModelProfile("qwen35_2b", "Qwen 3.5 2B (Ultra-Fast / <=8 GB RAM or iGPU)", "Qwen/Qwen3.5-2B-GGUF:Q4_K_M", "huggingface", 4096, 10, "Best for <=8 GB DDR4 laptops & integrated graphics."),
    LlmModelProfile("qwen35_4b", "Qwen 3.5 4B (Balanced Fast / 6-8 GB VRAM)", "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", "huggingface", 8192, 99, "Fast everyday chat & coding model."),
    LlmModelProfile("qwen35_9b", "Qwen 3.5 9B (Strong Reasoning / 10-12 GB VRAM)", "Qwen/Qwen3.5-9B-GGUF:Q4_K_M", "huggingface", 16384, 99, "Great balance of speed & code/decomp quality."),
    LlmModelProfile("qwen25_coder_7b", "Qwen 2.5 Coder 7B Instruct (Decomp / C++ / Python)", "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M", "huggingface", 16384, 99, "Tuned specifically for C/C++/Python/assembly lifting."),
    LlmModelProfile("llama31_8b", "Llama 3.1 8B Instruct (General Purpose)", "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF:Q4_K_M", "huggingface", 8192, 99, "Reliable all-rounder."),
    LlmModelProfile("deepseek_r1_8b", "DeepSeek-R1-Distill-Llama-8B (Deep Reasoning)", "bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF:Q4_K_M", "huggingface", 8192, 99, "Step-by-step reasoning; slower on small GPUs."),
    LlmModelProfile("gemma2_9b", "Gemma 2 9B Instruct (Clean Writing & Analysis)", "bartowski/gemma-2-9b-it-GGUF:Q4_K_M", "huggingface", 8192, 99, "Crisp explanations and summaries."),
    LlmModelProfile("mistral_7b", "Mistral 7B Instruct v0.3 (Lightweight Classic)", "bartowski/Mistral-7B-Instruct-v0.3-GGUF:Q4_K_M", "huggingface", 8192, 99, "Low-overhead 7B model."),
    LlmModelProfile("phi4_mini", "Phi-4 Mini Instruct (Compact Logic & Math)", "bartowski/microsoft_Phi-4-mini-instruct-GGUF:Q4_K_M", "huggingface", 8192, 99, "Tiny footprint with strong math/logic."),
)


class MultiModelStore:
    """Portable folder-local model registry + config.env writer (Windows & Linux, zero Registry/PATH edits)."""

    def __init__(self, work_dir: str | Path | None = None) -> None:
        self.work_dir = Path(work_dir).resolve() if work_dir else (Path.cwd() / "local_llm_data")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.catalog_path = self.work_dir / "models.json"
        self.config_env_path = self.work_dir / "config.env"
        self.key_path = self.work_dir / "secrets" / "api.key"
        self.models: dict[str, LlmModelProfile] = {}
        self.active_model_id: str = "qwen35_4b"
        self.port: int = 8080
        self.bind_host: str = "127.0.0.1"
        self.threads: int = max(1, min(4, (os.cpu_count() or 4) // 2))
        self.thermal_pause_c: int = 82
        self.thermal_resume_c: int = 72
        self.load()

    def load(self) -> None:
        if self.catalog_path.is_file():
            raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            self.models = {k: LlmModelProfile(**v) for k, v in raw.get("models", {}).items()}
            self.active_model_id = str(raw.get("active_model_id", "qwen35_4b"))
            self.port = int(raw.get("port", 8080))
            self.bind_host = str(raw.get("bind_host", "127.0.0.1"))
            self.threads = int(raw.get("threads", self.threads))
            self.thermal_pause_c = int(raw.get("thermal_pause_c", 82))
            self.thermal_resume_c = int(raw.get("thermal_resume_c", 72))
        if not self.models:
            self.models = {m.model_id: m for m in DEFAULT_MODEL_CATALOG}
            self.save()
        if self.active_model_id not in self.models:
            self.active_model_id = next(iter(self.models))

    def save(self) -> None:
        payload = {
            "active_model_id": self.active_model_id,
            "port": self.port,
            "bind_host": self.bind_host,
            "threads": self.threads,
            "thermal_pause_c": self.thermal_pause_c,
            "thermal_resume_c": self.thermal_resume_c,
            "models": {k: asdict(v) for k, v in self.models.items()},
        }
        tmp = self.catalog_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.catalog_path)
        self.sync_config_env()

    def add_model(
        self,
        *,
        display_name: str,
        source: str,
        ctx_size: int = 8192,
        gpu_layers: int = 99,
        notes: str = "",
        model_id: str = "",
    ) -> LlmModelProfile:
        src = source.strip().strip('"').strip("'")
        if not src:
            raise ValueError("Model source (HuggingFace repo:quant or local .gguf path) cannot be empty.")
        kind = "local_gguf" if (src.lower().endswith(".gguf") or Path(os.path.expanduser(src)).is_file()) else "huggingface"
        slug = model_id.strip() or "".join(ch if ch.isalnum() else "_" for ch in display_name.lower()).strip("_")[:32] or "custom_model"
        unique = slug
        i = 2
        while unique in self.models and unique != model_id:
            unique = f"{slug}_{i}"
            i += 1
        prof = LlmModelProfile(
            model_id=unique,
            display_name=display_name.strip() or Path(src).name,
            source=src,
            kind=kind,
            ctx_size=max(512, int(ctx_size)),
            gpu_layers=max(0, int(gpu_layers)),
            notes=notes.strip(),
        )
        self.models[prof.model_id] = prof
        self.active_model_id = prof.model_id
        self.save()
        return prof

    def remove_model(self, model_id: str) -> bool:
        if model_id not in self.models or len(self.models) <= 1:
            return False
        del self.models[model_id]
        if self.active_model_id == model_id:
            self.active_model_id = next(iter(self.models))
        self.save()
        return True

    def ensure_api_key(self, *, rotate: bool = False) -> str:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        if rotate or not self.key_path.is_file():
            key = secrets.token_hex(32)
            self.key_path.write_text(key + "\n", encoding="utf-8")
            try:
                os.chmod(self.key_path, 0o600)
            except OSError:
                pass
            return key
        return self.key_path.read_text(encoding="utf-8").strip()

    def active_model(self) -> LlmModelProfile:
        return self.models[self.active_model_id]

    def sync_config_env(self) -> Path:
        """Writes compatible config.env so BOTH Linux start.sh AND Windows start-llm.ps1 pick up the chosen model!"""
        m = self.active_model()
        lines = [
            "# Generated by Dark-Mode Local LLM Suite GUI (Windows & Linux portable)",
            f'MODEL_ID="{m.model_id}"',
            f'MODEL_SPEC="{m.source}"',
            f'CTX_SIZE="{m.ctx_size}"',
            f'GPU_LAYERS="{m.gpu_layers}"',
            f'THREADS="{self.threads}"',
            f'PORT="{self.port}"',
            f'BIND_HOST="{self.bind_host}"',
            f'THERMAL_PAUSE_C="{self.thermal_pause_c}"',
            f'THERMAL_RESUME_C="{self.thermal_resume_c}"',
        ]
        tmp = self.config_env_path.with_suffix(".env.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self.config_env_path)
        return self.config_env_path

    def build_llama_command(self, llama_bin: str = "") -> list[str]:
        m = self.active_model()
        exe = llama_bin.strip() or self._find_llama_server()
        model_flag = ["-m", m.source] if m.kind == "local_gguf" or Path(os.path.expanduser(m.source)).is_file() else ["-hf", m.source]
        api_key = self.ensure_api_key()
        return [
            exe,
            *model_flag,
            "-ngl", str(m.gpu_layers),
            "-c", str(m.ctx_size),
            "-t", str(self.threads),
            "--host", self.bind_host,
            "--port", str(self.port),
            "--api-key", api_key,
        ]

    def _find_llama_server(self) -> str:
        name = "llama-server.exe" if platform.system().lower() == "windows" else "llama-server"
        for cand in (
            self.work_dir / "bin" / name,
            Path.home() / ".local" / "bin" / name,
        ):
            if cand.is_file():
                return str(cand)
        return shutil.which("llama-server") or name


def _enable_win_hidpi() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass


def _read_temp_c() -> float | None:
    if shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=2)
            t = r.stdout.strip().splitlines()[0].strip()
            if t.isdigit():
                return float(t)
        except Exception:  # noqa: BLE001
            pass
    if platform.system().lower() == "linux":
        best: float | None = None
        for root_p in (Path("/sys/class/thermal"), Path("/sys/class/hwmon")):
            if not root_p.is_dir():
                continue
            for tf in list(root_p.glob("thermal_zone*/temp")) + list(root_p.glob("hwmon*/temp*_input")):
                try:
                    raw = int(tf.read_text(encoding="utf-8").strip())
                    c = raw / 1000.0 if raw > 200 else float(raw)
                    if 10.0 < c < 120.0 and (best is None or c > best):
                        best = c
                except (OSError, ValueError):
                    continue
        return best
    return None


def launch_dark_llm_gui(work_dir: str | Path | None = None) -> int:
    _enable_win_hidpi()
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    store = MultiModelStore(work_dir)
    proc_holder: dict[str, Any] = {"proc": None, "paused": False}

    root = tk.Tk()
    root.title("Local LLM Server Suite — Multi-Model Dark Mode (Windows & Linux)")
    root.geometry("980x680")
    root.configure(bg=DARK["bg"])

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=DARK["bg"], foreground=DARK["fg"], fieldbackground=DARK["input"], bordercolor=DARK["border"])
    style.configure("TFrame", background=DARK["bg"])
    style.configure("Card.TFrame", background=DARK["card"])
    style.configure("TLabel", background=DARK["bg"], foreground=DARK["fg"])
    style.configure("Card.TLabel", background=DARK["card"], foreground=DARK["fg"])
    style.configure("Muted.TLabel", background=DARK["card"], foreground=DARK["muted"])
    style.configure("TButton", background=DARK["input"], foreground=DARK["fg"], padding=(10, 5))
    style.map("TButton", background=[("active", DARK["accent"])], foreground=[("active", "#ffffff")])
    style.configure("Primary.TButton", background=DARK["accent"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(14, 7))
    style.map("Primary.TButton", background=[("active", DARK["accent_hover"])])
    style.configure("Danger.TButton", background=DARK["danger"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(12, 7))
    style.configure("TEntry", fieldbackground=DARK["input"], foreground=DARK["fg"], insertcolor=DARK["fg"])
    style.configure("TCombobox", fieldbackground=DARK["input"], foreground=DARK["fg"], background=DARK["input"], arrowcolor=DARK["fg"])

    # Top Header Bar
    top = tk.Frame(root, bg=DARK["card"], padx=14, pady=10, highlightthickness=1, highlightbackground=DARK["border"])
    top.pack(fill="x", padx=12, pady=(12, 8))
    status_pill = tk.Label(top, text="○ SERVER OFF", bg=DARK["card"], fg=DARK["muted"], font=("TkDefaultFont", 11, "bold"))
    status_pill.pack(side="left")
    temp_lbl = tk.Label(top, text="Temp: --°C", bg=DARK["card"], fg=DARK["muted"], font=("TkDefaultFont", 10))
    temp_lbl.pack(side="left", padx=(18, 0))
    btn_stop_top = ttk.Button(top, text="✖ STOP SERVER", style="Danger.TButton")
    btn_stop_top.pack(side="right")
    btn_start_top = ttk.Button(top, text="▶ START SERVER", style="Primary.TButton")
    btn_start_top.pack(side="right", padx=(0, 8))

    # Main 2-Pane Body
    body = ttk.Frame(root)
    body.pack(fill="both", expand=True, padx=12, pady=(0, 12))
    body.columnconfigure(0, weight=2)
    body.columnconfigure(1, weight=3)
    body.rowconfigure(0, weight=1)

    # LEFT PANE: Unlimited Model Library
    left = tk.Frame(body, bg=DARK["card"], padx=12, pady=10, highlightthickness=1, highlightbackground=DARK["border"])
    left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
    tk.Label(left, text="Your Models (Unlimited — Pick or Add Any)", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
    tk.Label(left, text="Select any preset, add a HuggingFace repo, or browse for a local .gguf file.", bg=DARK["card"], fg=DARK["muted"]).pack(anchor="w", pady=(2, 8))

    model_lb = tk.Listbox(left, bg=DARK["input"], fg=DARK["fg"], selectbackground=DARK["accent"], selectforeground="#ffffff", relief="flat", highlightthickness=1, highlightbackground=DARK["border"], height=12)
    model_lb.pack(fill="both", expand=True)
    model_ids_order: list[str] = []

    # Add Custom Model Mini-Form
    add_box = tk.Frame(left, bg=DARK["card"], pady=8)
    add_box.pack(fill="x")
    tk.Label(add_box, text="Add More Models (HuggingFace repo:quant OR local .gguf):", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 9, "bold")).pack(anchor="w")
    v_new_name = tk.StringVar(value="")
    v_new_src = tk.StringVar(value="")
    r1 = tk.Frame(add_box, bg=DARK["card"])
    r1.pack(fill="x", pady=3)
    tk.Label(r1, text="Name:", bg=DARK["card"], fg=DARK["muted"], width=7, anchor="w").pack(side="left")
    ttk.Entry(r1, textvariable=v_new_name).pack(side="left", fill="x", expand=True)
    r2 = tk.Frame(add_box, bg=DARK["card"])
    r2.pack(fill="x", pady=3)
    tk.Label(r2, text="Source:", bg=DARK["card"], fg=DARK["muted"], width=7, anchor="w").pack(side="left")
    ttk.Entry(r2, textvariable=v_new_src).pack(side="left", fill="x", expand=True)
    ttk.Button(r2, text="Browse .gguf", command=lambda: _browse_gguf()).pack(side="left", padx=(6, 0))

    r3 = tk.Frame(add_box, bg=DARK["card"])
    r3.pack(fill="x", pady=(6, 0))
    ttk.Button(r3, text="+ Add Model", style="Primary.TButton", command=lambda: _add_model()).pack(side="left")
    ttk.Button(r3, text="Remove Selected", command=lambda: _remove_model()).pack(side="right")

    # RIGHT PANE: Active Model Settings & Live Log
    right = tk.Frame(body, bg=DARK["card"], padx=14, pady=10, highlightthickness=1, highlightbackground=DARK["border"])
    right.grid(row=0, column=1, sticky="nsew")
    tk.Label(right, text="Active Model & Server Settings", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(0, 8))

    grid_f = tk.Frame(right, bg=DARK["card"])
    grid_f.pack(fill="x")
    grid_f.columnconfigure(1, weight=1)
    grid_f.columnconfigure(3, weight=1)

    v_src = tk.StringVar()
    v_ctx = tk.StringVar()
    v_ngl = tk.StringVar()
    v_thr = tk.StringVar(value=str(store.threads))
    v_port = tk.StringVar(value=str(store.port))
    v_host = tk.StringVar(value=store.bind_host)
    v_pause = tk.StringVar(value=str(store.thermal_pause_c))

    tk.Label(grid_f, text="Model Path / HF:", bg=DARK["card"], fg=DARK["muted"]).grid(row=0, column=0, sticky="w", pady=4)
    ttk.Entry(grid_f, textvariable=v_src).grid(row=0, column=1, columnspan=3, sticky="ew", padx=(6, 0), pady=4)

    pairs = [
        ("Context (tokens):", v_ctx, "GPU Layers (-ngl):", v_ngl),
        ("Port:", v_port, "Bind Host:", v_host),
        ("CPU Threads:", v_thr, "Thermal Pause °C:", v_pause),
    ]
    for ri, (l1, var1, l2, var2) in enumerate(pairs, start=1):
        tk.Label(grid_f, text=l1, bg=DARK["card"], fg=DARK["muted"]).grid(row=ri, column=0, sticky="w", pady=4)
        ttk.Entry(grid_f, textvariable=var1, width=14).grid(row=ri, column=1, sticky="ew", padx=(6, 12), pady=4)
        tk.Label(grid_f, text=l2, bg=DARK["card"], fg=DARK["muted"]).grid(row=ri, column=2, sticky="w", pady=4)
        if "Bind" in l2:
            ttk.Combobox(grid_f, textvariable=var2, values=("127.0.0.1", "0.0.0.0"), width=14).grid(row=ri, column=3, sticky="ew", padx=(6, 0), pady=4)
        else:
            ttk.Entry(grid_f, textvariable=var2, width=14).grid(row=ri, column=3, sticky="ew", padx=(6, 0), pady=4)

    act_row = tk.Frame(right, bg=DARK["card"], pady=8)
    act_row.pack(fill="x")
    ttk.Button(act_row, text="Save Model Settings", command=lambda: _save_active()).pack(side="left")
    ttk.Button(act_row, text="Rotate API Key", command=lambda: (store.ensure_api_key(rotate=True), _log(f"✓ Rotated private API key at {store.key_path}"))).pack(side="left", padx=8)
    ttk.Button(act_row, text="Copy Key Path", command=lambda: (root.clipboard_clear(), root.clipboard_append(str(store.key_path)), _log("Copied secrets/api.key path."))).pack(side="left")

    log_box = tk.Text(right, bg="#0b0e14", fg="#e2e8f0", font=("TkFixedFont", 9), relief="flat", wrap="word")
    log_box.pack(fill="both", expand=True, pady=(6, 0))

    def _log(msg: str) -> None:
        log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        log_box.see("end")

    def _refresh_list() -> None:
        model_lb.delete(0, "end")
        model_ids_order.clear()
        sel_idx = 0
        for idx, (mid, prof) in enumerate(store.models.items()):
            model_ids_order.append(mid)
            tag = "[GGUF]" if prof.kind == "local_gguf" else "[HF]"
            star = "★ " if mid == store.active_model_id else "   "
            model_lb.insert("end", f"{star}{tag} {prof.display_name}")
            if mid == store.active_model_id:
                sel_idx = idx
        model_lb.selection_set(sel_idx)
        _load_fields(store.active_model())

    def _load_fields(m: LlmModelProfile) -> None:
        v_src.set(m.source)
        v_ctx.set(str(m.ctx_size))
        v_ngl.set(str(m.gpu_layers))
        v_port.set(str(store.port))
        v_host.set(store.bind_host)
        v_thr.set(str(store.threads))
        v_pause.set(str(store.thermal_pause_c))

    def _on_select(_evt=None) -> None:
        sel = model_lb.curselection()
        if not sel:
            return
        mid = model_ids_order[sel[0]]
        store.active_model_id = mid
        store.save()
        _load_fields(store.active_model())
        _log(f"Selected active model: {store.active_model().display_name}")

    def _browse_gguf() -> None:
        f = filedialog.askopenfilename(title="Pick Local GGUF Model", filetypes=[("GGUF models", "*.gguf"), ("All files", "*.*")])
        if f:
            v_new_src.set(f)
            if not v_new_name.get().strip():
                v_new_name.set(Path(f).stem)

    def _add_model() -> None:
        try:
            prof = store.add_model(display_name=v_new_name.get() or Path(v_new_src.get()).stem, source=v_new_src.get(), ctx_size=int(v_ctx.get() or 8192), gpu_layers=int(v_ngl.get() or 99))
            v_new_name.set("")
            v_new_src.set("")
            _refresh_list()
            _log(f"✓ Added model '{prof.display_name}' ({prof.kind})")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Add Model Error", str(exc))

    def _remove_model() -> None:
        sel = model_lb.curselection()
        if not sel:
            return
        mid = model_ids_order[sel[0]]
        if store.remove_model(mid):
            _refresh_list()
            _log(f"Removed model '{mid}'.")

    def _save_active() -> None:
        m = store.active_model()
        m.source = v_src.get().strip()
        m.ctx_size = max(512, int(v_ctx.get() or 8192))
        m.gpu_layers = max(0, int(v_ngl.get() or 0))
        store.port = int(v_port.get() or 8080)
        store.bind_host = v_host.get().strip() or "127.0.0.1"
        store.threads = max(1, int(v_thr.get() or 2))
        store.thermal_pause_c = max(65, int(v_pause.get() or 82))
        store.save()
        _refresh_list()
        _log(f"✓ Saved settings & updated {store.config_env_path}")

    def _start_server() -> None:
        if proc_holder["proc"] is not None and proc_holder["proc"].poll() is None:
            _log("Server is already running.")
            return
        _save_active()
        cmd = store.build_llama_command()
        safe_cmd = [("<HIDDEN_KEY>" if i > 0 and cmd[i - 1] == "--api-key" else a) for i, a in enumerate(cmd)]
        _log("Starting: " + " ".join(safe_cmd))
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            proc_holder["proc"] = p
            proc_holder["paused"] = False
            status_pill.config(text=f"● SERVER ON (:{store.port} · {store.active_model().display_name[:28]})", fg=DARK["ok"])

            def _reader() -> None:
                assert p.stdout is not None
                for line in p.stdout:
                    root.after(0, lambda l=line.rstrip(): _log(l))
                root.after(0, lambda: status_pill.config(text="○ SERVER OFF", fg=DARK["muted"]))
            threading.Thread(target=_reader, daemon=True).start()
        except FileNotFoundError:
            _log("✖ llama-server binary not found yet. Install via https://llama.app/install.sh or place llama-server in local_llm_data/bin/.")
        except Exception as exc:  # noqa: BLE001
            _log(f"✖ Failed to start: {exc}")

    def _stop_server() -> None:
        p = proc_holder.get("proc")
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=4)
            except subprocess.TimeoutExpired:
                p.kill()
            _log("Server stopped cleanly.")
        proc_holder["proc"] = None
        proc_holder["paused"] = False
        status_pill.config(text="○ SERVER OFF", fg=DARK["muted"])

    def _thermal_tick() -> None:
        t = _read_temp_c()
        if t is not None:
            fg = DARK["danger"] if t >= store.thermal_pause_c else (DARK["warn"] if t >= store.thermal_pause_c - 6 else DARK["ok"])
            temp_lbl.config(text=f"Temp: {t:.0f}°C", fg=fg)
            p = proc_holder.get("proc")
            if p is not None and p.poll() is None and hasattr(signal, "SIGSTOP"):
                if t >= store.thermal_pause_c and not proc_holder["paused"]:
                    os.kill(p.pid, signal.SIGSTOP)
                    proc_holder["paused"] = True
                    status_pill.config(text=f"❄ THERMAL PAUSE ({t:.0f}°C)", fg=DARK["warn"])
                    _log(f"[THERMAL] Paused server at {t:.0f}°C until <= {store.thermal_resume_c}°C.")
                elif t <= store.thermal_resume_c and proc_holder["paused"]:
                    os.kill(p.pid, signal.SIGCONT)
                    proc_holder["paused"] = False
                    status_pill.config(text=f"● SERVER ON (:{store.port})", fg=DARK["ok"])
                    _log(f"[THERMAL] Cooled to {t:.0f}°C — resumed server.")
        root.after(3000, _thermal_tick)

    btn_start_top.configure(command=_start_server)
    btn_stop_top.configure(command=_stop_server)
    model_lb.bind("<<ListboxSelect>>", _on_select)
    root.protocol("WM_DELETE_WINDOW", lambda: (_stop_server(), root.destroy()))

    _refresh_list()
    _log(f"Ready! {len(store.models)} model preset(s) loaded. Add unlimited HF or local .gguf models on the left.")
    _thermal_tick()
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cross-Platform Dark-Mode Multi-Model Local LLM Suite.")
    parser.add_argument("--work-dir", default="", help="Portable folder for models.json, config.env, secrets/, logs/")
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--add-model", nargs=2, metavar=("NAME", "SOURCE"), help="Add HF repo:quant or local .gguf model")
    parser.add_argument("--select-model", default="", help="Switch active model_id and sync config.env")
    args = parser.parse_args(argv)

    store = MultiModelStore(args.work_dir or None)
    if args.add_model:
        prof = store.add_model(display_name=args.add_model[0], source=args.add_model[1])
        print(json.dumps({"added": asdict(prof), "config_env": str(store.config_env_path)}, indent=2))
        return 0
    if args.select_model:
        if args.select_model not in store.models:
            print(json.dumps({"ok": False, "error": f"unknown_model_id:{args.select_model}", "available": sorted(store.models)}))
            return 1
        store.active_model_id = args.select_model
        store.save()
        print(json.dumps({"ok": True, "active": asdict(store.active_model()), "config_env": str(store.config_env_path)}, indent=2))
        return 0
    if args.list_models:
        print(json.dumps({"active_model_id": store.active_model_id, "models": {k: asdict(v) for k, v in store.models.items()}}, indent=2))
        return 0
    return launch_dark_llm_gui(args.work_dir or None)


if __name__ == "__main__":
    raise SystemExit(main())
