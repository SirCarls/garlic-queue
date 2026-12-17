"""Unit tests for tools/sync_deps_and_unify.py."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE, _HERE.parent / "tools"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))

import sync_deps_and_unify as sdu  # noqa: E402


class SyncDepsAndUnifyTests(unittest.TestCase):
    def test_manifest_completeness_and_opt_in_frameshift(self) -> None:
        consoles = {d.console for d in sdu.UPSTREAM_MANIFEST}
        self.assertTrue({"ps4", "ps3", "x360", "ps2", "xbox", "ps5"}.issubset(consoles))
        by_id = {d.dep_id: d for d in sdu.UPSTREAM_MANIFEST}
        self.assertTrue(by_id["ps3_frameshift_v110"].opt_in_only)
        self.assertIn("IPTVHaxx", by_id["x360_datarrest_iptvhaxx"].name)
        self.assertEqual(
            by_id["ps4_nanodns_v04"].expected_hash,
            "3843adb55e6a29fc20eb36f3d89d47341d8f0daf0f5f3a28202307036ede7180",
        )
        self.assertEqual(
            by_id["ps3_webman_mod_14750h"].expected_hash,
            "ffffa4b5356fbdcc9a737011a553793557edf0282e854cb85c961b5eff48a7a8",
        )

    def test_audit_and_unify_quarantines_drive_clutter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dl = root / "downloads"
            target = root / "clean_repo"
            quarantine = root / "outside_quarantine"
            dl.mkdir()

            z1 = dl / "garlic-queue-github-release.zip"
            with zipfile.ZipFile(z1, "w") as zf:
                zf.writestr("README.md", "# garlic-queue\n")
                zf.writestr("docs/NOTES.docx", "exported google doc")
                zf.writestr("garlic_queue/ps4_pkg_builder (1).py", "dup")
                zf.writestr("to_delete/old.py", "stale")
                zf.writestr("tests/test_ps4_helper_8082.py", f"import ps4_helper_8082\nIP='{'192.168.1.'}99'\n")

            dry = sdu.unify_downloads(dl, target, quarantine, apply=False)
            self.assertTrue(dry["dry_run"])
            self.assertFalse(target.exists())

            applied = sdu.unify_downloads(dl, target, quarantine, apply=True)
            self.assertFalse(applied["dry_run"])
            self.assertTrue((target / "README.md").is_file())
            self.assertFalse((target / "docs" / "NOTES.docx").exists())
            self.assertFalse((target / "garlic_queue" / "ps4_pkg_builder (1).py").exists())
            self.assertFalse((target / "to_delete").exists())
            self.assertTrue((quarantine / "docs" / "NOTES.docx").is_file())
            # Should flag the two known test_ps4_helper_8082.py code issues
            self.assertEqual(len(applied["hygiene"]["code_issues"]), 2)

    def test_blocks_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_zip = root / "evil.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../escape.txt", "nope")
            with self.assertRaises(ValueError):
                sdu.safe_extract_zip(bad_zip, root / "out", dry_run=True)

    def test_check_dependencies_verifies_hashes_and_skips_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            deps = Path(td)
            res = sdu.check_dependencies(deps, consoles={"ps3"}, include_opt_in=False)
            by_id = {i["dep_id"]: i for i in res["items"]}
            self.assertEqual(by_id["ps3_frameshift_v110"]["status"], "SKIPPED_OPT_IN")
            self.assertEqual(by_id["ps3_hfw_493_1"]["status"], "MISSING")

            # Place a mismatched file to verify CHECKSUM_MISMATCH detection
            bad_file = deps / "ps3" / "HFW_4.93.1_PS3UPDAT.PUP"
            bad_file.parent.mkdir(parents=True, exist_ok=True)
            bad_file.write_bytes(b"corrupt")
            res2 = sdu.check_dependencies(deps, consoles={"ps3"})
            by_id2 = {i["dep_id"]: i for i in res2["items"]}
            self.assertEqual(by_id2["ps3_hfw_493_1"]["status"], "CHECKSUM_MISMATCH")

    def test_killswitch_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                with self.assertRaises(ValueError):
                    sdu.download_dependencies(root, dry_run=True)


if __name__ == "__main__":
    unittest.main()
