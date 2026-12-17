"""Suite-level entry point delegating to the unified OOP garlic_queue.killswitch."""
from __future__ import annotations

from pathlib import Path

from garlic_queue.killswitch import (
    KillswitchEngaged,
    KillswitchState,
    KillswitchStatus,
    MasterKillSwitch as _BaseMasterKillSwitch,
    TriggerMatch,
    main,
    scrub_bytes,
)

_DEFAULT_SUITE_ROOT = Path(__file__).resolve().parents[2]


class MasterKillSwitch(_BaseMasterKillSwitch):
    """MasterKillSwitch with suite_root defaulting to the repo root (2 levels above core/)."""

    def __init__(self, suite_root: str | Path | None = None, *args, **kwargs) -> None:
        super().__init__(
            suite_root=suite_root if suite_root is not None else _DEFAULT_SUITE_ROOT,
            *args,
            **kwargs,
        )


__all__ = [
    "KillswitchEngaged",
    "KillswitchState",
    "KillswitchStatus",
    "MasterKillSwitch",
    "TriggerMatch",
    "main",
    "scrub_bytes",
]

if __name__ == "__main__":
    raise SystemExit(main())
