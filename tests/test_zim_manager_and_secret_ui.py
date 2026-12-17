"""Unit tests for ZIM discovery/SMB/UNC path edge cases, Kiwix update checks/downloads, MultiZimWiki, and focus-masked secret inputs."""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from garlic_queue import config, secret_ui, zim_manager  # noqa: E402
from garlic_queue.wiki import MultiZimWiki, open_multi_wiki  # noqa: E402
from tests.test_garlic_queue import GERMAN, OLD_ENGLISH, make_zim  # noqa: E402


class FakeEntry:
    """Headless Entry stand-in verifying exact Tkinter focus/idle/lock masking state transitions."""

    def __init__(self) -> None:
        self.cfg = {"show": ""}
        self.bindings: dict[str, list] = {}
        self._after_seq = 0
        self._timers: dict[int, tuple] = {}
        self.focused = False

    def configure(self, **kw) -> None:
        self.cfg.update(kw)

    def bind(self, seq: str, cb, add=None) -> None:
        self.bindings.setdefault(seq, []).append(cb)

    def emit(self, seq: str) -> None:
        if seq == "<FocusIn>":
            self.focused = True
        elif seq == "<FocusOut>":
            self.focused = False
        for cb in self.bindings.get(seq, []):
            cb(None)

    def focus_get(self):
        return self if self.focused else None

    def after(self, ms: int, cb) -> int:
        self._after_seq += 1
        self._timers[self._after_seq] = (ms, cb)
        return self._after_seq

    def after_cancel(self, aid: int) -> None:
        self._timers.pop(aid, None)

    def run_pending_timer(self) -> None:
        if self._timers:
            aid, (_ms, cb) = next(iter(self._timers.items()))
            self._timers.pop(aid, None)
            cb()


class SecretMaskTests(unittest.TestCase):
    def test_obfuscated_when_unfocused_idle_return_escape_or_locked(self) -> None:
        e = FakeEntry()
        events = []
        ctrl = secret_ui.attach_focus_mask(e, idle_ms=8000, on_mask_change=events.append)

        # Immediately masked on creation
        self.assertEqual(e.cfg["show"], "•")

        # Reveals only while actively focused
        e.emit("<FocusIn>")
        self.assertEqual(e.cfg["show"], "")
        self.assertTrue(len(e._timers) == 1)

        # Idle timeout re-masks automatically
        e.run_pending_timer()
        self.assertEqual(e.cfg["show"], "•")

        # Key press while focused unmasks and restarts timer, FocusOut / Return / Escape / Unmap re-mask immediately
        e.emit("<KeyRelease>")
        self.assertEqual(e.cfg["show"], "")
        e.emit("<Return>")
        self.assertEqual(e.cfg["show"], "•")

        e.emit("<FocusIn>")
        self.assertEqual(e.cfg["show"], "")
        e.emit("<Escape>")
        self.assertEqual(e.cfg["show"], "•")

        e.emit("<FocusIn>")
        e.emit("<Unmap>")
        self.assertEqual(e.cfg["show"], "•")

        # Always-hide manual lock stays masked even when clicked/focused/typing
        self.assertTrue(ctrl["toggle_lock"]())
        e.emit("<FocusIn>")
        self.assertEqual(e.cfg["show"], "•")
        e.emit("<KeyRelease>")
        self.assertEqual(e.cfg["show"], "•")

        # Unlock while still focused allows input again, then FocusOut re-masks
        self.assertFalse(ctrl["toggle_lock"]())
        self.assertEqual(e.cfg["show"], "")
        e.emit("<FocusOut>")
        self.assertEqual(e.cfg["show"], "•")


