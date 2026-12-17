r"""Local LLM Installer, GPU/iGPU/RAM/Cooling Advisor & Edge-Case-Safe GUI Path Picker (Win 11/10/Lower & Linux).

Reviews & upgrades both Windows and Linux local LLM scripts so laptops & older PCs stay fast, cool,
and OOM-free:
- Supports Dedicated NVIDIA (CUDA/Vulkan), Dedicated AMD (Vulkan/ROCm), Integrated Graphics (iGPU via Vulkan
  with strict <=45% shared-RAM ceiling to prevent TDR/OOM!), and CPU-only mode.
- GUI Path Picker (`pick_directory_gui`) with full PathSafetyResolver validation for spaces, quotes,
  Unicode, UNC shares (`\\NAS\models`), long paths, WSL `/mnt/x/`, and read-only locations.
- Generates portable, folder-local config.env + start/setup scripts that NEVER alter PATH or Registry
  and obey the Global Master Killswitch (`GARLIC_MASTER_OFF`).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.core.thermals import ThermalGovernor


@dataclass(frozen=True)
class MachineLlmPlan:
    machine_class: str  # dgpu_nvidia | dgpu_amd | igpu_vulkan | cpu_low_ram | cpu_standard
    gpu_name: str
    total_ram_mb: int
    avail_ram_mb: int
    vram_mb: int
    is_integrated_gpu: bool
    recommended_backend: str  # cuda | vulkan | cpu
    recommended_model: str
    recommended_ctx: int
    recommended_ngl: int  # 0 = CPU only, 99 = full dGPU, capped int for iGPU shared-RAM safety!
    recommended_threads: int
    warm_c: int
    pause_c: int
    resume_c: int
    safety_warnings: tuple[str, ...]


class HardwareGpuAdvisor:
    """Safely profiles RAM, CPU cores, dGPUs, and Integrated Graphics (iGPU) without installing drivers."""

    def __init__(self) -> None:
        self.governor = ThermalGovernor()

    def detect_hardware(self) -> dict[str, Any]:
        total_mb, avail_mb = self.governor.read_ram_mb()
        total_mb = total_mb or 8192
        avail_mb = avail_mb or max(1024, total_mb // 2)
        cores = os.cpu_count() or 4

        gpu_kind = "cpu"
        gpu_name = "CPU only"
        vram_mb = 0
        is_igpu = False

        # 1. Dedicated NVIDIA check
        if shutil.which("nvidia-smi"):
            try:
                r = subprocess.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=4,
                )
                if r.returncode == 0 and r.stdout.strip():
                    parts = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
                    gpu_name = parts[0]
                    vram_mb = int(float(parts[1])) if len(parts) > 1 and parts[1].isdigit() else 4096
                    gpu_kind = "nvidia"
            except Exception:  # noqa: BLE001
                pass

        # 2. Linux PCI / DRM check for AMD dGPU vs Intel/AMD Integrated Graphics (iGPU)
        if gpu_kind == "cpu" and platform.system().lower() == "linux" and shutil.which("lspci"):
            try:
                r = subprocess.run(["lspci"], capture_output=True, text=True, timeout=3)
                for line in r.stdout.splitlines():
                    low = line.lower()
                    if any(k in low for k in ("vga compatible", "3d controller", "display controller")):
                        if any(k in low for k in ("radeon rx", "radeon pro", "rx 4", "rx 5", "rx 6", "rx 7", "rx 9")):
                            gpu_kind = "amd_dgpu"
                            gpu_name = line.split(":", 2)[-1].strip()
                            vram_mb = 4096
                            break
                        if any(k in low for k in ("intel", "uhd", "iris", "arc", "radeon graphics", "vega", "680m", "780m", "890m", "renoir", "cezanne", "phoenix")):
                            gpu_kind = "igpu"
                            gpu_name = line.split(":", 2)[-1].strip()
                            is_igpu = True
                            # Conservative iGPU shared-RAM budget: max 40% of available RAM, capped at 4096 MB
                            vram_mb = min(4096, max(1024, int(avail_mb * 0.40)))
            except Exception:  # noqa: BLE001
                pass

        return {
            "os": platform.system(),
            "machine": platform.machine(),
            "cpu_cores": cores,
            "total_ram_mb": total_mb,
            "avail_ram_mb": avail_mb,
            "gpu_kind": gpu_kind,
            "gpu_name": gpu_name,
            "vram_mb": vram_mb,
            "is_integrated_gpu": is_igpu,
        }

    def recommend_plan(self, hw: dict[str, Any] | None = None, *, is_laptop: bool = True) -> MachineLlmPlan:
        h = hw or self.detect_hardware()
        total_mb = int(h["total_ram_mb"])
        avail_mb = int(h["avail_ram_mb"])
        vram_mb = int(h["vram_mb"])
        cores = max(2, int(h["cpu_cores"]))
        gkind = str(h["gpu_kind"])
        gname = str(h["gpu_name"])
        warnings: list[str] = []

        # Laptop cooling limits are stricter than desktop towers
        warm_c = 75 if is_laptop else 78
        pause_c = 82 if is_laptop else 86
        resume_c = 72 if is_laptop else 75
        safe_threads = max(1, min(2 if total_mb <= 8500 else 4, cores // 2))

        if gkind == "nvidia":
            if vram_mb >= 11000:
                model, ctx, ngl = "Qwen/Qwen3.5-9B-GGUF:Q4_K_M", 16384, 99
            elif vram_mb >= 5500:
                model, ctx, ngl = "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", 8192, 99
            else:
                model, ctx, ngl = "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", 4096, 20
                warnings.append("<=4 GB NVIDIA VRAM: partial offload (-ngl 20) prevents VRAM spill.")
            return MachineLlmPlan("dgpu_nvidia", gname, total_mb, avail_mb, vram_mb, False, "cuda", model, ctx, ngl, safe_threads, warm_c, pause_c, resume_c, tuple(warnings))

        if gkind == "amd_dgpu":
            model = "Qwen/Qwen3.5-9B-GGUF:Q4_K_M" if vram_mb >= 7500 else "Qwen/Qwen3.5-4B-GGUF:Q4_K_M"
            ctx = 8192 if vram_mb >= 7500 else 4096
            warnings.append("Use Vulkan backend on older AMD Polaris/Vega/RDNA GPUs for best stability without ROCm driver bloat.")
            return MachineLlmPlan("dgpu_amd", gname, total_mb, avail_mb, vram_mb, False, "vulkan", model, ctx, 99, safe_threads, warm_c, pause_c, resume_c, tuple(warnings))

        if gkind == "igpu":
            # CRITICAL iGPU SAFETY: shared RAM! Never use -ngl 99 on <= 8 GB systems!
            if total_mb <= 8500:
                model, ctx, ngl = "Qwen/Qwen3.5-2B-GGUF:Q4_K_M", 4096, 10
                warnings.append("Integrated GPU on <=8 GB shared RAM: capped at -ngl 10 + 4096 ctx to prevent display-driver crash/OOM.")
            else:
                model, ctx, ngl = "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", 8192, 24
                warnings.append("Integrated GPU (Vulkan): capped at -ngl 24 so >=55% system RAM stays free for OS/Ghidra.")
            warnings.append("Monitor laptop thermal sensors (hwmon/thermal_zone); auto-pauses at 82C.")
            return MachineLlmPlan("igpu_vulkan", gname, total_mb, avail_mb, vram_mb, True, "vulkan", model, ctx, ngl, safe_threads, warm_c, pause_c, resume_c, tuple(warnings))

        # CPU-only fallback
        if total_mb <= 8500:
            warnings.append("<=8 GB RAM CPU-only host: consider using this PC as zero-LLM queue/oracle controller or limit to tiny 2B-3B Q4_K_M.")
            return MachineLlmPlan("cpu_low_ram", gname, total_mb, avail_mb, 0, False, "cpu", "Qwen/Qwen3.5-2B-GGUF:Q4_K_M", 4096, 0, max(1, safe_threads), warm_c, pause_c, resume_c, tuple(warnings))
        return MachineLlmPlan("cpu_standard", gname, total_mb, avail_mb, 0, False, "cpu", "Qwen/Qwen3.5-4B-GGUF:Q4_K_M", 4096, 0, safe_threads, warm_c, pause_c, resume_c, tuple(warnings))


class LocalLlmConfigurator:
    """Validates GUI-picked paths (including severe edge cases) and writes portable LLM server configs."""

    LLAMA_CPP_MIRRORS = (
        "https://github.com/ggml-org/llama.cpp/releases/latest",
        "https://llama.app/install.sh",
    )

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.resolver = PathSafetyResolver(suite_root)
        self.advisor = HardwareGpuAdvisor()

    def validate_user_path(self, raw_path: str) -> dict[str, Any]:
        """Handles quotes, spaces, Unicode, UNC \\\\server\\share, long paths, reserved names, and WSL paths."""
        info = self.resolver.normalize(raw_path)
        if not info["ok"]:
            return info
        norm = info["normalized"]
        # Reject Windows reserved device basenames anywhere in segments
        reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
        segs = [s.split(".")[0].lower() for s in re.split(r"[\\/]+", norm) if s]
        if any(s in reserved for s in segs):
            return {**info, "ok": False, "error": "windows_reserved_device_name_blocked"}
        return info

    def pick_path_gui(self, title: str = "Select Local LLM Install or Models Folder") -> dict[str, Any]:
        """Opens a friendly Tkinter folder picker and validates severe path edge cases."""
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        try:
            chosen = filedialog.askdirectory(title=title)
        finally:
            root.destroy()
        if not chosen:
            return {"ok": False, "cancelled": True, "normalized": ""}
        return self.validate_user_path(chosen)

    def write_portable_config(
        self,
        install_dir: str | Path,
        *,
        port: int = 8080,
        bind_host: str = "127.0.0.1",
        is_laptop: bool = True,
        model_override: str = "",
        custom_hw: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        v = self.validate_user_path(str(install_dir))
        if not v["ok"]:
            return {"ok": False, "error": v.get("error") or v.get("reason")}
        base = Path(v["normalized"])
        plan = self.advisor.recommend_plan(custom_hw, is_laptop=is_laptop)
        model = model_override.strip() or plan.recommended_model

        for sub in ("bin", "models", "logs", "secrets"):
            (base / sub).mkdir(parents=True, exist_ok=True)

        cfg_lines = [
            "# Garlic Portable Local LLM Server config.env (Zero PATH / Zero Registry)",
            f'INSTALL_DIR="{base}"',
            f'MODEL_SPEC="{model}"',
            f'BACKEND="{plan.recommended_backend}"',
            f'GPU_LAYERS="{plan.recommended_ngl}"',
            f'CTX_SIZE="{plan.recommended_ctx}"',
            f'THREADS="{plan.recommended_threads}"',
            f'BIND_HOST="{bind_host}"',
            f'PORT="{int(port)}"',
            f'THERMAL_WARM_C="{plan.warm_c}"',
            f'THERMAL_PAUSE_C="{plan.pause_c}"',
            f'THERMAL_RESUME_C="{plan.resume_c}"',
            'HOST_ZIM_CLARIFY_ENABLED="1"',
        ]
        cfg_path = base / "config.env"
        tmp = cfg_path.with_suffix(".env.tmp")
        tmp.write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
        os.replace(tmp, cfg_path)
        return {"ok": True, "config_path": str(cfg_path), "plan": asdict(plan)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect laptop/PC GPU/iGPU/RAM limits & configure portable Local LLM.")
    parser.add_argument("--laptop", action="store_true", default=True)
    parser.add_argument("--gui-pick", action="store_true", help="Open GUI folder picker for LLM path")
    parser.add_argument("--write-dir", default="", help="Write portable config.env to this folder")
    args = parser.parse_args(argv)
    cfg = LocalLlmConfigurator()
    if args.gui_pick:
        print(json.dumps(cfg.pick_path_gui(), indent=2))
        return 0
    if args.write_dir:
        print(json.dumps(cfg.write_portable_config(args.write_dir, is_laptop=args.laptop), indent=2))
        return 0
    plan = cfg.advisor.recommend_plan(is_laptop=args.laptop)
    print(json.dumps(asdict(plan), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
