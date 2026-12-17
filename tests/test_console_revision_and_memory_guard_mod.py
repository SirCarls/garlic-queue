"""Unit tests for console_revision_and_memory_guard_mod.py."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE, _HERE.parent / "garlic_queue" / "extended_modules", _HERE.parent / "garlic_queue" / "builtin_modules", _HERE.parent / "modules"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))

import console_revision_and_memory_guard_mod as rmg  # noqa: E402


class RevisionAndMemoryGuardTests(unittest.TestCase):
    def test_contract_and_full_console_coverage(self) -> None:
        self.assertLessEqual(len(rmg.NAME), 40)
        self.assertLessEqual(len(rmg.ABOUT), 200)
        self.assertNotIn("\n", rmg.ABOUT)
        h = rmg.helper(None)
        self.assertIsNotNone(h)
        self.assertEqual(h.word, "REVMEM")
        self.assertLessEqual(len(h.describe()), 400)
        self.assertLessEqual(len(h.prompt()), 800)
        for t in rmg.TOOLS:
            self.assertLessEqual(len(json.dumps(t)), 1500)

        consoles = {r.console for r in rmg.REVISION_CATALOG}
        self.assertEqual(consoles, {"x360", "ps3", "ps4", "ps2", "xbox", "ps5"})

    def test_subrevision_specific_hazards(self) -> None:
        c4 = rmg.call("console_revision_lookup", {"query": "corona_4gb"})["revisions"][0]
        self.assertIn("4 GB onboard eMMC", c4["storage_flash"])
        self.assertIn("Mu0:", c4["brick_or_hardware_hazard"])

        ss12 = rmg.call("console_revision_lookup", {"query": "superslim_12gb_emmc"})["revisions"][0]
        self.assertIn("usb000", ss12["brick_or_hardware_hazard"])

        x16 = rmg.call("console_revision_lookup", {"query": "xbox_1.6"})["revisions"][0]
        self.assertIn("NOT boot", x16["brick_or_hardware_hazard"])

        p90 = rmg.call("console_revision_lookup", {"query": "9000x"})["revisions"]
        self.assertTrue(any("OpenGate" in r["softmod_exploit"] for r in p90))

    def test_memory_budget_audit_catches_leak_and_bloat(self) -> None:
        res = rmg.call(
            "memory_budget_audit",
            {"server_count": 10, "console_count": 6, "queued_jobs_on_disk": 1200, "hours_running": 24, "nested_subtabs_enabled": True},
        )
        self.assertFalse(res["ok"])
        areas = " ".join(f["area"] for f in res["findings"])
        self.assertIn("dashboard_tab.py", areas)
        self.assertIn("models_tab.py", areas)
        self.assertIn("gui.py", areas)
        self.assertIn("consoles_tab.py", areas)

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            self.assertIsNotNone(rmg.check(None))
            self.assertIsNone(rmg.helper(None))
            with self.assertRaises(ValueError):
                rmg.call("console_revision_lookup", {"query": "jasper"})


if __name__ == "__main__":
    unittest.main()
