"""Checking the 360's stick after a copy by hand: says what is missing, old or dangerous, and changes nothing."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garlic_queue import consoles, x360_stick  # noqa: E402

WANTED = {"xenon.elf": b"new program", "Apps/Garlic 360 Oracle/default.xex": b"launcher"}


class Stick(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        for rel, content in WANTED.items():
            (self.top / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.top / rel).write_bytes(content)

    def ready(self):
        self.lines = []
        return x360_stick.report(self.top, "a stick", WANTED, self.lines.append)

    def test_a_good_copy_is_ready_and_unchanged(self):
        before = {p: p.stat().st_mtime_ns for p in self.top.rglob("*")}
        self.assertTrue(self.ready())
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.top.rglob("*")})

    def test_missing_old_and_damaged_files_are_named(self):
        (self.top / "xenon.elf").write_bytes(b"old")
        self.assertFalse(self.ready())
        self.assertIn("older build", "".join(self.lines))
        (self.top / "xenon.elf").write_bytes(b"new progran")
        self.assertFalse(self.ready())
        (self.top / "xenon.elf").unlink()
        self.assertFalse(self.ready())
        self.assertIn("xenon.elf is missing", "".join(self.lines))

    def test_files_in_the_wrong_folder_are_named_with_the_right_one(self):
        for wrong, right in (("Apps/xenon.elf", "xenon.elf"), ("for-the-stick/xenon.elf", "xenon.elf"),
                             ("Garlic 360 Oracle/default.xex", "Apps/Garlic 360 Oracle/default.xex"),
                             ("Apps/Apps/Garlic 360 Oracle/default.xex", "Apps/Garlic 360 Oracle/default.xex")):
            path = self.top / wrong
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            self.assertEqual(x360_stick.misplaced(self.top, WANTED), [(wrong, right)])
            self.assertFalse(self.ready())
            path.unlink()

    def test_the_launchers_old_folder_is_explained(self):
        old, new = self.top / "Apps/XeLL Launch", self.top / "Apps/Garlic 360 Oracle"
        new.rename(old)
        text = " ".join(line for _, line in x360_stick.check(self.top, WANTED))
        self.assertFalse(self.ready())
        self.assertIn("Rename the folder Apps/XeLL Launch to Garlic 360 Oracle", text)
        old.rename(new)
        self.assertTrue(self.ready())
        old.mkdir()
        (old / "default.xex").write_bytes(b"launcher")
        self.assertTrue(self.ready())

    def test_other_programs_files_are_left_alone(self):
        for other in ("BadUpdatePayload/default.xex", "Apps/Simple 360 NAND Flasher/Default.xex", "Content/a/xenon.elf"):
            (self.top / other).parent.mkdir(parents=True, exist_ok=True)
            (self.top / other).write_bytes(b"x")
        self.assertTrue(self.ready())

    def test_the_files_and_folders_are_the_ones_xell_and_the_launcher_need(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console-oracle"))
        import x360_usb_safety
        self.assertEqual(x360_usb_safety.ORACLE_STICK_NAMES,
                         ("xenon.elf", "Apps/Garlic 360 Oracle/default.xex", "Apps/Garlic 360 Oracle/xell.bin"))

    def test_files_xell_would_take_first_are_refused_in_any_case(self):
        (self.top / "UpdFlash.BIN").write_bytes(b"")
        self.assertFalse(self.ready())
        self.assertIn("UpdFlash.BIN must not be", "".join(self.lines))

    def test_only_a_checked_stick_is_used(self):
        for sticks, chosen, want in (([("/a", "A")], "", "/a"), ([], "", None), ([("/a", "A"), ("/b", "B")], "", None),
                                     ([("/a", "A"), ("/b", "B")], "B", "/b"), ([("/a", "A")], "/a", None),
                                     ([("/a", "another stick")], "A", None)):
            with mock.patch.object(consoles, "usb_sticks", lambda s, r=sticks: r):
                self.assertEqual(x360_stick.find(None, chosen)[0], want)


if __name__ == "__main__":
    unittest.main()
