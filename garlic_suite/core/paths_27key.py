"""Board-Wide 27+15 (42-Key) Portable Path Resolver (4-layer cascade: override -> GARLIC_PATH_* env -> paths.json -> portable default).

Preserves 100% backward compatibility with the original 27 keys in `resolve_all()`, while exposing 15
additional user-configurable path keys in `resolve_extended()` (ZIM multi-directories, PS4 custom fork,
PS4 model staging, PS4 PKG output, Local LLM GGUF/bin dirs, Ghidra 12.2, JDK 25, ReXGlue, decomp projects,
private non-release modules, FTP staging, Xbox 360 USB staging, backups, and NIM config).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_27_PATH_TEMPLATES: dict[str, str] = {
    "package_root": "{package_root}",
    "base_dir": "{package_root}/.garlic_portable",
    "garlic_queue_dir": "{package_root}",
    "settings_toml_path": "{base_dir}/settings.toml",
    "devices_json_path": "{base_dir}/devices.json",
    "paths_json_path": "{base_dir}/paths.json",
    "data_dir": "{base_dir}/data",
    "jobs_dir": "{data_dir}/jobs",
    "reports_dir": "{data_dir}/reports",
    "slots_dir": "{data_dir}/slots",
    "logs_dir": "{data_dir}/logs",
    "cache_dir": "{base_dir}/cache",
    "keys_dir": "{base_dir}/secrets/keys",
    "state_dir": "{base_dir}/state",
    "killswitch_flag": "{package_root}/GARLIC_MASTER_OFF",
    "thermal_json_path": "{state_dir}/thermal.json",
    "queue_dir": "{data_dir}/queue",
    "sweeps_dir": "{package_root}/sweeps",
    "sweeps_baselines_dir": "{sweeps_dir}/baselines",
    "sweeps_feeds_dir": "{sweeps_dir}/feeds",
    "golden_corpus_path": "{data_dir}/golden_corpus.json",
    "zim_dir": "{data_dir}/zims",
    "python_dir": "{package_root}/tools/runtime/python",
    "tools_dir": "{package_root}/tools",
    "rea_isolated_dir": "{tools_dir}/rea_isolated",
    "usb_stage_dir": "{base_dir}/usb_stage",
    "ps2_usb_stage_dir": "{usb_stage_dir}/GARLIC_PS2",
}

EXTENDED_15_USER_PATH_TEMPLATES: dict[str, str] = {
    "zim_extra_dirs_json": "{base_dir}/zim_paths.json",           # Multi-folder local/USB/SMB .zim list synced to PS4
    "ps4_custom_fork_dir": "{tools_dir}/garlic_llm_custom_fork",  # Local clone of user's custom garlic-llm fork
    "ps4_custom_models_stage_dir": "{data_dir}/ps4_models_stage", # Converted Qwen3.5 / Bonsai 2.5 folders for embed or FTP
    "ps4_pkg_output_dir": "{data_dir}/ps4_pkgs",                  # Built custom .pkg files (keep on drive with 60+ GB free)
    "local_llm_models_dir": "{data_dir}/local_llm/models",        # PC/laptop .gguf models folder (local SSD or NAS)
    "local_llm_bin_dir": "{tools_dir}/llama_cpp/bin",             # Portable llama-server binaries folder
    "ghidra_install_dir": "{tools_dir}/re_toolchain/ghidra",      # Portable Ghidra 12.2 install directory
    "jdk_home_dir": "{tools_dir}/re_toolchain/jdk25",             # Portable Temurin JDK 25 directory
    "rexglue_sdk_dir": "{tools_dir}/recomp/rexglue_sdk",          # ReXGlue SDK directory
    "decomp_projects_root": "{base_dir}/projects",                # Parent folder for user's decompilation projects
    "private_modules_dir": "{base_dir}/private_modules",          # User local non-release plugins (excluded from releases)
    "ftp_staging_dir": "{base_dir}/ftp_stage",                    # Pre-validated console binaries ready for LAN transfer
    "x360_usb_stage_dir": "{usb_stage_dir}/X360_BADAVATAR",       # Xbox 360 ABadAvatar + XeUnshackle staging path
    "backup_exports_dir": "{data_dir}/backups",                   # Handover .md reports & regression baseline backups
    "nim_config_dir": "{base_dir}/nim",                           # Isolated optional NVIDIA NIM config & 0600 key dir
}

ALL_42_PATH_TEMPLATES: dict[str, str] = {
    **DEFAULT_27_PATH_TEMPLATES,
    **EXTENDED_15_USER_PATH_TEMPLATES,
}


class PortablePathRegistry:
    """Resolves all 27 core + 15 extended configurable path keys without altering host PATH/Registry."""

    def __init__(self, package_root: str | Path | None = None, overrides: dict[str, str] | None = None) -> None:
        self.package_root = Path(package_root).resolve() if package_root else Path(__file__).resolve().parents[2]
        self.overrides = dict(overrides or {})
        self._file_templates: dict[str, str] = {}
        self._paths_json_file = self.package_root / ".garlic_portable" / "paths.json"
        if self._paths_json_file.is_file():
            try:
                self._file_templates = json.loads(self._paths_json_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                self._file_templates = {}

    def _resolve_map(self, base_templates: dict[str, str]) -> dict[str, str]:
        merged = dict(base_templates)
        for k, v in self._file_templates.items():
            if k in merged:
                merged[k] = str(v)
        for key in list(merged):
            env_val = os.environ.get(f"GARLIC_PATH_{key.upper()}", "").strip()
            if env_val:
                merged[key] = env_val
        for k, v in self.overrides.items():
            if k in merged:
                merged[k] = str(v)

        resolved: dict[str, str] = {"package_root": str(self.package_root)}
        for _ in range(6):
            for k, tmpl in merged.items():
                if k == "package_root":
                    continue
                val = str(tmpl)
                for rk, rv in resolved.items():
                    val = val.replace("{" + rk + "}", rv)
                resolved[k] = val
        return {k: resolved[k] for k in base_templates}

    def resolve_all(self) -> dict[str, str]:
        """Returns the original 27 core keys (100% backward compatible)."""
        return self._resolve_map(DEFAULT_27_PATH_TEMPLATES)

    def resolve_extended(self) -> dict[str, str]:
        """Returns all 42 user-configurable path keys (27 core + 15 extended)."""
        return self._resolve_map(ALL_42_PATH_TEMPLATES)

    def get(self, key: str) -> Path:
        all_paths = self.resolve_extended()
        if key not in all_paths:
            raise KeyError(f"Unknown path key {key!r}. Valid keys: {sorted(all_paths)}")
        return Path(all_paths[key])

    def save_user_overrides(self, updates: dict[str, str]) -> Path:
        """Persists user-configured path overrides atomically into `.garlic_portable/paths.json`."""
        valid = {k: str(v) for k, v in updates.items() if k in ALL_42_PATH_TEMPLATES}
        self._file_templates.update(valid)
        self._paths_json_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._paths_json_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._file_templates, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self._paths_json_file)
        return self._paths_json_file

    def save_zim_paths(self, zim_dirs: list[str | Path]) -> list[str]:
        """Saves primary `zim_dir` + multi-path `zim_paths.json` list (local/USB/SMB) for garlic-queue & PS4 sync."""
        clean = [str(p).strip() for p in zim_dirs if str(p).strip()]
        if clean:
            self.save_user_overrides({"zim_dir": clean[0]})
        list_file = self.get("zim_extra_dirs_json")
        list_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = list_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"zim_paths": clean}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, list_file)
        return clean

    def load_zim_paths(self) -> list[str]:
        """Reads configured multi-directory `.zim` list (falling back to primary `zim_dir`)."""
        list_file = self.get("zim_extra_dirs_json")
        if list_file.is_file():
            try:
                arr = json.loads(list_file.read_text(encoding="utf-8")).get("zim_paths") or []
                if isinstance(arr, list) and arr:
                    return [str(x) for x in arr if str(x).strip()]
            except Exception:  # noqa: BLE001
                pass
        return [str(self.get("zim_dir"))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or configure board-wide 27+15 (42-key) portable paths.")
    parser.add_argument("--key", default="", help="Print a single resolved path key")
    parser.add_argument("--all-42", action="store_true", help="Print all 42 user-configurable path keys")
    parser.add_argument("--set-zim-path", action="append", default=[], help="Persist one or more .zim directories")
    args = parser.parse_args(argv)
    reg = PortablePathRegistry()
    if args.set_zim_path:
        saved = reg.save_zim_paths(args.set_zim_path)
        print(json.dumps({"saved_zim_paths": saved, "paths_json": str(reg._paths_json_file)}, indent=2))
        return 0
    if args.key:
        print(str(reg.get(args.key)))
        return 0
    print(json.dumps(reg.resolve_extended() if args.all_42 else reg.resolve_all(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
