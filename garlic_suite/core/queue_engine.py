"""Easy Device Enrollment & Auto Queue Manager (private-LAN safe, deduped, offline-PS2 aware)."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


# 32-bit PowerPC carry/borrow & record ops that MUST run on Xbox 360 (--on x360), never silently on 64-bit PS3.
PPC32_CARRY_CRITICAL_OPS: frozenset[str] = frozenset({
    "addc", "addc.", "adde", "adde.", "subfc", "subfc.", "subfe", "subfe.",
    "addic", "addic.", "subfic", "addme", "addme.", "addze", "addze.",
    "subfme", "subfme.", "subfze", "subfze.", "rlwinm.", "rlwimi.", "rlwnm.",
    "vmaddfp128", "vdot3fp", "vdot4fp",
})


def is_private_or_loopback(host: str) -> bool:
    """Strictly rejects public/internet hosts for console oracles and local LAN devices."""
    h = (host or "").strip().lower()
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def preferred_oracle_target(op: str, requested_target: str = "") -> tuple[str, str]:
    """Routes 32-bit PPC carry/record ops to x360 first and warns if ps3 is requested for 32-bit carry."""
    t = (requested_target or "").strip().lower()
    op_low = (op or "").strip().lower()
    is_carry_or_record = op_low in PPC32_CARRY_CRITICAL_OPS or op_low.endswith(".")
    if not t:
        if is_carry_or_record:
            return "x360", "32-bit PPC CR0/XER[CA] op auto-routed to x360 (never substitute 64-bit PS3)"
        return "pc_x86", "default_host_target"
    if t == "ps3" and is_carry_or_record:
        return "ps3", "WARNING: 64-bit PS3 PPU CR0/XER[CA] diverges from Xbox 360 32-bit mode; use --on x360 for Xenon verification"
    return t, "explicit_target"


@dataclass
class DeviceNode:
    name: str
    role: str  # pc_oracle | llm_local | llm_ps4 | llm_nim | x360 | ps3 | ps2_usb | ps4_oracle | ps5_oracle | wiiu | switch
    host: str  # IP/hostname or "usb_offline" or "https://integrate.api.nvidia.com/v1"
    port: int = 8083
    arch: str = "x86_64"
    priority: int = 10
    enabled: bool = True
    requires_private_lan: bool = True
    offline_usb_only: bool = False
    context_tokens: int = 8192
    status: str = "unknown"  # online | warm | cooling | offline | usb_staged


class DeviceRegistry:
    """One-command device registration with fail-closed LAN safety checks."""

    def __init__(self, registry_path: str | Path) -> None:
        self.path = Path(registry_path)
        self.devices: dict[str, DeviceNode] = {}
        self.load()

    def load(self) -> None:
        if self.path.is_file():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.devices = {k: DeviceNode(**v) for k, v in data.items()}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({k: asdict(v) for k, v in self.devices.items()}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def add_device(self, node: DeviceNode) -> DeviceNode:
        if node.requires_private_lan and not node.offline_usb_only:
            if not is_private_or_loopback(node.host):
                raise ValueError(
                    f"Blocked non-private LAN host {node.host!r} for device {node.name!r}. "
                    "Console/PC oracles are restricted to private LAN/loopback."
                )
        self.devices[node.name] = node
        self.save()
        return node

    def best_for_role(self, role: str) -> list[DeviceNode]:
        cands = [d for d in self.devices.values() if d.enabled and d.role == role and d.status not in ("cooling", "off")]
        return sorted(cands, key=lambda d: (d.priority, d.name))


@dataclass
class QueueJob:
    job_id: str
    kind: str  # oracle_exec | llm_ask | xenos_gpu | ghidra_triage | ps2_usb_batch | raw_math
    target: str  # pc_x86 | x360 | ps3 | ps2 | ps4 | ps5 | switch | wiiu | dreamcast | n64
    payload: dict[str, Any]
    rigor: str = ""  # empty + kind in (raw_math, oracle_exec) -> 100% passthrough
    keep: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    priority: int = 50
    held: bool = False
    status: str = "waiting"  # waiting | held | running | done | not_assessed | failed
    dedup_key: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    created_utc: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    @property
    def is_raw_math_passthrough(self) -> bool:
        return (
            self.kind.strip().lower() in ("raw_math", "oracle_exec")
            and not str(self.rigor or "").strip()
            and not self.keep
            and not self.avoid
        )


class AutoQueueManager:
    """Automatic, deduplicated, architecture-strict queue manager with user Hold/Release and Not-Assessed replay."""

    STRICT_TARGET_ISOLATION = {
        "x360": "32-bit PPC Xenon CR0/XER[CA] + VMX128; NEVER substitute PS3 64-bit or PC x86",
        "ps3": "64-bit Cell PPU + non-IEEE Cell SPU FTZ/RTZ + RSX; NEVER substitute x360 or PC",
        "ps2": "Offline FAT32 MBR USB mass0:/GARLIC_PS2/ MIPS R5900 EE + VU0/1 + R3000A IOP",
        "pc_x86": "Host Intel/AMD x86-64/x87/SSE/AVX2/FMA3",
        "ps4": "x86-64 Jaguar Orbis OS (Garlic-LLM :8080 / optional oracle :8082)",
        "ps5": "x86-64 Zen 2 Prospero (AnyPS5 relinker / etaHEN ELF)",
    }

    def __init__(self, store_path: str | Path) -> None:
        self.store_path = Path(store_path)
        self.jobs: list[QueueJob] = []
        self.completed_keys: set[str] = set()
        self.load()

    def load(self) -> None:
        if self.store_path.is_file():
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            self.jobs = [QueueJob(**j) for j in raw.get("jobs", [])]
            self.completed_keys = set(raw.get("completed_keys", []))

    def save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".json.tmp")
        data = {"jobs": [asdict(j) for j in self.jobs], "completed_keys": sorted(self.completed_keys)}
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.store_path)

    @staticmethod
    def fingerprint(kind: str, target: str, payload: dict[str, Any], keep: list[str], avoid: list[str]) -> str:
        blob = json.dumps({"k": kind, "t": target.lower(), "p": payload, "keep": keep, "avoid": avoid}, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]

    def enqueue(self, job: QueueJob) -> tuple[bool, str]:
        job.dedup_key = job.dedup_key or self.fingerprint(job.kind, job.target, job.payload, job.keep, job.avoid)
        if job.dedup_key in self.completed_keys or any(
            j.dedup_key == job.dedup_key and j.status in ("waiting", "held", "running", "done")
            for j in self.jobs
        ):
            return False, f"duplicate_skipped:{job.dedup_key}"
        if job.target.lower() == "ps2" and job.kind in ("oracle_exec", "ps2_usb_batch"):
            job.held = True
            job.status = "not_assessed"
            job.result = {"hardware_status": "Not assessed", "note": "Staged for offline PS2 FreeMCBoot FAT32 MBR USB (mass0:/GARLIC_PS2/)."}
        self.jobs.append(job)
        self.save()
        return True, job.job_id

    def next_runnable(self, target_filter: str = "", *, active_ps4_model: str = "") -> QueueJob | None:
        """Picks next runnable job; when active_ps4_model is set, coalesces matching PS4 model jobs to avoid 60-90s restarts."""
        cands = [
            j for j in self.jobs
            if not j.held and j.status == "waiting" and (not target_filter or j.target == target_filter)
        ]
        if not cands:
            return None

        def _sort_key(j: QueueJob) -> tuple[int, int, str]:
            model_mismatch = 0
            if active_ps4_model and j.target.lower() == "ps4" and j.kind == "llm_ask":
                req_model = str(j.payload.get("model") or "").strip().lower()
                if req_model and req_model != active_ps4_model.strip().lower():
                    model_mismatch = 1
            return (model_mismatch, j.priority, j.created_utc)

        cands.sort(key=_sort_key)
        return cands[0]

    def mark_not_assessed(self, job_id: str, reason: str) -> None:
        for j in self.jobs:
            if j.job_id == job_id:
                j.status = "not_assessed"
                j.result = {"hardware_status": "Not assessed", "reason": reason}
                if j.dedup_key in self.completed_keys:
                    self.completed_keys.discard(j.dedup_key)
                self.save()
                return

    def replay_not_assessed(self, target: str = "") -> int:
        count = 0
        for j in self.jobs:
            if j.status == "not_assessed" and (not target or j.target == target):
                j.status = "waiting"
                j.held = False
                count += 1
        if count:
            self.save()
        return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Standalone Device Registry & Auto Queue CLI.")
    parser.add_argument("--store", default="data/queue_state.json")
    parser.add_argument("--list-boundaries", action="store_true")
    args = parser.parse_args(argv)
    if args.list_boundaries:
        print(json.dumps(AutoQueueManager.STRICT_TARGET_ISOLATION, indent=2))
        return 0
    qm = AutoQueueManager(args.store)
    print(json.dumps({"total_jobs": len(qm.jobs), "completed_dedup_keys": len(qm.completed_keys)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
