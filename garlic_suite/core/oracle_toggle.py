"""Persistent Explicit Oracle ON/OFF Toggle (defaults OFF; preserves 100% raw-math passthrough)."""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any


class OracleToggleManager:
    """Controls whether optional hardware oracle probes run; raw-math passthrough jobs bypass this toggle."""

    def __init__(self, state_path: str | Path = "data/oracle_toggle.json") -> None:
        self.state_path = Path(state_path)

    def get_state(self) -> dict[str, Any]:
        if self.state_path.is_file():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
        return {
            "oracle_enabled": False,
            "label": "Oracle OFF (Not assessed)",
            "updated_utc": "",
        }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        state = {
            "oracle_enabled": bool(enabled),
            "label": "Oracle ON" if enabled else "Oracle OFF (Not assessed)",
            "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)
        return state

    def should_dispatch(self, *, is_raw_math_passthrough: bool = False) -> tuple[bool, str]:
        if is_raw_math_passthrough:
            return True, "raw_math_passthrough_bypass"
        st = self.get_state()
        if st.get("oracle_enabled"):
            return True, "oracle_enabled"
        return False, "Oracle OFF (Not assessed)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or toggle explicit hardware Oracle ON/OFF state.")
    parser.add_argument("action", choices=("status", "on", "off"), default="status", nargs="?")
    parser.add_argument("--state", default="data/oracle_toggle.json")
    args = parser.parse_args(argv)
    mgr = OracleToggleManager(args.state)
    if args.action == "on":
        print(json.dumps(mgr.set_enabled(True), indent=2))
    elif args.action == "off":
        print(json.dumps(mgr.set_enabled(False), indent=2))
    else:
        print(json.dumps(mgr.get_state(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
