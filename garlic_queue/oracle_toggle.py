"""Persistent Oracle ON / OFF Toggle with Strict Target Isolation & 100% Raw-Math Passthrough.

Pure Python standard library — drop-in module for garlic-queue.

Key invariants:
- Defaults to Oracle OFF ("Not assessed") until explicitly enabled by the user.
- Leaves raw-math jobs (omitting `rigor`, `keep`, and `avoid`) 100% passthrough with zero mutation.
- Enforces strict console target isolation (never silently substitutes x86-64/PS3 for x360 32-bit CR0/XER[CA] or PS2).
- Honors global Master Killswitch (`GARLIC_MASTER_OFF`, `GARLIC_SUITE_OFF`, `MASTER_OFF`, `SUITE_OFF.flag`).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

KNOWN_TARGETS = frozenset({"x360", "ps3", "ps2", "ps4", "ps5", "xbox", "pc_x86", "host"})
DEFAULT_STATE_FILENAME = "oracle_toggle.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _killswitch_reason(root: Path | None = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    candidates = [Path.cwd()]
    if root is not None:
        candidates.insert(0, root)
    for base in candidates:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (base / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def is_raw_math_passthrough(job_spec: Mapping[str, Any] | None) -> bool:
    """Return True if a job omits `rigor`, `keep`, and `avoid` and must remain 100% passthrough."""
    if not isinstance(job_spec, Mapping):
        return True
    rigor = str(job_spec.get("rigor") or "").strip()
    keep = job_spec.get("keep")
    avoid = job_spec.get("avoid")
    has_keep = bool(keep) and any(str(x).strip() for x in (keep if isinstance(keep, (list, tuple)) else [keep]))
    has_avoid = bool(avoid) and any(str(x).strip() for x in (avoid if isinstance(avoid, (list, tuple)) else [avoid]))
    return not (rigor or has_keep or has_avoid)


@dataclass(frozen=True)
class ToggleDecision:
    allow_hardware_call: bool
    status: str
    reason: str
    target: str
    passthrough: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OracleToggle:
    """Persistent ON/OFF gate for hardware oracle calls (defaults OFF -> 'Not assessed')."""

    def __init__(self, state_path: str | Path | None = None) -> None:
        if state_path is None:
            self.state_path = Path.cwd() / "data" / DEFAULT_STATE_FILENAME
        else:
            self.state_path = Path(state_path)
        self._state = self._load()

    def _default_state(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "targets": {t: True for t in sorted(KNOWN_TARGETS)},
            "updated_at": _utc_now(),
        }

    def _load(self) -> dict[str, Any]:
        try:
            if self.state_path.is_file():
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    base = self._default_state()
                    base["enabled"] = bool(raw.get("enabled", False))
                    if isinstance(raw.get("targets"), dict):
                        for k, v in raw["targets"].items():
                            base["targets"][str(k).lower()] = bool(v)
                    base["updated_at"] = str(raw.get("updated_at") or base["updated_at"])
                    return base
        except (OSError, ValueError):
            pass
        return self._default_state()

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state["updated_at"] = _utc_now()
        payload = json.dumps(self._state, indent=2, sort_keys=True) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.state_path.parent, prefix=".oracle_toggle.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.state_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @property
    def enabled(self) -> bool:
        return bool(self._state.get("enabled", False))

    def set_enabled(self, on: bool) -> dict[str, Any]:
        self._state["enabled"] = bool(on)
        self._save()
        return self.snapshot()

    def set_target_enabled(self, target: str, on: bool) -> dict[str, Any]:
        norm = str(target or "").strip().lower()
        if not norm:
            raise ValueError("Target name cannot be empty.")
        self._state.setdefault("targets", {})[norm] = bool(on)
        self._save()
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        ks = _killswitch_reason(self.state_path.parent.parent)
        return {
            "enabled": self.enabled and ks is None,
            "saved_enabled": self.enabled,
            "killswitch_reason": ks,
            "label": "Oracle ON" if (self.enabled and ks is None) else "Oracle OFF (Not assessed)",
            "targets": dict(self._state.get("targets", {})),
            "updated_at": self._state.get("updated_at", ""),
            "state_path": str(self.state_path),
        }

    def evaluate(
        self,
        target: str,
        *,
        job_spec: Mapping[str, Any] | None = None,
        console_online: bool = True,
    ) -> ToggleDecision:
        norm = str(target or "").strip().lower() or "unspecified"
        ks = _killswitch_reason(self.state_path.parent.parent)
        if ks is not None:
            return ToggleDecision(
                allow_hardware_call=False,
                status="Not assessed",
                reason=ks,
                target=norm,
                passthrough=False,
            )

        if is_raw_math_passthrough(job_spec):
            # Raw ORACLE_EXEC loops without workflow hooks remain 100% passthrough when enabled;
            # if Oracle is explicitly OFF, return clean "Not assessed" without mutating the payload.
            if not self.enabled:
                return ToggleDecision(
                    allow_hardware_call=False,
                    status="Not assessed",
                    reason="Oracle OFF (Not assessed); raw-math payload left unmodified.",
                    target=norm,
                    passthrough=True,
                )
            if not console_online:
                return ToggleDecision(
                    allow_hardware_call=False,
                    status="Not assessed",
                    reason=f"Target {norm} offline; no cross-architecture substitution performed.",
                    target=norm,
                    passthrough=True,
                )
            return ToggleDecision(
                allow_hardware_call=True,
                status="passthrough",
                reason="Raw-math passthrough enabled.",
                target=norm,
                passthrough=True,
            )

        if not self.enabled:
            return ToggleDecision(
                allow_hardware_call=False,
                status="Not assessed",
                reason="Oracle OFF (Not assessed).",
                target=norm,
                passthrough=False,
            )

        if not self._state.get("targets", {}).get(norm, True):
            return ToggleDecision(
                allow_hardware_call=False,
                status="Not assessed",
                reason=f"Target {norm} is toggled OFF (Not assessed).",
                target=norm,
                passthrough=False,
            )

        if not console_online:
            return ToggleDecision(
                allow_hardware_call=False,
                status="Not assessed",
                reason=f"Target {norm} offline; stamped Not assessed for selective replay.",
                target=norm,
                passthrough=False,
            )

        return ToggleDecision(
            allow_hardware_call=True,
            status="ready",
            reason=f"Target {norm} ready for hardware verification.",
            target=norm,
            passthrough=False,
        )
