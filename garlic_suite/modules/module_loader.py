"""Unified Extended + Private/Non-Release Module Registry & Safe Sandbox Loader.

- Indexes all built-in extended OOP modules across `garlic_suite` and `garlic_queue_dropin/builtin_modules`.
- Safely auto-discovers user private / non-release `.py` modules from any user-configured local directory
  (for example a local mirror of `Private_non-release-scripts/modules`) without ever copying private scripts
  into public release archives or mutating `sys.path` globally.
- Obeys `MasterKillSwitch` (`GARLIC_MASTER_OFF`) before invoking any module.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.core.killswitch import MasterKillSwitch


@dataclass
class LoadedModuleEntry:
    name: str
    scope: str  # builtin_extended | private_local
    path: str
    request_word: str
    about: str
    enabled: bool = True
    load_error: str = ""


class ExtendedAndPrivateModuleLoader:
    """Discovers, validates, and executes both extended suite plugins and user private modules."""

    def __init__(self, suite_root: str | Path | None = None, private_dirs: list[str | Path] | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.resolver = PathSafetyResolver(self.suite_root)
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.private_dirs: list[str] = [str(p) for p in (private_dirs or [])]
        self.entries: dict[str, LoadedModuleEntry] = {}
        self._callables: dict[str, Any] = {}

    def add_private_dir(self, raw_dir: str | Path) -> dict[str, Any]:
        info = self.resolver.normalize(raw_dir)
        if info["ok"] and info["normalized"] and info["normalized"] not in self.private_dirs:
            self.private_dirs.append(info["normalized"])
        return info

    def _load_plugin_file(self, pf: Path, scope: str) -> LoadedModuleEntry:
        try:
            spec = importlib.util.spec_from_file_location(f"garlic_mod_{scope}_{pf.stem}", pf)
            if spec is None or spec.loader is None:
                raise RuntimeError("importlib spec loader unavailable")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            name = str(getattr(mod, "NAME", pf.stem))
            about = str(getattr(mod, "ABOUT", f"Custom {scope} module ({pf.name})"))
            word = str(getattr(mod, "REQUEST_WORD", pf.stem.upper()[:14]))
            if hasattr(mod, "helper") and callable(mod.helper):
                self._callables[name] = mod.helper()
            elif hasattr(mod, "run") and callable(mod.run):
                self._callables[name] = mod
            return LoadedModuleEntry(name=name, scope=scope, path=str(pf), request_word=word, about=about)
        except Exception as exc:  # noqa: BLE001
            return LoadedModuleEntry(
                name=pf.stem, scope=scope, path=str(pf), request_word="", about=f"Failed to load {pf.name}",
                enabled=False, load_error=str(exc),
            )

    def discover_all(self) -> dict[str, Any]:
        self.entries.clear()
        self._callables.clear()
        warnings: list[str] = []

        # 1. Built-in extended drop-in plugins
        builtin_dir = self.suite_root / "garlic_queue_dropin" / "builtin_modules"
        if builtin_dir.is_dir():
            for pf in sorted(builtin_dir.glob("*.py")):
                if pf.name.startswith("_"):
                    continue
                e = self._load_plugin_file(pf, "builtin_extended")
                self.entries[e.name] = e

        # 2. User private / non-release modules (strictly kept out of public releases!)
        for raw_dir in self.private_dirs:
            info = self.resolver.normalize(raw_dir)
            if not info["ok"] or not info["exists"]:
                warnings.append(f"private_dir_unavailable: {raw_dir}")
                continue
            pdir = Path(info["normalized"])
            if not pdir.is_dir():
                continue
            for pf in sorted(pdir.glob("*.py")):
                if pf.name.startswith("_") or pf.is_symlink():
                    continue
                e = self._load_plugin_file(pf, "private_local")
                # Never allow a private module to silently overwrite a built-in module name
                key = e.name if e.name not in self.entries else f"private_{e.name}"
                e.name = key
                self.entries[key] = e

        return {
            "total": len(self.entries),
            "builtin_count": sum(1 for e in self.entries.values() if e.scope == "builtin_extended"),
            "private_count": sum(1 for e in self.entries.values() if e.scope == "private_local"),
            "warnings": warnings,
            "modules": [asdict(e) for e in self.entries.values()],
        }

    def invoke(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.killswitch.assert_running()
        if name not in self.entries:
            return {"ok": False, "error": f"unknown_module:{name}"}
        entry = self.entries[name]
        if not entry.enabled:
            return {"ok": False, "error": f"module_disabled:{name}"}
        obj = self._callables.get(name) or self._callables.get(name.removeprefix("private_"))
        if obj is None:
            return {"ok": False, "error": f"module_has_no_helper_or_run:{name}"}
        try:
            if hasattr(obj, "call") and callable(obj.call):
                out = obj.call(args or {})
            else:
                out = obj.run(args or {})
            return {"ok": True, "module": name, "scope": entry.scope, "output": out}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "module": name, "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discover & invoke built-in extended and private modules.")
    parser.add_argument("--private-dir", action="append", default=[])
    args = parser.parse_args(argv)
    loader = ExtendedAndPrivateModuleLoader(private_dirs=args.private_dir)
    print(json.dumps(loader.discover_all(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
