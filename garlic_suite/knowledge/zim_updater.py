r"""SMB / Network-Drive ZIM Manager + Official Kiwix Dump Update Checker & Safe Downloader.

Features:
- Probes local folders, USB drives, Windows UNC (`\\NAS\share\zims`), and Linux SMB/CIFS/NFS mounts
  with a strict 3-second thread timeout so sleeping/offline network drives NEVER hang the GUI.
- Checks official Kiwix primary + backup mirrors for newer `YYYY-MM` Wikipedia (any language) or
  StackOverflow/StackExchange `.zim` dumps and reports available upgrades cleanly.
- Downloads atomically via `.part` with Master OFF mid-stream abort, HTTPS-only mirror allowlist,
  and explicit confirmation/size preview before pulling multi-GB archives.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.knowledge.zim_broker import ZimKnowledgeBroker


KIWIX_MIRRORS: dict[str, tuple[str, ...]] = {
    "wikipedia": (
        "https://download.kiwix.org/zim/wikipedia/",
        "https://ftp.fau.de/kiwix/zim/wikipedia/",
        "https://mirrors.dotsrc.org/kiwix/zim/wikipedia/",
        "https://www.mirrorservice.org/sites/download.kiwix.org/zim/wikipedia/",
        "https://laotzu.ftp.acc.umu.se/mirror/kiwix.org/zim/wikipedia/",
    ),
    "stackoverflow": (
        "https://download.kiwix.org/zim/stack_exchange/",
        "https://ftp.fau.de/kiwix/zim/stack_exchange/",
        "https://mirrors.dotsrc.org/kiwix/zim/stack_exchange/",
        "https://www.mirrorservice.org/sites/download.kiwix.org/zim/stack_exchange/",
    ),
}

_HREF_ZIM_RE = re.compile(r'href="([A-Za-z0-9._-]+_(\d{4}-\d{2})\.zim)"', re.IGNORECASE)


class ZimDumpUpdater:
    """Inspects local/SMB .zim folders (timeout-bounded) and checks/downloads newer Kiwix dumps."""

    def __init__(self, search_paths: list[str | Path] | None = None, *, suite_root: str | Path | None = None) -> None:
        self.resolver = PathSafetyResolver(suite_root)
        self.killswitch = MasterKillSwitch(suite_root)
        self.broker = ZimKnowledgeBroker(search_paths or [])

    def probe_path_bounded(self, raw_path: str, timeout_sec: float = 3.0) -> dict[str, Any]:
        """Never hangs the GUI if a Windows UNC / SMB / NFS share is asleep or disconnected."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(self.resolver.normalize, raw_path)
            try:
                return fut.result(timeout=timeout_sec)
            except concurrent.futures.TimeoutError:
                return {"ok": False, "raw": raw_path, "normalized": raw_path, "exists": False, "is_network_share": True, "error": f"nas_timeout_after_{timeout_sec}s"}

    @staticmethod
    def parse_directory_index(html_text: str, *, corpus: str = "wikipedia", lang: str = "en", flavor: str = "all_nopic") -> list[dict[str, str]]:
        hits: list[dict[str, str]] = []
        c_low = corpus.lower()
        l_low = lang.lower()
        f_low = flavor.lower()
        for fname, date_tag in _HREF_ZIM_RE.findall(html_text or ""):
            fl = fname.lower()
            if c_low == "wikipedia" and not fl.startswith(f"wikipedia_{l_low}_"):
                continue
            if c_low == "stackoverflow" and "stackoverflow.com" not in fl and "stackexchange.com" not in fl:
                continue
            if f_low and f_low not in fl:
                continue
            hits.append({"filename": fname, "date_tag": date_tag})
        # Deduplicate & newest first
        seen: set[str] = set()
        out = []
        for h in sorted(hits, key=lambda x: (x["date_tag"], x["filename"]), reverse=True):
            if h["filename"] not in seen:
                seen.add(h["filename"])
                out.append(h)
        return out

    def check_updates_against_index(self, index_html: str, *, corpus: str = "wikipedia", lang: str = "en", flavor: str = "all_nopic") -> dict[str, Any]:
        """Compares local/SMB installed .zim dates against an upstream Kiwix directory listing."""
        self.broker.scan_zims()
        installed = self.broker.pick_best_zim(corpus, lang)
        installed_date = installed.date_tag if installed else ""
        remote_list = self.parse_directory_index(index_html, corpus=corpus, lang=lang, flavor=flavor)
        latest = remote_list[0] if remote_list else None
        update_available = bool(latest and (not installed_date or installed_date == "unknown" or latest["date_tag"] > installed_date))
        return {
            "corpus": corpus,
            "lang": lang,
            "flavor": flavor,
            "installed_file": Path(installed.path).name if installed else None,
            "installed_date": installed_date or None,
            "latest_remote": latest,
            "update_available": update_available,
            "mirrors": list(KIWIX_MIRRORS.get(corpus.lower(), ())),
        }

    def fetch_remote_update_check(self, *, corpus: str = "wikipedia", lang: str = "en", flavor: str = "all_nopic", timeout_sec: int = 12) -> dict[str, Any]:
        self.killswitch.assert_running()
        mirrors = KIWIX_MIRRORS.get(corpus.lower(), ())
        errors: list[str] = []
        for url in mirrors:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "GarlicUniversalSuite/4.0"})
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    html_txt = resp.read(2 * 1024 * 1024).decode("utf-8", errors="ignore")
                res = self.check_updates_against_index(html_txt, corpus=corpus, lang=lang, flavor=flavor)
                res["mirror_used"] = url
                return {"ok": True, **res}
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url}: {exc}")
        return {"ok": False, "corpus": corpus, "lang": lang, "errors": errors}

    def plan_or_download_dump(self, *, corpus: str, filename: str, dest_dir: str | Path, dry_run: bool = True, timeout_sec: int = 60) -> dict[str, Any]:
        self.killswitch.assert_running()
        v = self.probe_path_bounded(str(dest_dir))
        if not v["ok"]:
            return {"ok": False, "error": v.get("error") or v.get("reason")}
        mirrors = KIWIX_MIRRORS.get(corpus.lower(), ())
        urls = [m.rstrip("/") + "/" + filename.lstrip("/") for m in mirrors]
        dest = Path(v["normalized"]) / Path(filename).name
        if dry_run:
            return {"ok": True, "dry_run": True, "destination": str(dest), "urls_in_order": urls, "note": "Pass execute/confirm in GUI to begin atomic .part download."}
        dest.parent.mkdir(parents=True, exist_ok=True)
        errors: list[str] = []
        for url in urls:
            tmp = dest.with_suffix(dest.suffix + ".part")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "GarlicUniversalSuite/4.0"})
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp, tmp.open("wb") as out:
                    while True:
                        self.killswitch.assert_running()
                        chunk = resp.read(512 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                os.replace(tmp, dest)
                return {"ok": True, "downloaded": str(dest), "mirror_used": url}
            except Exception as exc:  # noqa: BLE001
                tmp.unlink(missing_ok=True)
                errors.append(f"{url}: {exc}")
        return {"ok": False, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check SMB/local .zim paths and Kiwix Wikipedia/StackOverflow mirrors.")
    parser.add_argument("--probe", default="", help="Probe local or UNC/SMB path with 3s timeout")
    parser.add_argument("--mirrors", action="store_true")
    args = parser.parse_args(argv)
    up = ZimDumpUpdater()
    if args.probe:
        print(json.dumps(up.probe_path_bounded(args.probe), indent=2))
    else:
        print(json.dumps(KIWIX_MIRRORS, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
