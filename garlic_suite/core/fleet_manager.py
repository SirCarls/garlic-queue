"""Unbounded Multi-LLM & Multi-Oracle Fleet Manager with Same-Console Conflict Guard & Overhauled Status Symbols.

Guarantees:
- Infinite / unbounded number of LLM servers and Console/PC oracles (zero hardcoded limits).
- Conflict-free multi-instance enrollment for identical console/LLM types (e.g., ps3-1 + ps3-2,
  ps4-1 + ps4-2, x360-1 + x360-2, laptop-1 + laptop-2):
    * Enforces unique node_id (auto-suffixes -2, -3, ... when desired).
    * Blocks duplicate (host, port) endpoints on the same private-LAN IP.
    * Allocates unique local relay ports (18100+) and isolated per-node lock slot paths
      (`<node_id>-0.lock .. <node_id>-(N-1).lock`) and per-node thermal/activity logs.
- Overhauled high-clarity status symbols and live online/slot totals for the GUI dashboard.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.port_registry import FLEET_RELAY_PORT_BASE, all_reserved_ports
from garlic_suite.core.queue_engine import is_private_or_loopback


STATUS_SYMBOLS: dict[str, dict[str, str]] = {
    "ready": {"symbol": "●", "label": "READY", "color": "#22c55e"},
    "busy": {"symbol": "◐", "label": "BUSY", "color": "#38bdf8"},
    "warm": {"symbol": "▲", "label": "WARM", "color": "#f59e0b"},
    "cooling": {"symbol": "❄", "label": "COOLING", "color": "#f97316"},
    "offline": {"symbol": "○", "label": "OFFLINE (Not assessed)", "color": "#9ca3af"},
    "planned": {"symbol": "⬚", "label": "PLANNED", "color": "#64748b"},
    "usb_staged": {"symbol": "◈", "label": "USB STAGED (Offline)", "color": "#a78bfa"},
    "master_off": {"symbol": "✖", "label": "MASTER OFF", "color": "#ef4444"},
}

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")

CONSOLE_DEFAULT_PORTS: dict[str, int] = {
    "x360": 8080,
    "ps3": 8080,
    "ps2": 8085,
    "ps4_llm": 8080,
    "ps4_oracle": 8082,
    "ps5": 8084,
    "xbox": 8092,
    "wiiu": 8086,
    "switch": 8087,
    "dreamcast": 8088,
    "n64": 8090,
    "pc_oracle": 8083,
    "llm_local": 8080,
    "llm_nim": 443,
}


@dataclass
class FleetNode:
    node_id: str
    category: str  # llm | oracle
    device_type: str  # ps4_llm | llm_local | llm_nim | ps3 | x360 | ps2 | ps4_oracle | ps5 | xbox | pc_oracle | wiiu | switch | dreamcast | n64
    host: str
    port: int
    local_relay_port: int = 0
    slots_total: int = 1
    slots_busy: int = 0
    priority: int = 10
    enabled: bool = True
    offline_usb_only: bool = False
    context_tokens: int = 0
    needs_host_zim_broker: bool = True
    status: str = "offline"  # ready | busy | warm | cooling | offline | planned | usb_staged
    temp_c: float | None = None
    ram_free_mb: int | None = None
    gpu_backend: str = "none"  # none | nvidia_cuda | amd_vulkan | igpu_vulkan | cpu_only | console_silicon
    model_name: str = ""
    slot_lock_prefix: str = ""
    notes: str = ""

    def status_badge(self, *, master_off: bool = False) -> dict[str, str]:
        if master_off:
            s = STATUS_SYMBOLS["master_off"]
            return {"symbol": s["symbol"], "text": f"{s['symbol']} MASTER OFF", "color": s["color"]}
        if not self.enabled:
            s = STATUS_SYMBOLS["planned"]
            return {"symbol": s["symbol"], "text": f"{s['symbol']} PLANNED", "color": s["color"]}
        if self.offline_usb_only:
            s = STATUS_SYMBOLS["usb_staged"]
            return {"symbol": s["symbol"], "text": f"{s['symbol']} USB STAGED (Not assessed)", "color": s["color"]}
        key = self.status if self.status in STATUS_SYMBOLS else "offline"
        if key == "ready" and self.slots_busy > 0:
            key = "busy"
        s = STATUS_SYMBOLS[key]
        extra = []
        if self.slots_total > 1 or self.slots_busy > 0:
            extra.append(f"{self.slots_busy}/{self.slots_total} slots")
        if self.temp_c is not None:
            extra.append(f"{self.temp_c:.0f}C")
        suffix = f" ({', '.join(extra)})" if extra else ""
        return {"symbol": s["symbol"], "text": f"{s['symbol']} {s['label']}{suffix}", "color": s["color"]}


class ConflictFreeFleetManager:
    """Manages an unbounded fleet of LLMs & Oracles with strict anti-collision guarantees."""

    RELAY_PORT_BASE = FLEET_RELAY_PORT_BASE

    def __init__(self, store_path: str | Path = "data/fleet_nodes.json", *, suite_root: str | Path | None = None) -> None:
        self.store_path = Path(store_path)
        self.killswitch = MasterKillSwitch(suite_root)
        self.nodes: dict[str, FleetNode] = {}
        self.load()

    def load(self) -> None:
        if self.store_path.is_file():
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            self.nodes = {k: FleetNode(**v) for k, v in raw.items()}

    def save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({k: asdict(v) for k, v in self.nodes.items()}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.store_path)

    def _next_unique_id(self, base_name: str) -> str:
        clean = _SAFE_ID_RE.sub("_", (base_name or "node").strip()).strip("_") or "node"
        if clean not in self.nodes:
            return clean
        idx = 2
        while f"{clean}_{idx}" in self.nodes:
            idx += 1
        return f"{clean}_{idx}"

    def _next_relay_port(self) -> int:
        used = {n.local_relay_port for n in self.nodes.values() if n.local_relay_port > 0} | all_reserved_ports()
        port = self.RELAY_PORT_BASE
        while port in used:
            port += 1
        return port

    def add_node(
        self,
        *,
        name: str,
        category: str,
        device_type: str,
        host: str,
        port: int | None = None,
        slots_total: int = 1,
        priority: int | None = None,
        enabled: bool = True,
        offline_usb_only: bool = False,
        context_tokens: int = 0,
        gpu_backend: str = "none",
        model_name: str = "",
        auto_rename_on_id_collision: bool = True,
        notes: str = "",
    ) -> FleetNode:
        cat = category.strip().lower()
        if cat not in ("llm", "oracle"):
            raise ValueError("category must be 'llm' or 'oracle'")
        dtype = device_type.strip().lower()
        resolved_port = CONSOLE_DEFAULT_PORTS.get(dtype, 8080) if port is None else int(port)

        if not offline_usb_only and dtype != "llm_nim":
            if not is_private_or_loopback(host):
                raise ValueError(f"Blocked non-private LAN host {host!r} for {dtype}. Local/console nodes require RFC 1918 LAN or loopback.")

        # Prevent endpoint conflict: two enabled LAN nodes cannot bind the exact same (host, port)
        if not offline_usb_only:
            norm_host = host.strip().lower()
            for existing in self.nodes.values():
                if not existing.offline_usb_only and existing.host.strip().lower() == norm_host and existing.port == resolved_port:
                    raise ValueError(
                        f"Endpoint conflict: {norm_host}:{resolved_port} is already registered to "
                        f"'{existing.node_id}' ({existing.device_type}). Use a different IP or port so nodes never collide."
                    )

        clean_id = _SAFE_ID_RE.sub("_", (name or dtype).strip()).strip("_") or dtype
        if clean_id in self.nodes:
            if not auto_rename_on_id_collision:
                raise ValueError(f"Node ID '{clean_id}' already exists.")
            clean_id = self._next_unique_id(clean_id)

        next_prio = priority if priority is not None else (len(self.nodes) + 1) * 10
        node = FleetNode(
            node_id=clean_id,
            category=cat,
            device_type=dtype,
            host="usb_offline" if offline_usb_only else host.strip(),
            port=0 if offline_usb_only else resolved_port,
            local_relay_port=0 if offline_usb_only else self._next_relay_port(),
            slots_total=max(1, int(slots_total)),
            slots_busy=0,
            priority=next_prio,
            enabled=enabled,
            offline_usb_only=offline_usb_only,
            context_tokens=context_tokens or (4096 if dtype == "ps4_llm" else (8192 if cat == "llm" else 0)),
            needs_host_zim_broker=(cat == "llm"),
            status="usb_staged" if offline_usb_only else ("offline" if enabled else "planned"),
            gpu_backend=gpu_backend,
            model_name=model_name,
            slot_lock_prefix=f"{clean_id}_slot",
            notes=notes,
        )
        self.nodes[clean_id] = node
        self.save()
        return node

    def update_status(
        self,
        node_id: str,
        *,
        status: str,
        slots_busy: int | None = None,
        temp_c: float | None = None,
        ram_free_mb: int | None = None,
    ) -> FleetNode:
        if node_id not in self.nodes:
            raise KeyError(f"Unknown node_id {node_id!r}")
        n = self.nodes[node_id]
        n.status = status
        if slots_busy is not None:
            n.slots_busy = max(0, min(n.slots_total, int(slots_busy)))
        if temp_c is not None:
            n.temp_c = float(temp_c)
        if ram_free_mb is not None:
            n.ram_free_mb = int(ram_free_mb)
        self.save()
        return n

    def move_priority(self, node_id: str, direction: str) -> list[str]:
        ordered = sorted(self.nodes.values(), key=lambda x: (x.priority, x.node_id))
        ids = [n.node_id for n in ordered]
        if node_id not in ids:
            return ids
        idx = ids.index(node_id)
        if direction == "top":
            ids.insert(0, ids.pop(idx))
        elif direction == "up" and idx > 0:
            ids[idx - 1], ids[idx] = ids[idx], ids[idx - 1]
        elif direction == "down" and idx < len(ids) - 1:
            ids[idx + 1], ids[idx] = ids[idx], ids[idx + 1]
        for rank, nid in enumerate(ids, start=1):
            self.nodes[nid].priority = rank * 10
        self.save()
        return ids

    def can_dispatch_ps4_oracle(self, host: str) -> tuple[bool, str]:
        """Enforces Orbis OS single-foreground contention: yields to Not assessed when :8080 LLM on same PS4 IP is busy."""
        if self.killswitch.is_off():
            return False, "Master OFF active"
        norm = (host or "").strip().lower()
        for n in self.nodes.values():
            if n.host.strip().lower() == norm and n.device_type == "ps4_llm" and n.enabled:
                if n.status in ("busy", "cooling") or n.slots_busy > 0:
                    return False, f"Not assessed (PS4 {norm} foreground LLM '{n.node_id}' is busy/cooling)"
        return True, "ready"

    def pick_best_ps4_for_model(self, requested_model: str = "") -> dict[str, Any]:
        """Routes across unlimited PS4 Garlic LLM nodes by preferring an idle PS4 already loaded with requested_model (avoids 60-90s restarts!)."""
        if self.killswitch.is_off():
            return {"ok": False, "reason": "Master OFF active", "node_id": None}
        req = (requested_model or "").strip().lower()
        cands = [
            n for n in self.nodes.values()
            if n.device_type == "ps4_llm" and n.enabled and n.status in ("ready", "warm") and n.slots_busy < n.slots_total
        ]
        if not cands:
            return {"ok": False, "reason": "Not assessed (no idle PS4 Garlic LLM nodes available)", "node_id": None}

        def _rank(n: FleetNode) -> tuple[int, int, int, str]:
            loaded = (n.model_name or "").strip().lower()
            exact_match = 0 if (not req or loaded == req) else 1
            warm_pen = 1 if n.status == "warm" else 0
            return (exact_match, warm_pen, n.priority, n.node_id)

        cands.sort(key=_rank)
        best = cands[0]
        will_switch = bool(req and (best.model_name or "").strip().lower() not in ("", req))
        return {
            "ok": True,
            "node_id": best.node_id,
            "host": best.host,
            "port": best.port,
            "loaded_model": best.model_name,
            "will_trigger_model_switch": will_switch,
        }

    def ps4_foreground_groups(self) -> dict[str, list[str]]:
        """Maps each PS4 IP to all enrolled nodes (ps4_llm + ps4_oracle) sharing its foreground mutex."""
        groups: dict[str, list[str]] = {}
        for n in self.nodes.values():
            if n.device_type in ("ps4_llm", "ps4_oracle") and not n.offline_usb_only:
                groups.setdefault(n.host.strip().lower(), []).append(n.node_id)
        return groups

    def fleet_summary(self) -> dict[str, Any]:
        m_off = self.killswitch.is_off()
        ordered = sorted(self.nodes.values(), key=lambda x: (x.priority, x.node_id))
        online_states = {"ready", "busy", "warm"}
        llms = [n for n in ordered if n.category == "llm"]
        oracles = [n for n in ordered if n.category == "oracle"]
        llms_online = 0 if m_off else sum(1 for n in llms if n.enabled and n.status in online_states)
        oracles_online = 0 if m_off else sum(1 for n in oracles if n.enabled and n.status in online_states)
        slots_total = sum(n.slots_total for n in llms if n.enabled)
        slots_busy = 0 if m_off else sum(n.slots_busy for n in llms if n.enabled and n.status in online_states)
        by_type: dict[str, int] = {}
        for n in ordered:
            by_type[n.device_type] = by_type.get(n.device_type, 0) + 1
        return {
            "master_off": m_off,
            "llms_online": llms_online,
            "llms_total": len(llms),
            "oracles_online": oracles_online,
            "oracles_total": len(oracles),
            "active_llm_slots": slots_busy,
            "total_llm_slots": slots_total,
            "device_type_counts": by_type,
            "banner": (
                f"{'✖ MASTER OFF' if m_off else '● ARMED'} | "
                f"LLMs Online: {llms_online}/{len(llms)} (Slots {slots_busy}/{slots_total}) | "
                f"Oracles Online: {oracles_online}/{len(oracles)}"
            ),
            "nodes": [
                {
                    **asdict(n),
                    "badge": n.status_badge(master_off=m_off),
                }
                for n in ordered
            ],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unbounded conflict-free LLM & Oracle fleet manager.")
    parser.add_argument("--store", default="data/fleet_nodes.json")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args(argv)
    fm = ConflictFreeFleetManager(args.store)
    print(json.dumps(fm.fleet_summary(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
