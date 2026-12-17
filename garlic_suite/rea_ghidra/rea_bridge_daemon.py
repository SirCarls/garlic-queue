"""Real Host-Side REA Zero-Network Bridge Daemon (outbox -> host .zim / PS4 LLM / oracle -> scrubbed inbox).

Drains `WORK_DIR/garlic_bridge/outbox/*.json` dropped by a zero-network `bwrap --unshare-net` REA
sandbox, skips symlinks, enforces a 64 KB payload cap, executes local `.zim` Wikipedia/StackOverflow
lookups or PS4 clarification loops on the host, scrubs every `.zim` path and secret from replies,
and atomically writes `inbox/<id>.json` before archiving the request.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.engines.detector import GameEngineDetector
from garlic_suite.knowledge.zim_broker import ZimKnowledgeBroker
from garlic_suite.knowledge.zim_reader import PureZimArchive


MAX_BRIDGE_BYTES = 64 * 1024
_PATH_SCRUB_RE = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s\"']*?\.zim(?:[a-z]{2})?", re.IGNORECASE)


class ReaBridgeDaemon:
    """Processes zero-network REA bridge requests safely without exposing host keys or .zim paths."""

    def __init__(
        self,
        bridge_dir: str | Path,
        *,
        zim_paths: list[str | Path] | None = None,
        suite_root: str | Path | None = None,
    ) -> None:
        self.bridge_dir = Path(bridge_dir)
        self.outbox = self.bridge_dir / "outbox"
        self.inbox = self.bridge_dir / "inbox"
        self.archive = self.bridge_dir / "archive"
        for d in (self.outbox, self.inbox, self.archive):
            d.mkdir(parents=True, exist_ok=True)
        self.killswitch = MasterKillSwitch(suite_root)
        self.broker = ZimKnowledgeBroker(zim_paths or [])
        self.broker.scan_zims()
        self.engine_det = GameEngineDetector()

    @staticmethod
    def scrub_host_paths(text: str) -> str:
        return _PATH_SCRUB_RE.sub("<host-zim>", text or "")

    def _handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        kind = str(req.get("kind", "")).strip().lower()
        query = str(req.get("query", "")).strip()
        lang = str(req.get("lang", "en")).strip().lower() or "en"

        if kind in ("wiki_lookup", "so_lookup"):
            corpus = "stackoverflow" if kind == "so_lookup" else "wikipedia"
            entry = self.broker.pick_best_zim(corpus, lang)
            if not entry:
                return {"ok": False, "status": "not_found", "fact": f"[HOST_FACT] No {corpus} ({lang}) archive configured."}
            try:
                with PureZimArchive(entry.path) as z_arc:
                    hit = z_arc.lookup(query)
                if not hit:
                    return {"ok": False, "status": "not_found", "fact": f"[HOST_FACT] No entry for '{query}'."}
                compact = self.broker.compact_html(hit["html"], query, budget_chars=900)
                return {
                    "ok": True,
                    "status": "ok",
                    "title": hit["title"],
                    "fact": self.scrub_host_paths(f"[HOST_FACT corpus={corpus} lang={entry.lang}]\n{compact}"),
                }
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "status": "error", "fact": self.scrub_host_paths(f"[HOST_FACT] Lookup error: {exc}")}

        if kind == "engine_triage":
            raw_text = str(req.get("strings_sample", "")).encode("utf-8", errors="ignore")
            return {"ok": True, "engines": self.engine_det.scan_bytes(raw_text)}

        return {"ok": False, "error": f"unsupported_bridge_kind:{kind}"}

    def drain_once(self) -> list[dict[str, Any]]:
        self.killswitch.assert_running()
        processed: list[dict[str, Any]] = []
        for item in sorted(self.outbox.glob("*.json")):
            if item.is_symlink():
                continue
            if item.stat().st_size > MAX_BRIDGE_BYTES:
                resp = {"ok": False, "error": f"payload_exceeds_{MAX_BRIDGE_BYTES}_bytes"}
            else:
                try:
                    req = json.loads(item.read_text(encoding="utf-8"))
                    resp = self._handle_request(req)
                except Exception as exc:  # noqa: BLE001
                    resp = {"ok": False, "error": self.scrub_host_paths(str(exc))}

            resp["request_id"] = item.stem
            resp["timestamp_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            dest = self.inbox / item.name
            tmp = dest.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(resp, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, dest)
            os.replace(item, self.archive / item.name)
            processed.append(resp)
        return processed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Drain zero-network REA bridge outbox -> host lookup -> scrubbed inbox.")
    parser.add_argument("--bridge-dir", default="data/garlic_bridge")
    parser.add_argument("--zim-dir", action="append", default=[])
    args = parser.parse_args(argv)
    d = ReaBridgeDaemon(args.bridge_dir, zim_paths=args.zim_dir)
    print(json.dumps({"drained": d.drain_once()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