class ZimManagerAndMultiWikiTests(unittest.TestCase):
    def test_paths_with_spaces_special_chars_unc_and_gvfs(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            special = Path(d) / "My Wiki (Offline) & Notes!"
            special.mkdir()
            resolved, is_net, _ = zim_manager.resolve_zim_location(f'"{special}"')
            self.assertEqual(Path(resolved), special.resolve())
            self.assertFalse(is_net)

            # UNC path recognition
            unc_res, unc_net, _ = zim_manager.resolve_zim_location(r"\\fileserver\share\Wikipedia_")
            self.assertTrue(unc_net)
            self.assertIn("fileserver", unc_res)

            # GVFS smb:// session resolution on POSIX
            fake_runtime = Path(d) / "run_user"
            gvfs_mount = fake_runtime / "gvfs" / "smb-share:server=nas.local,share=wikishare" / "Wikipedia_"
            gvfs_mount.mkdir(parents=True)
            zim_a = make_zim(gvfs_mount / "wikipedia_en_all_nopic_2026-06.zim", OLD_ENGLISH, minor=0, compression="none")
            with mock.patch("garlic_queue.zim_manager.os.name", "posix"), \
                 mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(fake_runtime)}):
                res_smb, smb_net, note = zim_manager.resolve_zim_location("smb://nas/wikishare/Wikipedia_")
                self.assertTrue(smb_net)
                self.assertEqual(Path(res_smb), gvfs_mount)
                self.assertIn("Read-only GVFS", note)

                found = zim_manager.discover_zims(config.Settings(), include_gvfs=True)
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].date_tag, "2026-06")
                self.assertEqual(found[0].path, str(zim_a))

    def test_multi_zim_wiki_searches_across_archives(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            z1 = make_zim(p / "wikipedia_en_all_nopic_2026-06.zim", OLD_ENGLISH, minor=0, compression="none")
            z2 = make_zim(p / "wikipedia_de_all_nopic_2026-05.zim", GERMAN)
            s = config.Settings(wiki_dirs=[str(p)])
            with mock.patch("garlic_queue.zim_manager.auto_gvfs_wiki_dirs", return_value=[]):
                reader = open_multi_wiki(s)
                self.assertIsInstance(reader, MultiZimWiki)
                self.assertIn("only natural satellite", reader.get("Moon"))
                self.assertIn("einzige natürliche Satellit", reader.get("Mond"))
                self.assertTrue(reader.suggest("Mo"))
            self.assertEqual(z1.parent, z2.parent)

    def test_kiwix_url_validation_update_check_and_download(self) -> None:
        with self.assertRaises(ValueError):
            zim_manager.validate_zim_url("http://download.kiwix.org/zim/wikipedia/test.zim")
        with self.assertRaises(ValueError):
            zim_manager.validate_zim_url("https://untrusted.example.com/test.zim")

        class FakeResp(io.BytesIO):
            def __init__(self, body: bytes) -> None:
                super().__init__(body)
                self.headers = {"Content-Length": str(len(body))}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.close()

        class FakeOpener:
            def __init__(self, payload_by_url: dict[str, bytes]) -> None:
                self.payloads = payload_by_url

            def open(self, req, timeout=10):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                return FakeResp(self.payloads[url])

        html_wiki = b'<a href="wikipedia_en_all_nopic_2026-10.zim">new</a><a href="wikipedia_en_all_mini_2026-09.zim">mini</a>'
        html_se = b'<a href="stackoverflow.com_en_all_2026-08.zim">so</a>'
        fake_zim_bytes = b"ZIM_TEST_PAYLOAD" * 64
        expected_sha = hashlib.sha256(fake_zim_bytes).hexdigest()

        dl_url = "https://download.kiwix.org/zim/wikipedia/wikipedia_en_all_nopic_2026-10.zim"
        opener = FakeOpener({
            "https://download.kiwix.org/zim/wikipedia/": html_wiki,
            "https://download.kiwix.org/zim/stack_exchange/": html_se,
            dl_url: fake_zim_bytes,
        })
        installed = [
            zim_manager.ZimEntry("wikipedia", "en", "all_nopic", "2026-06", "/tmp/old.zim",
                                 "wikipedia_en_all_nopic_2026-06.zim", 10.0, False, False)
        ]
        recs = {r["id"]: r for r in zim_manager.check_for_updates(installed, opener=opener)}
        self.assertTrue(recs["wikipedia_en_nopic"]["update_available"])
        self.assertEqual(recs["wikipedia_en_nopic"]["latest_date"], "2026-10")
        self.assertEqual(recs["stackoverflow_en_nopic"]["latest_date"], "2026-08")

        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "My ZIM Folder"
            saved = zim_manager.download_zim(dl_url, dest, expected_sha256=expected_sha, opener=opener)
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes(), fake_zim_bytes)

            # Cancelled download leaves zero .part files
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                zim_manager.download_zim(dl_url, dest, overwrite=True, cancel_event=cancel, opener=opener)
            self.assertFalse((dest / (saved.name + ".part")).exists())


if __name__ == "__main__":
    unittest.main()
