#!/usr/bin/env python3
"""Exhaustive verification suite for hardened OpenZIM lookup + PS4 :8091 bridge wiring."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

import sys
_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_ROOT / 'tools'), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import ps4_lan_bridge_server_v5_2 as bridge
from garlic_queue import zim_lookup_hardened as zlh


class TestHardenedZimLookup(unittest.TestCase):
    def test_level_aware_html_nested_navbox_and_h3_under_references(self) -> None:
        raw = (
            "<html><body>"
            "<div class='navbox'><div class='inner'>HUGE NAVBOX NOISE</div></div>"
            "<nav><nav>Nested Nav Noise</nav>Outer Nav Noise</nav>"
            "<h1>Xenon (processor)</h1>"
            "<p>Xenon is a 32-bit mode PowerPC CPU with VMX128.<sup class='ref'>[1]</sup></p>"
            "<table><tr><th>Clock</th><td>3.2 GHz</td></tr></table>"
            "<table class='navbox'><tr><td>Navbox table noise</td></tr></table>"
            "<h2>Carry behavior<span class='mw-editsection'>[edit]</span></h2>"
            "<p>addc sets XER[CA] from bit 32 in 32-bit mode.</p>"
            "<h2>References</h2>"
            "<p>Ref 1: IBM PowerPC manual.</p>"
            "<h3>Primary sources</h3>"
            "<p>THIS BIBLIOGRAPHY SUBSECTION MUST STAY HIDDEN!</p>"
            "<h2>Appendix</h2>"
            "<p>Later non-boilerplate h2 returns cleanly.</p>"
            "</body></html>"
        )
        text, disambig = zlh.html_to_structured_text(raw)
        self.assertFalse(disambig)
        self.assertIn("3.2 GHz", text)
        self.assertIn("addc sets XER[CA]", text)
        self.assertIn("Later non-boilerplate h2 returns cleanly.", text)
        self.assertNotIn("HUGE NAVBOX NOISE", text)
        self.assertNotIn("Outer Nav Noise", text)
        self.assertNotIn("Navbox table noise", text)
        self.assertNotIn("[edit]", text)
        self.assertNotIn("THIS BIBLIOGRAPHY SUBSECTION MUST STAY HIDDEN", text)

    def test_split_zimaa_title_v1_redirects_disambig_and_concurrent_threads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            articles = [
                ("Xenon_CPU", "Xenon (processor)", "<h1>Xenon (processor)</h1><p>3.2 GHz tri-core PPC with VMX128.</p>"),
                ("Mercury", "Mercury", "<meta name='mw:disambiguation'/><p>Mercury may refer to: planet or element.</p>"),
                ("Cell_SPU", "Cell SPU", "<h1>Cell SPU</h1><p>Non-IEEE FTZ/RTZ single-precision floats and 256 KB LS.</p>"),
            ]
            redirects = [
                ("Xbox_360_CPU", "Xbox 360 CPU", "Xenon_CPU"),
            ]
            zim_virtual = root / "wikipedia_en_all_nopic_2026-10.zim"
            first_part = zlh.build_test_zim_v6(
                zim_virtual,
                articles,
                redirects=redirects,
                compress_codec=4,  # LZMA
                include_title_v1=True,
                split_bytes=120,  # forces 6+ split parts (.zimaa .. .zimag)
            )
            self.assertTrue(first_part.name.endswith(".zimaa"))
            self.assertGreater(len(zlh.part_paths(zim_virtual)), 4)

            so_zim = root / "stackoverflow.com_en_all_2026-11.zim"
            zlh.build_test_zim_v6(so_zim, [("Xenon_CPU", "Xenon (processor)", "<p>SO NOISE</p>")], compress_codec=2)
            undated_wiki = root / "wikipedia_en_all_nopic.zim"
            zlh.build_test_zim_v6(undated_wiki, [("Xenon_CPU", "Xenon (processor)", "<p>OLD UNDATED</p>")], compress_codec=2)

            found_single = zlh.discover_zims_safe([zim_virtual])
            self.assertEqual(len(found_single), 1)
            self.assertTrue(found_single[0].is_split)

            eng = zlh.HardenedZimEngine([root], max_excerpt_chars=900, wikipedia_only=True)
            try:
                r1 = eng.lookup("Xenon (processor)", lang="en")
                self.assertTrue(r1["found"], r1)
                self.assertIn("3.2 GHz tri-core PPC", r1["excerpt"])
                self.assertNotIn("OLD UNDATED", r1["excerpt"])
                self.assertNotIn("SO NOISE", r1["excerpt"])

                r2 = eng.lookup("Xbox 360 CPU", lang="en")
                self.assertTrue(r2["found"], r2)
                self.assertIn("VMX128", r2["excerpt"])

                r3 = eng.lookup("Mercury", lang="en")
                self.assertTrue(r3["found"], r3)
                self.assertTrue(r3["disambiguation"])

                # 48 concurrent reads across 8 threads on a 6+ part split archive with <= 4 open handles!
                def _worker(i: int) -> bool:
                    q = ("Xenon (processor)", "Xbox 360 CPU", "Cell SPU", "Mercury")[i % 4]
                    res = eng.lookup(q, lang="en")
                    return bool(res.get("found"))

                with ThreadPoolExecutor(max_workers=8) as ex:
                    outcomes = list(ex.map(_worker, range(48)))
                self.assertTrue(all(outcomes))
                for book in eng._books.values():
                    self.assertLessEqual(len(book._io._handles), zlh.MAX_OPEN_PART_HANDLES)
            finally:
                eng.close()

    def test_unified_wiki_command_parser_and_ps4_bridge_live_zim(self) -> None:
        c1 = zlh.parse_unified_wiki_command("<think>hmm</think>\nNEED_WIKI: Xenon (processor) [lang=en]", ps4_wikipedia_only=True)
        self.assertEqual(c1[0]["title"], "Xenon (processor)")
        self.assertEqual(c1[0]["lang"], "en")

        c2 = zlh.parse_unified_wiki_command("WIKI_LOOKUP: Cell SPU | FTZ; Xenon | VMX128", ps4_wikipedia_only=True)
        self.assertEqual(len(c2), 2)

        self.assertEqual(zlh.parse_unified_wiki_command("NEED_SO: segfault c++", ps4_wikipedia_only=True), [])
        self.assertEqual(zlh.parse_unified_wiki_command("NEED_WIKI: foo; rm -rf /", ps4_wikipedia_only=True), [])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zpath = root / "wikipedia_en_all_nopic_2026-10.zim"
            zlh.build_test_zim_v6(
                zpath,
                [("Cell_SPU", "Cell SPU", "<h1>Cell SPU</h1><p>SPU flushes denormals to zero.</p>")],
            )
            state = bridge.Ps4LanBridgeState(bridge_token="tok-abc", zim_paths=(root,))
            srv = bridge.create_bridge_server(state, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. /zim/catalog exposes zero host paths
                req_cat = urllib.request.Request(
                    f"http://127.0.0.1:{port}/zim/catalog",
                    headers={"Authorization": "Bearer tok-abc"},
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req_cat, timeout=5) as rc:
                    cat_raw = rc.read().decode("utf-8")
                    self.assertNotIn(str(root), cat_raw)
                    self.assertEqual(len(json.loads(cat_raw)["archives"]), 1)

                # 2. /zim/lookup executes against real OpenZIM 6.1 archive
                body = json.dumps({"topic": "Cell SPU", "lang": "en"}).encode("utf-8")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/zim/lookup",
                    data=body,
                    headers={"Authorization": "Bearer tok-abc", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    res = json.loads(r.read())
                    self.assertTrue(res["found"], res)
                    self.assertIn("flushes denormals to zero", res["excerpt"])
                    self.assertNotIn(str(root), json.dumps(res))
            finally:
                srv.shutdown()
                srv.server_close()
                state.close()


if __name__ == "__main__":
    unittest.main()
