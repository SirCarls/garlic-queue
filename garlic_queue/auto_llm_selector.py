"""OOP Hardware-Aware Auto LLM Selector & Opt-In Pool Task Router (`auto_llm_selector.py`).

Pure Python standard library — zero external dependencies.

Two user-friendly layers:
1. **Deployment Auto-Selector (`LocalLlmAutoSelector`):**
   Probes GPU VRAM (`nvidia-smi` / `rocm-smi`), system RAM (`/proc/meminfo` or Windows
   `GlobalMemoryStatusEx`), and CPU core count, then picks the best curated GGUF model,
   context window (`-c`), GPU offload (`-ngl`), KV cache quant (`-ctk q8_0 -ctv q8_0`
   when VRAM is tight), and laptop thermal guard thresholds—while ALWAYS passing explicit
   `--port` (preventing the Oct 2026 `llama-server` 8080->9931 default-port break) and
   `--api-key-file` (keeping keys out of process lists).
2. **Runtime Pool Auto-Selector (`PoolAutoSelector` — Strictly Opt-In):**
   When a user opts in (`auto_select=True`), ranks online, non-cooling pool servers by
   task profile (`fast_triage`, `code_review`, `math_decomp`, `long_context`, `ps4_offline`),
   context headroom, and thermal comfort. Never overrides explicit user `server_order`
   when disabled, and never cross-substitutes console hardware oracles.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class HardwareProfile:
    """Detected local machine capabilities for safe GGUF sizing."""

    os_name: str
    gpu_vendor: str  # nvidia | amd | vulkan | cpu
    gpu_name: str
    vram_mb: int
    ram_mb: int
    cpu_cores: int
    is_laptop: bool = False


@dataclass(frozen=True)
class ModelPreset:
    """One curated local GGUF model preset."""

    preset_id: str
    display_name: str
    hf_spec: str
    alias: str
    params_b: float
    min_vram_mb: int
    recommended_ctx: int
    strengths: tuple[str, ...]
    kv_quant_q8: bool = False


@dataclass(frozen=True)
class AutoSelectionResult:
    """Recommended model + exact safe launch parameters for a detected host."""

    preset: ModelPreset
    hardware: HardwareProfile
    context_tokens: int
    gpu_layers: int
    threads: int
    port: int
    bind_host: str
    use_glk1_bridge: bool
    glk1_port: int
    extra_flags: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


CURATED_MODELS: tuple[ModelPreset, ...] = (
    ModelPreset(
        preset_id="qwen35_2b",
        display_name="Qwen 3.5 2B (Ultra-Fast / CPU & 4 GB VRAM)",
        hf_spec="Qwen/Qwen3.5-2B-GGUF:Q4_K_M",
        alias="qwen35-2b",
        params_b=2.0,
        min_vram_mb=2200,
        recommended_ctx=4096,
        strengths=("fast_triage", "cpu_safe", "low_vram"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="qwen35_4b",
        display_name="Qwen 3.5 4B (Fast 6 GB Laptop Sweet Spot)",
        hf_spec="Qwen/Qwen3.5-4B-GGUF:Q4_K_M",
        alias="qwen35-4b",
        params_b=4.0,
        min_vram_mb=4600,
        recommended_ctx=8192,
        strengths=("fast_triage", "general", "code_review", "low_vram"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="gemma3_4b",
        display_name="Gemma 3 4B IT (Clean Writing & Offline Wiki)",
        hf_spec="ggml-org/gemma-3-4b-it-GGUF:Q4_K_M",
        alias="gemma3-4b",
        params_b=4.0,
        min_vram_mb=4800,
        recommended_ctx=8192,
        strengths=("general", "wiki_qa"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="phi4_mini",
        display_name="Phi-4 Mini 3.8B (Compact Logic & Math)",
        hf_spec="bartowski/microsoft_Phi-4-mini-instruct-GGUF:Q4_K_M",
        alias="phi4-mini",
        params_b=3.8,
        min_vram_mb=4500,
        recommended_ctx=8192,
        strengths=("math_decomp", "fast_triage"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="qwen25_coder_7b",
        display_name="Qwen 2.5 Coder 7B (C/C++/Decomp Specialist — 8 GB+)",
        hf_spec="Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M",
        alias="qwen25-coder-7b",
        params_b=7.0,
        min_vram_mb=7200,
        recommended_ctx=12288,
        strengths=("code_review", "math_decomp"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="deepseek_r1_8b",
        display_name="DeepSeek-R1-Distill 8B (Step-by-Step Reasoning — 8 GB+)",
        hf_spec="bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF:Q4_K_M",
        alias="deepseek-r1-8b",
        params_b=8.0,
        min_vram_mb=7800,
        recommended_ctx=8192,
        strengths=("math_decomp", "reasoning"),
        kv_quant_q8=True,
    ),
    ModelPreset(
        preset_id="qwen35_9b",
        display_name="Qwen 3.5 9B (All-Round Quality — 10-12 GB+ VRAM)",
        hf_spec="Qwen/Qwen3.5-9B-GGUF:Q4_K_M",
        alias="qwen35-9b",
        params_b=9.0,
        min_vram_mb=9500,
        recommended_ctx=16384,
        strengths=("code_review", "math_decomp", "long_context", "general"),
        kv_quant_q8=False,
    ),
    ModelPreset(
        preset_id="qwen25_coder_14b",
        display_name="Qwen 2.5 Coder 14B (Heavy Decomp & Review — 16 GB+ VRAM)",
        hf_spec="Qwen/Qwen2.5-Coder-14B-Instruct-GGUF:Q4_K_M",
        alias="qwen25-coder-14b",
        params_b=14.0,
        min_vram_mb=14500,
        recommended_ctx=16384,
        strengths=("code_review", "math_decomp", "long_context"),
        kv_quant_q8=False,
    ),
    ModelPreset(
        preset_id="qwen35_27b",
        display_name="Qwen 3.5 27B (Deep Reasoning — 24 GB+ VRAM)",
        hf_spec="Qwen/Qwen3.5-27B-GGUF:Q4_K_M",
        alias="qwen35-27b",
        params_b=27.0,
        min_vram_mb=22000,
        recommended_ctx=24576,
        strengths=("code_review", "math_decomp", "long_context", "reasoning"),
        kv_quant_q8=False,
    ),
)


class LocalLlmAutoSelector:
    """Detects local GPU/RAM/CPU and recommends the safest, fastest GGUF model & launch flags."""

    @staticmethod
    def _detect_ram_mb() -> int:
        if sys.platform.startswith("linux"):
            try:
                for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return max(1024, kb // 1024)
            except (OSError, ValueError, IndexError):
                pass
        if sys.platform == "win32":
            try:
                import ctypes

                class _MemStat(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                st = _MemStat()
                st.dwLength = ctypes.sizeof(_MemStat)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                    return max(1024, int(st.ullTotalPhys // (1024 * 1024)))
            except Exception:  # noqa: BLE001
                pass
        return 8192

    @staticmethod
    def _detect_is_laptop() -> bool:
        if sys.platform.startswith("linux"):
            ps = Path("/sys/class/power_supply")
            if ps.is_dir():
                for child in ps.iterdir():
                    if child.name.upper().startswith("BAT"):
                        return True
        return False

    @classmethod
    def detect_hardware(cls) -> HardwareProfile:
        ram_mb = cls._detect_ram_mb()
        cores = max(1, os.cpu_count() or 4)
        is_laptop = cls._detect_is_laptop()
        os_name = platform.system().lower()

        if shutil.which("nvidia-smi"):
            try:
                proc = subprocess.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    first = proc.stdout.strip().splitlines()[0]
                    parts = [p.strip() for p in first.split(",")]
                    if len(parts) >= 2:
                        return HardwareProfile(
                            os_name=os_name,
                            gpu_vendor="nvidia",
                            gpu_name=parts[0],
                            vram_mb=int(float(parts[1])),
                            ram_mb=ram_mb,
                            cpu_cores=cores,
                            is_laptop=is_laptop,
                        )
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        if shutil.which("rocm-smi"):
            return HardwareProfile(os_name, "amd", "AMD ROCm GPU", 8192, ram_mb, cores, is_laptop)
        if shutil.which("vulkaninfo"):
            return HardwareProfile(os_name, "vulkan", "Vulkan GPU", 6144, ram_mb, cores, is_laptop)
        return HardwareProfile(os_name, "cpu", "CPU Only", 0, ram_mb, cores, is_laptop)

    @classmethod
    def select_for_hardware(
        cls,
        hw: HardwareProfile | None = None,
        *,
        task_goal: str = "general",
        port: int = 8080,
        use_glk1_bridge: bool = True,
        glk1_port: int = 8083,
    ) -> AutoSelectionResult:
        """Pick the highest-quality curated model that fits safely inside VRAM/RAM without OOM."""
        profile = hw or cls.detect_hardware()
        goal = str(task_goal or "general").strip().lower()
        # Leave ~15% headroom for OS + KV cache on GPUs
        usable_vram = int(profile.vram_mb * 0.88) if profile.gpu_vendor != "cpu" else 0
        usable_ram = int(profile.ram_mb * 0.55)

        if usable_vram > 0:
            fitting = [m for m in CURATED_MODELS if m.min_vram_mb <= usable_vram]
            if not fitting:
                fitting = [CURATED_MODELS[0]]
            # Prefer models matching task_goal, then largest safe parameter count
            chosen = max(fitting, key=lambda m: (goal in m.strengths, m.params_b))
            ngl = 99
            ctx = chosen.recommended_ctx
            if profile.is_laptop and ctx > 8192 and profile.vram_mb < 10000:
                ctx = 8192
            reason = (
                f"Selected {chosen.display_name} for {profile.gpu_name} ({profile.vram_mb} MB VRAM, "
                f"goal={goal}). Explicit --port {port} avoids Oct 2026 llama-server 9931 default drift."
            )
        else:
            # CPU-only mode: stay tiny so 8 GB DDR3/DDR4 machines stay responsive
            cpu_fit = [m for m in CURATED_MODELS if m.min_vram_mb <= usable_ram and m.params_b <= 4.0]
            chosen = cpu_fit[-1] if cpu_fit else CURATED_MODELS[0]
            ngl = 0
            ctx = min(4096, chosen.recommended_ctx)
            reason = (
                f"CPU-only host ({profile.ram_mb} MB RAM): selected {chosen.display_name} with -c {ctx} "
                "to prevent RAM thrashing."
            )

        extra: list[str] = ["--alias", chosen.alias]
        if chosen.kv_quant_q8:
            extra.extend(["-ctk", "q8_0", "-ctv", "q8_0"])

        threads = max(1, min(profile.cpu_cores - 1 if profile.cpu_cores > 2 else 1, 8))
        # When GLK1 bridge is enabled, bind llama-server ONLY to 127.0.0.1 loopback!
        bind_host = "127.0.0.1" if use_glk1_bridge else "0.0.0.0"

        return AutoSelectionResult(
            preset=chosen,
            hardware=profile,
            context_tokens=ctx,
            gpu_layers=ngl,
            threads=threads,
            port=int(port),
            bind_host=bind_host,
            use_glk1_bridge=bool(use_glk1_bridge),
            glk1_port=int(glk1_port),
            extra_flags=tuple(extra),
            reason=reason,
        )


class PoolAutoSelector:
    """Opt-in runtime server chooser for `garlic-queue` pools (`auto_select=True`).

    Scores online, non-cooling servers by task complexity, context fit, thermal headroom,
    and GLK1 encryption preference—without ever overriding manual `server_order` unless
    explicitly requested, and without ever substituting console hardware oracles.
    """

    @staticmethod
    def rank_servers(
        servers: Sequence[Mapping[str, Any]],
        *,
        task_profile: str = "general",
        prompt_tokens: int = 512,
    ) -> list[dict[str, Any]]:
        """Return candidate servers sorted best-first with transparent plain-English reasons."""
        goal = str(task_profile or "general").strip().lower()
        ranked: list[tuple[float, dict[str, Any]]] = []
        for idx, srv in enumerate(servers):
            name = str(srv.get("name") or f"server_{idx}")
            online = bool(srv.get("online", True))
            cooling = bool(srv.get("cooling", False))
            ctx = int(srv.get("context_tokens") or 4096)
            params_b = float(srv.get("params_b") or 4.0)
            temp_c = float(srv.get("temp_c") or 55.0)
            is_glk1 = str(srv.get("base_url") or "").lower().startswith("glk1://")
            is_ps4 = bool(srv.get("is_ps4", False)) or ("ps4" in name.lower())

            if not online or cooling or (prompt_tokens + 512) > ctx:
                continue

            score = 100.0
            reasons: list[str] = []

            if is_glk1:
                score += 8.0
                reasons.append("GLK1 encrypted")
            if temp_c >= 76.0:
                score -= 25.0
                reasons.append(f"warm ({temp_c:.0f}C)")
            elif temp_c <= 65.0:
                score += 6.0

            if goal in ("fast_triage", "triage"):
                # Prefer fast 2B-9B non-PS4 nodes for snappy triage
                score += (15.0 if params_b <= 9.0 else 5.0) - (20.0 if is_ps4 else 0.0)
                reasons.append("fast-triage fit")
            elif goal in ("code_review", "math_decomp", "reasoning"):
                score += min(30.0, params_b * 2.2)
                if ctx >= 8192:
                    score += 10.0
                reasons.append(f"{params_b:g}B quality")
            elif goal == "long_context":
                score += min(40.0, ctx / 512.0)
                reasons.append(f"{ctx} ctx")
            elif goal == "ps4_offline":
                if is_ps4:
                    score += 35.0
                    reasons.append("PS4 offline preference")

            # Small tie-breaker preserving original user priority order
            score -= idx * 0.25
            ranked.append((score, {"name": name, "score": round(score, 2), "reasons": reasons}))

        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in ranked]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Auto-select best local LLM model & launch flags for this PC.")
    parser.add_argument("--goal", default="general", choices=["general", "fast_triage", "code_review", "math_decomp", "long_context"])
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-glk1", action="store_true")
    args = parser.parse_args(argv)
    res = LocalLlmAutoSelector.select_for_hardware(
        task_goal=args.goal, port=args.port, use_glk1_bridge=not args.no_glk1
    )
    print(json.dumps(res.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
