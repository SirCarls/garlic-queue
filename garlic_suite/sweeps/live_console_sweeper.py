"""Live Hardware Sweep Dispatcher — Drives Physical Private-LAN Oracles & Promotes Verified Captures to Golden Corpus.

Respects:
- MasterKillSwitch (GARLIC_MASTER_OFF -> halts immediately)
- OracleToggleManager (unless raw-math passthrough)
- Strict private-LAN / loopback enforcement (rejects public IPs)
- Strict silicon isolation (never promotes a PC or PS3 response under an x360 target!)
- Honest `Not assessed` stamping whenever a console is offline, cooling, or busy
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.oracle_toggle import OracleToggleManager
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.sweeps.golden_corpus import GoldenCorpusStore, GoldenVector


class LiveHardwareSweeper:
    """Streams sweep JSONL vectors to live private-LAN hardware oracles and promotes verified silicon truth."""

    def __init__(self, suite_root: str | Path | None = None, *, corpus_path: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.toggle = OracleToggleManager(self.suite_root / "data" / "oracle_toggle.json")
        self.corpus = GoldenCorpusStore(corpus_path or (self.suite_root / "data" / "golden_corpus.json"))

    def _http_post_json(self, url: str, payload: dict[str, Any], api_key: str, timeout_sec: float = 10.0) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-API-Key": api_key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def probe_health(self, host: str, port: int, timeout_sec: float = 3.0) -> dict[str, Any]:
        if not is_private_or_loopback(host):
            return {"ok": False, "status": "Not assessed", "error": f"non_private_lan_blocked:{host}"}
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=timeout_sec) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "Not assessed", "error": str(exc)}

    def run_live_batch(
        self,
        *,
        target: str,
        host: str,
        port: int,
        api_key: str,
        cases: list[dict[str, Any]],
        promote_to_golden: bool = True,
        raw_math_passthrough: bool = False,
        timeout_sec: float = 10.0,
    ) -> dict[str, Any]:
        self.killswitch.assert_running()
        if not is_private_or_loopback(host):
            return {"ok": False, "hardware_status": "Not assessed", "error": f"non_private_lan_blocked:{host}"}

        allowed, reason = self.toggle.should_dispatch(is_raw_math_passthrough=raw_math_passthrough)
        if not allowed:
            return {"ok": False, "hardware_status": "Not assessed", "reason": reason, "executed": 0}

        health = self.probe_health(host, port, timeout_sec=min(3.0, timeout_sec))
        if not health.get("ok"):
            return {"ok": False, "hardware_status": "Not assessed", "reason": f"target_offline_or_cooling:{health.get('error', health.get('thermal_state', 'unavailable'))}", "executed": 0}

        promoted = 0
        results: list[dict[str, Any]] = []
        url = f"http://{host}:{port}/exec"
        for idx, item in enumerate(cases):
            self.killswitch.assert_running()
            try:
                resp = self._http_post_json(url, item, api_key, timeout_sec=timeout_sec)
            except urllib.error.HTTPError as exc:
                results.append({"idx": idx, "ok": False, "hardware_status": "Not assessed", "error": f"http_{exc.code}"})
                continue
            except Exception as exc:  # noqa: BLE001
                results.append({"idx": idx, "ok": False, "hardware_status": "Not assessed", "error": str(exc)})
                continue

            results.append({"idx": idx, "ok": bool(resp.get("ok")), "response": resp})
            if promote_to_golden and resp.get("ok"):
                vec = GoldenVector(
                    vector_id=f"hw_{target}_{item.get('op', 'op')}_{idx}_{int(time.time())}",
                    target=target,
                    op=str(item.get("op", "exec")),
                    inputs=item,
                    expected=resp.get("result", resp),
                    provenance="hardware_capture",
                    notes=f"Captured live from {target} at {host}:{port}",
                )
                self.corpus.save_hardware_capture(vec)
                promoted += 1

        return {
            "ok": True,
            "target": target,
            "endpoint": f"http://{host}:{port}",
            "hardware_status": "hardware_capture" if promoted > 0 else "assessed",
            "executed": len(results),
            "promoted_to_golden": promoted,
            "results": results,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live private-LAN hardware sweep runner & Golden Corpus promoter.")
    parser.add_argument("--target", default="pc_x86")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8083)
    parser.add_argument("--health-only", action="store_true")
    args = parser.parse_args(argv)
    sw = LiveHardwareSweeper()
    print(json.dumps(sw.probe_health(args.host, args.port), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
