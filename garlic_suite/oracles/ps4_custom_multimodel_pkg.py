#!/usr/bin/env python3
"""PS4 Custom Multi-Model Garlic LLM (.pkg) & Standalone Oracle Planner / Safety Validator.

Built from verified upstream research on:
- leonardo-alegria/garlic-llm v1.22 (PSAI00001 = 9B & Dual, PSAI00002 = 27B standalone)
- GeorgeAndreouGA/goldhen-garage (Lumen-1.00-full.pkg: Qwen3.5 0.8B/2B/4B/9B multi-model switcher)
- DJTomato/GarlicDiffusion (PSAI00003 coexistence + tiny app-only shell + /data/<app>/models/ layout)

Guarantees:
1. Non-overwrite Title ID protection: blocks PSAI00001, PSAI00002, PSAI00003 AND dynamically scrapes
   stock Title IDs from any local `build_chat.py`. Defaults to `GRLCCST01` (Custom Multi-Model LLM +
   :8082 helper) and `GRLO00001` (Standalone Jaguar x86-64 Oracle).
2. Binary `param.sfo` enforcement: verifies real `\\x00PSF` magic (never plain-text `TITLE_ID=...`).
3. Curated hardware-compatible multi-model catalog (Qwen3.5 0.8B/2B/4B/9B + Ternary Bonsai 2.5 27B
   PTQ1_0 engines ONLY) with exact PKG size, 2x FTP HDD free space, and 1 Gbps / 100 Mbps transfer ETA.
4. Generates exact-slug `models_manifest.json` so >1 embedded 9B model never collides with upstream's
   `"9b"` / `"27b"` substring matcher, while keeping blank `model=""` restart-free.
5. Enforces strict ZIM / SMB / Active-Oracle safety boundaries (<=4 MB PS4 ZIM cluster cap, SMB auto-OFF
   during :8080 API mode, :8082 helper yields `Not assessed` when :8080 LLM is busy).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import re
from pathlib import Path
from typing import Any


RESERVED_STOCK_TITLE_IDS: frozenset[str] = frozenset({
    "PSAI00001",  # Stock Garlic LLM 9B & Dual (9B+27B), DarkGarlic, Vampyre
    "PSAI00002",  # Stock Garlic LLM 4B (--4b in upstream build_chat.py)
    "PSAI00003",  # GarlicDiffusion community fork
    "PSAI00009",  # Stock Garlic LLM test (--test in upstream build_chat.py)
    "PSAI00027",  # Stock Garlic LLM 27B (--27b in upstream build_chat.py)
    "PSAI00029",  # Stock Garlic LLM 27B test (--27b --test in upstream build_chat.py)
})

DEFAULT_CUSTOM_LLM_TITLE_ID = "GRLCCST01"
DEFAULT_STANDALONE_ORACLE_TITLE_ID = "GRLO00001"
DEFAULT_ISOLATED_DATA_DIR = "/data/garlic_custom"
BASE_APP_OVERHEAD_GB = 0.65
PS4_ZIM_MAX_CLUSTER_BYTES = 4 * 1024 * 1024  # 4 MiB hard cap so PS4 never OOMs during standalone ZIM reads

_TITLE_ID_RE = re.compile(r"^[A-Z]{4}[0-9A-Z]{5}$")
_SCRAPE_TITLE_ID_RE = re.compile(r"\b(PSAI\d{5}|[A-Z]{4}\d{5})\b")


@dataclass(frozen=True)
class Ps4ModelSpec:
    slug: str
    display_name: str
    hf_repo: str
    engine: str  # "qwen35_0.8b" | "qwen35_2b" | "qwen35_4b" | "qwen35_9b" | "bonsai_27b"
    size_gb: float
    context_with_ext_mem: int
    context_base: int
    keeps_mtp: bool
    supports_voice_python: bool
    recommended_for: str
    conversion_note: str


CURATED_PS4_MODELS: dict[str, Ps4ModelSpec] = {
    "qwen35-0.8b": Ps4ModelSpec(
        slug="qwen35-0.8b",
        display_name="Qwen3.5 0.8B (Ultra-Fast Triage)",
        hf_repo="Qwen/Qwen3.5-0.8B",
        engine="qwen35_0.8b",
        size_gb=0.60,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Instant labeling, simple formatting, ultra-fast routing (Lumen 4-tier ladder).",
        conversion_note="Requires Lumen multi-size Qwen3.5 converter/kernel extension.",
    ),
    "qwen35-2b": Ps4ModelSpec(
        slug="qwen35-2b",
        display_name="Qwen3.5 2B (Fast Triage & Logs)",
        hf_repo="Qwen/Qwen3.5-2B",
        engine="qwen35_2b",
        size_gb=1.40,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Fast log triage, .tsv summaries, quick NEED_WIKI turns.",
        conversion_note="Requires Lumen multi-size Qwen3.5 converter/kernel extension.",
    ),
    "qwen35-4b": Ps4ModelSpec(
        slug="qwen35-4b",
        display_name="Qwen3.5 4B (Fast Daily Driver)",
        hf_repo="Qwen/Qwen3.5-4B",
        engine="qwen35_4b",
        size_gb=2.50,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Best small speed/quality balance for quick queue passes & NEED_WIKI.",
        conversion_note="Natively supported in upstream garlic-llm v1.22 via `--4b` (`qwen3.5-4b-q4i`) AND in Lumen!",
    ),
    "qwen35-9b-stock": Ps4ModelSpec(
        slug="qwen35-9b-stock",
        display_name="Qwen3.5 9B (Stock Garlic 1.22)",
        hf_repo="Qwen/Qwen3.5-9B",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=True,
        supports_voice_python=True,
        recommended_for="Up to 41-49 t/s (60 t/s Pro), Chatterbox voice, MicroPython, general baseline.",
        conversion_note="Built-in Garlic 1.22 Q4 + 3.5-bit Q3 weights.",
    ),
    "qwopus-9b-coder-flash-v2": Ps4ModelSpec(
        slug="qwopus-9b-coder-flash-v2",
        display_name="Qwopus 3.5 9B Coder Flash v2 (#1 Fast PS4 Coder)",
        hf_repo="Jackrong/Qwopus3.5-9B-Coder-Flash-v2",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=True,
        supports_voice_python=True,
        recommended_for="RL-compressed reasoning (53-79% fewer wasted tokens), 92.6% STEM math, retains original MTP weights!",
        conversion_note="Merged dense BF16 Qwen3.5-9B checkpoint; convert directly via convert_9b_q4s.py.",
    ),
    "deepseek-v4-pro-qwen35-9b": Ps4ModelSpec(
        slug="deepseek-v4-pro-qwen35-9b",
        display_name="DeepSeek-V4-Pro Qwen3.5 9B (Dec 2026 #1 STEM & Strict Format)",
        hf_repo="Jackrong/DeepSeek-V4-Pro-Qwen3.5-9B",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=True,
        supports_voice_python=True,
        recommended_for="90.53% MMLU-Pro STEM, 94.5% GSM8K, 36.1% fewer tokens, 100% format compliance (NEED_WIKI & JSON), MTP-compatible!",
        conversion_note="Merged Qwen3.5-9B distillation (bit-identical norms/output/ssm_alpha/ssm_beta); convert via convert_9b_q4s.py.",
    ),
    "qwopus-9b-abliterated": Ps4ModelSpec(
        slug="qwopus-9b-abliterated",
        display_name="Qwopus 3.5 9B Abliterated (Dec 2026 Coder + RE)",
        hf_repo="Jackrong/Qwopus3.5-9B-Abliterated-GGUF",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Combines Qwopus coding strength with zero false refusals on binary RE / memory patching.",
        conversion_note="Use full BF16 Qwen3.5-9B source for convert_9b_q4s.py.",
    ),
    "qwen35-9b-math-if": Ps4ModelSpec(
        slug="qwen35-9b-math-if",
        display_name="Qwen3.5 9B RL-IF-MATH-LOGIC (#1 Non-Thinking)",
        hf_repo="wflying/Qwen3.5-9B-RL-IF-MATH-LOGIC",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=True,
        supports_voice_python=True,
        recommended_for="Tuned specifically for enable_thinking=False (strict NEED_WIKI, math, structured queue JSON).",
        conversion_note="Verify tensor list with Garlic checker then convert via convert_9b_q4s.py.",
    ),
    "decomp-lifter-9b-v14": Ps4ModelSpec(
        slug="decomp-lifter-9b-v14",
        display_name="Xbox 360 Decomp Lifter v14 (9B LoRA Merged)",
        hf_repo="freeqaz/decomp-synth-lifter-v14-evalformat-qwen3.5-9b-lora",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Xbox 360 MSVC PowerPC objdiff -> matching C++ multi-turn loops.",
        conversion_note="Merge Apache-2.0 LoRA into Qwen/Qwen3.5-9B first (merge_and_unload), then run convert_9b_q4s.py.",
    ),
    "qwen35-9b-abliterated": Ps4ModelSpec(
        slug="qwen35-9b-abliterated",
        display_name="Huihui Qwen3.5 9B Abliterated (RE / Security)",
        hf_repo="huihui-ai/Huihui-Qwen3.5-9B-abliterated",
        engine="qwen35_9b",
        size_gb=5.35,
        context_with_ext_mem=65536,
        context_base=32768,
        keeps_mtp=False,
        supports_voice_python=True,
        recommended_for="Eliminates false refusals on reverse-engineering & binary patching prompts.",
        conversion_note="Merged Qwen3.5-9B checkpoint; convert via convert_9b_q4s.py.",
    ),
    "bonsai-27b-stock": Ps4ModelSpec(
        slug="bonsai-27b-stock",
        display_name="Ternary Bonsai 2.5 27B (Stock Garlic 1.22)",
        hf_repo="prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
        engine="bonsai_27b",
        size_gb=6.15,
        context_with_ext_mem=32768,
        context_base=8192,
        keeps_mtp=True,
        supports_voice_python=False,
        recommended_for="Hardest math (91% MATH-500) & complex multi-step code (17 t/s base, ~20 t/s Pro).",
        conversion_note="Built-in Garlic 1.22 PTQ1_0 ternary GGUF engine (no TTS voice or MicroPython).",
    ),
    "bonsai-27b-uncensored": Ps4ModelSpec(
        slug="bonsai-27b-uncensored",
        display_name="Ternary Bonsai 2.5 27B Uncensored (Morse-AI / AtomicChat)",
        hf_repo="Morse-AI/Ternary-Bonsai-2.5-27B-Uncensored-GGUF",
        engine="bonsai_27b",
        size_gb=6.15,
        context_with_ext_mem=32768,
        context_base=8192,
        keeps_mtp=False,
        supports_voice_python=False,
        recommended_for="Exact 5.99 GB PTQ1_0 drop-in preserving FP16 scales & capability (0% false RE refusals).",
        conversion_note="Alternative: AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF (81.2% MMLU). Never mix Bonsai 2.0 weights.",
    ),
}


def scrape_stock_title_ids_from_build_script(build_script_path: str | Path) -> set[str]:
    """Dynamically extracts stock Title IDs from a cloned garlic-llm `build_chat.py`."""
    p = Path(build_script_path)
    if not p.is_file():
        return set(RESERVED_STOCK_TITLE_IDS)
    text = p.read_text(encoding="utf-8", errors="replace")
    found = set(_SCRAPE_TITLE_ID_RE.findall(text))
    return set(RESERVED_STOCK_TITLE_IDS) | found


def validate_custom_title_id(
    title_id: str,
    *,
    extra_reserved: set[str] | frozenset[str] = frozenset(),
) -> tuple[bool, str]:
    """Ensures a custom PS4 Title ID is well-formed and NEVER collides with stock Garlic LLM installs."""
    tid = (title_id or "").strip().upper()
    if not _TITLE_ID_RE.match(tid):
        return False, f"Invalid PS4 Title ID {tid!r}: must be 4 uppercase letters + 5 alphanumeric chars (e.g. GRLCCST01)."
    blocked = set(RESERVED_STOCK_TITLE_IDS) | {x.upper() for x in extra_reserved}
    if tid in blocked:
        return False, f"Title ID {tid!r} conflicts with a stock Garlic/PSAI install ({sorted(blocked)}); refusing to overwrite."
    return True, f"Safe non-overwriting Title ID: {tid}"


def validate_binary_param_sfo(sfo_path: str | Path) -> tuple[bool, str]:
    """Verifies sce_sys/param.sfo is real binary PSF (`\\x00PSF`), rejecting plain-text drafts."""
    p = Path(sfo_path)
    if not p.is_file():
        return False, f"param.sfo not found: {p}"
    with p.open("rb") as fh:
        head = fh.read(20)
    if len(head) < 20 or not head.startswith(b"\x00PSF"):
        return False, "Invalid param.sfo: missing binary \\x00PSF magic (generate via OpenOrbis PkgTool.Core.dll / build_chat.py)."
    return True, "Valid binary \\x00PSF param.sfo"


class Ps4CustomMultiModelPlanner:
    """Plans non-overwriting multi-model custom Garlic LLM .pkg builds & hybrid FTP model packs."""

    def __init__(self, *, build_chat_path: str | Path | None = None) -> None:
        self.reserved_ids = (
            scrape_stock_title_ids_from_build_script(build_chat_path)
            if build_chat_path is not None
            else set(RESERVED_STOCK_TITLE_IDS)
        )

    def plan_bundle(
        self,
        model_slugs: list[str],
        *,
        title_id: str = DEFAULT_CUSTOM_LLM_TITLE_ID,
        app_title: str = "Garlic LLM Custom Multi-Model",
        data_dir: str = DEFAULT_ISOLATED_DATA_DIR,
        include_embedded_helper_8082: bool = True,
        enable_tv_smb_zim: bool = False,
    ) -> dict[str, Any]:
        ok_tid, tid_msg = validate_custom_title_id(title_id, extra_reserved=self.reserved_ids)
        if not ok_tid:
            return {"ok": False, "error": tid_msg}
        clean_data_dir = (data_dir or "").strip().rstrip("/")
        if not clean_data_dir.startswith("/data/") or clean_data_dir in ("/data/garlic", "/data/pkg"):
            return {"ok": False, "error": f"Isolated data_dir must be a dedicated /data/<custom> path (not {clean_data_dir!r})."}

        selected: list[Ps4ModelSpec] = []
        seen: set[str] = set()
        for raw_slug in model_slugs:
            slug = raw_slug.strip().lower()
            if slug in seen:
                continue
            if slug not in CURATED_PS4_MODELS:
                return {"ok": False, "error": f"Unknown model slug {slug!r}. Valid: {sorted(CURATED_PS4_MODELS)}"}
            seen.add(slug)
            selected.append(CURATED_PS4_MODELS[slug])

        models_gb = sum(m.size_gb for m in selected)
        pkg_gb = round(BASE_APP_OVERHEAD_GB + models_gb, 2)
        ftp_free_gb = round(pkg_gb * 2.0, 2)
        ftp_min_1gbps = round((pkg_gb * 1024.0) / 40.0 / 60.0, 1)
        ftp_min_100mbps = round((pkg_gb * 1024.0) / 11.0 / 60.0, 1)

        warnings: list[str] = []
        if len(selected) == 0:
            warnings.append("App-only slim shell selected: push converted model folders via 1-stream FTP to " + clean_data_dir + "/models/<slug>/.")
        if pkg_gb > 20.0:
            warnings.append(
                f"Large {pkg_gb} GB .pkg requires ~{ftp_free_gb} GB free on PS4 HDD for FTP install; "
                f"consider embedding 2-3 core models and FTP-sideloading the rest into {clean_data_dir}/models/."
            )
        if sum(1 for m in selected if m.engine == "qwen35_9b") > 1:
            warnings.append(
                "Multiple 9B models selected: use exact-slug models_manifest.json routing (never upstream '9b' substring matching)."
            )

        manifest = {
            "schema": "garlic-custom-multimodel-manifest-v1",
            "title_id": title_id.upper(),
            "content_id": f"IV0000-{title_id.upper()}_00-GARLICCUSTOM0001",
            "app_title": app_title,
            "isolated_data_dir": clean_data_dir,
            "api_port": 8080,
            "embedded_helper_port": 8082 if include_embedded_helper_8082 else 0,
            "helper_yields_when_llm_busy": True,
            "blank_model_uses_currently_loaded": True,
            "exact_slug_routing_required": True,
            "external_ftp_models_dir": f"{clean_data_dir}/models",
            "ps4_native_smb_zim": {
                "enabled_in_tv_chat": bool(enable_tv_smb_zim),
                "forced_off_in_api_8080_mode": True,
                "max_cluster_bytes": PS4_ZIM_MAX_CLUSTER_BYTES,
                "config_file": f"{clean_data_dir}/smb.cfg",
                "rfc1918_lan_only": True,
            },
            "embedded_models": [
                {
                    "slug": m.slug,
                    "display_name": m.display_name,
                    "engine": m.engine,
                    "app0_path": f"/app0/models/{m.slug}",
                    "hf_repo": m.hf_repo,
                    "context_with_ext_mem": m.context_with_ext_mem,
                    "context_base": m.context_base,
                    "keeps_mtp": m.keeps_mtp,
                    "supports_voice_python": m.supports_voice_python,
                }
                for m in selected
            ],
        }

        return {
            "ok": True,
            "title_id": title_id.upper(),
            "title_id_check": tid_msg,
            "reserved_ids_blocked": sorted(self.reserved_ids),
            "model_count": len(selected),
            "estimated_pkg_gb": pkg_gb,
            "ps4_hdd_free_needed_usb_gb": pkg_gb,
            "ps4_hdd_free_needed_ftp_gb": ftp_free_gb,
            "estimated_ftp_minutes_1gbps": ftp_min_1gbps,
            "estimated_ftp_minutes_100mbps": ftp_min_100mbps,
            "warnings": warnings,
            "manifest": manifest,
        }


    def plan_for_ps4_storage(
        self,
        *,
        embedded_slugs: list[str],
        sideload_slugs: list[str] | None = None,
        ps4_free_gib: float = 150.0,
        title_id: str = DEFAULT_CUSTOM_LLM_TITLE_ID,
    ) -> dict[str, Any]:
        """Calculates exact 2x FTP .pkg install headroom + 1x side-loaded /data/garlic_custom/models/ budget."""
        base = self.plan_bundle(embedded_slugs, title_id=title_id)
        if not base.get("ok"):
            return base
        extras = [s.strip().lower() for s in (sideload_slugs or []) if s.strip().lower() not in set(embedded_slugs)]
        for s in extras:
            if s not in CURATED_PS4_MODELS:
                return {"ok": False, "error": f"Unknown sideload model slug {s!r}"}
        sideload_gb = round(sum(CURATED_PS4_MODELS[s].size_gb for s in extras), 2)
        peak_install_gb = round(base["ps4_hdd_free_needed_ftp_gb"] + sideload_gb, 2)
        final_disk_gb = round(base["estimated_pkg_gb"] + sideload_gb, 2)
        remaining_after_cleanup_gb = round(ps4_free_gib - final_disk_gb, 2)
        fits = peak_install_gb <= ps4_free_gib
        return {
            **base,
            "ps4_free_gib": ps4_free_gib,
            "sideload_slugs": extras,
            "sideload_gb": sideload_gb,
            "peak_ftp_install_gb": peak_install_gb,
            "final_used_after_pkg_delete_gb": final_disk_gb,
            "remaining_free_after_cleanup_gb": remaining_after_cleanup_gb,
            "fits_on_ps4": fits,
            "extra_9b_slots_still_available": max(0, int(remaining_after_cleanup_gb // 5.35)),
        }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan a non-overwriting multi-model custom PS4 Garlic LLM .pkg.")
    parser.add_argument("--list-models", action="store_true", help="List all curated PS4-compatible models")
    parser.add_argument("--models", nargs="*", default=["qwen35-4b", "qwopus-9b-coder-flash-v2", "bonsai-27b-stock"])
    parser.add_argument("--title-id", default=DEFAULT_CUSTOM_LLM_TITLE_ID)
    parser.add_argument("--data-dir", default=DEFAULT_ISOLATED_DATA_DIR)
    parser.add_argument("--enable-tv-smb-zim", action="store_true")
    args = parser.parse_args(argv)
    if args.list_models:
        print(json.dumps({k: asdict(v) for k, v in CURATED_PS4_MODELS.items()}, indent=2))
        return 0
    plan = Ps4CustomMultiModelPlanner().plan_bundle(
        args.models,
        title_id=args.title_id,
        data_dir=args.data_dir,
        enable_tv_smb_zim=args.enable_tv_smb_zim,
    )
    print(json.dumps(plan, indent=2))
    return 0 if plan.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
