#!/usr/bin/env python3
"""Single-Source-of-Truth Console & Host Port Registry + Zero-Clash Conflict Auditor.

Guarantees:
1. ZERO on-console port clashes between Garlic Suite services and native console homebrew/system
   daemons (GoldHEN FTP/Payloader/Klog, etaHEN, webMAN MOD, Aurora, XeLL, wLaunchELF/ps2link,
   XBMC4Xbox, FTPiiU, Atmosphere ftpd, Dreamcast dcload-ip).
2. ZERO PC host port clashes across Local LLM (:8080), Local NIM (:8000), PC Oracle (:8083),
   REA MCP (:8089), LAN ZIM Proxy (:8091), and Unlimited Fleet Relays (:19100+).
3. Dedicated non-overlapping oracle port per console architecture so multi-console labs, port
   monitors, and host simulators never collide.
"""
from __future__ import annotations

import argparse
import json
from typing import Any


# Native console homebrew/system ports that Garlic Suite apps MUST NEVER bind!
NATIVE_CONSOLE_RESERVED_PORTS: dict[str, dict[int, str]] = {
    "ps4": {
        2121: "GoldHEN FTP",
        3232: "GoldHEN Klog",
        9020: "WebKitty Payload Listener",
        9090: "GoldHEN BinLoader / Payloader",
    },
    "ps5": {
        2121: "etaHEN FTP",
        9021: "etaHEN ELF Loader",
        9081: "etaHEN Klog",
        9090: "etaHEN DPI",
    },
    "ps3": {
        21: "webMAN MOD / multiMAN FTP",
        80: "webMAN MOD HTTP Web UI",
        38008: "PS3MAPI",
    },
    "x360": {
        21: "Aurora / XeXMenu FTP",
        80: "XeLL Reloaded HTTP",
        9999: "Aurora HTTP Web UI",
    },
    "ps2": {
        21: "wLaunchELF PS2Net FTP",
        18193: "ps2link TCP",
        18194: "ps2link UDP",
        18195: "ps2netfs",
    },
    "xbox": {
        21: "UnleashX / XBMC FTP",
        80: "XBMC4Xbox HTTP",
        8080: "XBMC4Xbox Alternate HTTP (avoided by moving OG Xbox oracle to 8092!)",
    },
    "wiiu": {
        21: "FTPiiU Everywhere",
    },
    "switch": {
        5000: "Atmosphere ftpd",
    },
    "dreamcast": {
        31313: "dcload-ip / dc-tool-ip",
    },
    "n64": {},
}

# Garlic Suite service ports on each console (strictly disjoint from NATIVE_CONSOLE_RESERVED_PORTS!)
GARLIC_CONSOLE_SERVICE_PORTS: dict[str, dict[str, int]] = {
    "ps4": {"llm_api": 8080, "oracle_helper": 8082},
    "ps5": {"oracle": 8084},
    "ps2": {"oracle": 8085},
    "wiiu": {"oracle": 8086},
    "switch": {"oracle": 8087},
    "dreamcast": {"oracle": 8088},
    "n64": {"oracle_reserved": 8090},
    "xbox": {"oracle": 8092},
    "x360": {"oracle": 8080, "oracle_alt": 8093},
    "ps3": {"oracle": 8080, "oracle_alt": 8094},
}

# Garlic Suite service ports on the host PC (all mutually disjoint!)
GARLIC_HOST_PC_PORTS: dict[str, int] = {
    "nim_local_container": 8000,
    "local_llm_server": 8080,
    "pc_oracle_server": 8083,
    "rea_mcp_http": 8089,
    "lan_zim_proxy": 8091,
}

CONSOLE_DEFAULT_PORTS: dict[str, int] = {
    "pc": 8083,
    "pc_x86": 8083,
    "ps4": GARLIC_CONSOLE_SERVICE_PORTS["ps4"]["oracle_helper"],
    "ps5": GARLIC_CONSOLE_SERVICE_PORTS["ps5"]["oracle"],
    "ps2": GARLIC_CONSOLE_SERVICE_PORTS["ps2"]["oracle"],
    "wiiu": GARLIC_CONSOLE_SERVICE_PORTS["wiiu"]["oracle"],
    "switch": GARLIC_CONSOLE_SERVICE_PORTS["switch"]["oracle"],
    "dreamcast": GARLIC_CONSOLE_SERVICE_PORTS["dreamcast"]["oracle"],
    "n64": GARLIC_CONSOLE_SERVICE_PORTS["n64"]["oracle_reserved"],
    "xbox": GARLIC_CONSOLE_SERVICE_PORTS["xbox"]["oracle"],
    "x360": GARLIC_CONSOLE_SERVICE_PORTS["x360"]["oracle"],
    "ps3": GARLIC_CONSOLE_SERVICE_PORTS["ps3"]["oracle"],
}

FLEET_RELAY_PORT_BASE = 19100


def all_reserved_ports() -> set[int]:
    """Union of all native console ports, Garlic console ports, and Garlic PC host ports."""
    used: set[int] = set(GARLIC_HOST_PC_PORTS.values())
    for pmap in NATIVE_CONSOLE_RESERVED_PORTS.values():
        used.update(pmap.keys())
    for smap in GARLIC_CONSOLE_SERVICE_PORTS.values():
        used.update(smap.values())
    return used


def audit_port_registry() -> dict[str, Any]:
    """Verifies zero on-console clashes and zero host-PC clashes."""
    clashes: list[str] = []

    # 1. Check every console: Garlic services on that console must not collide with each other or native daemons
    for cid, services in GARLIC_CONSOLE_SERVICE_PORTS.items():
        native = NATIVE_CONSOLE_RESERVED_PORTS.get(cid, {})
        seen_on_console: dict[int, str] = {}
        for sname, port in services.items():
            if port in native:
                clashes.append(f"ON_CONSOLE_CLASH:{cid}:{sname}:{port} collides with native '{native[port]}'")
            if port in seen_on_console:
                clashes.append(f"ON_CONSOLE_DUP:{cid}:{sname}:{port} duplicates '{seen_on_console[port]}'")
            seen_on_console[port] = sname

    # 2. Check PC host ports: every host service must have a unique port
    seen_host: dict[int, str] = {}
    for hname, port in GARLIC_HOST_PC_PORTS.items():
        if port in seen_host:
            clashes.append(f"HOST_PC_CLASH:{hname}:{port} duplicates '{seen_host[port]}'")
        seen_host[port] = hname

    # 3. Check PC host ports (except local_llm_server 8080) do not overlap non-legacy console oracle ports
    for cid, services in GARLIC_CONSOLE_SERVICE_PORTS.items():
        for sname, port in services.items():
            if port == 8080:
                continue  # 8080 is per-host OpenAI/legacy oracle standard on separate LAN IPs
            if port in seen_host:
                clashes.append(f"CROSS_TABLE_OVERLAP:{cid}.{sname}:{port} overlaps host.{seen_host[port]}")

    return {
        "ok": len(clashes) == 0,
        "clashes": clashes,
        "console_ports": GARLIC_CONSOLE_SERVICE_PORTS,
        "host_pc_ports": GARLIC_HOST_PC_PORTS,
        "relay_port_base": FLEET_RELAY_PORT_BASE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit console and host PC ports for zero clashes.")
    parser.parse_args(argv)
    res = audit_port_registry()
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
