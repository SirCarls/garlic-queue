"""Background & Steppable AutoQueueWorker (Thermal-Safe, Deduped, Exponential Backoff & 100% Raw-Math Passthrough)."""
from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.oracle_toggle import OracleToggleManager
from garlic_suite.core.queue_engine import AutoQueueManager, QueueJob
from garlic_suite.core.thermals import ThermalGovernor
from garlic_suite.hardware.xenos_gpu import XenosCommandConverter


class AutoQueueWorker:
    """Automatically drains waiting queue jobs with thermal/RAM gating, OracleToggle, backoff, and clean shutdown."""

    def __init__(
        self,
        queue_mgr: AutoQueueManager,
        *,
        suite_root: str | Path | None = None,
        handler: Callable[[QueueJob], dict[str, Any]] | None = None,
        oracle_toggle: OracleToggleManager | None = None,
        poll_interval_sec: float = 0.5,
    ) -> None:
        self.queue_mgr = queue_mgr
        self.killswitch = MasterKillSwitch(suite_root)
        self.governor = ThermalGovernor()
        self.handler = handler or self._default_handler
        self.oracle_toggle = oracle_toggle
        self.poll_interval_sec = max(0.05, poll_interval_sec)
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._backoff_until: dict[str, float] = {}
        self._backoff_step: dict[str, float] = {}
        self.stats = {"processed": 0, "not_assessed": 0, "thermal_skips": 0}

    @staticmethod
    def _default_handler(job: QueueJob) -> dict[str, Any]:
        if job.is_raw_math_passthrough:
            return {"passthrough": True, "target": job.target, "payload": job.payload, "hardware_status": "Not assessed (passthrough ready for live oracle)"}
        if job.kind == "xenos_gpu":
            conv = XenosCommandConverter()
            api = str(job.payload.get("target_api", "dx12"))
            return {"ok": True, "plan": conv.emit_target_plan(api)}
        return {"ok": True, "hardware_status": "Not assessed (local worker completed static stage)", "target": job.target}

    def step_once(self, *, active_ps4_model: str = "") -> dict[str, Any]:
        if self.killswitch.is_off():
            return {"action": "halted_master_off"}

        snap = self.governor.sample(master_off=False)
        if snap.state in ("cooling", "ram_low"):
            self.stats["thermal_skips"] += 1
            return {"action": "deferred_thermal_or_ram", "state": snap.state, "delay_ms": snap.recommended_delay_ms}

        job = self.queue_mgr.next_runnable(active_ps4_model=active_ps4_model)
        if job is None:
            return {"action": "idle"}

        # Enforce persistent Oracle ON/OFF toggle on oracle_exec jobs (raw-math passthrough always bypasses)
        if self.oracle_toggle is not None and job.kind.strip().lower() == "oracle_exec":
            allowed, reason = self.oracle_toggle.should_dispatch(is_raw_math_passthrough=job.is_raw_math_passthrough)
            if not allowed:
                self.queue_mgr.mark_not_assessed(job.job_id, reason)
                self.stats["not_assessed"] += 1
                return {"action": "not_assessed_oracle_off", "job_id": job.job_id, "reason": reason}

        now = time.monotonic()
        if now < self._backoff_until.get(job.target, 0.0):
            return {"action": "backoff_wait", "target": job.target}

        job.status = "running"
        self.queue_mgr.save()
        try:
            res = self.handler(job)
            hw_status = str(res.get("hardware_status", ""))
            is_not_assessed = hw_status.startswith("Not assessed")

            if is_not_assessed and not job.is_raw_math_passthrough:
                if res.get("defer_backoff"):
                    step = min(120.0, max(2.0, self._backoff_step.get(job.target, 1.0) * 2.0))
                    self._backoff_step[job.target] = step
                    self._backoff_until[job.target] = now + step
                else:
                    step = 0.0
                # Never add Not assessed jobs to completed_keys so replay_not_assessed() can replay them!
                self.queue_mgr.mark_not_assessed(job.job_id, str(res.get("reason", hw_status)))
                self.stats["not_assessed"] += 1
                return {
                    "action": "not_assessed_deferred",
                    "job_id": job.job_id,
                    "backoff_sec": step,
                    "reason": str(res.get("reason", hw_status)),
                }

            job.status = "done"
            job.result = res
            if job.dedup_key:
                self.queue_mgr.completed_keys.add(job.dedup_key)
            self._backoff_step.pop(job.target, None)
            self._backoff_until.pop(job.target, None)
            self.queue_mgr.save()
            self.stats["processed"] += 1
            return {"action": "completed", "job_id": job.job_id, "passthrough": job.is_raw_math_passthrough}
        except Exception as exc:  # noqa: BLE001
            job.status = "failed"
            job.result = {"error": str(exc)}
            self.queue_mgr.save()
            return {"action": "failed", "job_id": job.job_id, "error": str(exc)}

    def start_background(self) -> None:
        self._stop_evt.clear()
        def _loop() -> None:
            while not self._stop_evt.is_set() and not self.killswitch.is_off():
                ev = self.step_once()
                if ev["action"] in ("idle", "backoff_wait", "deferred_thermal_or_ram"):
                    self._stop_evt.wait(self.poll_interval_sec)
        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one step or inspect AutoQueueWorker.")
    parser.add_argument("--store", default="data/queue_state.json")
    parser.add_argument("--step", action="store_true")
    args = parser.parse_args(argv)
    qm = AutoQueueManager(args.store)
    w = AutoQueueWorker(qm)
    print(json.dumps(w.step_once() if args.step else {"stats": w.stats, "queued": len(qm.jobs)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
