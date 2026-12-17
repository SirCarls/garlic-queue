"""The Bad Update stick (BuilderBackend.action_x360_badupdate_usb in console-oracle/ps3_oracle_core.py), made from
stand-in downloads shaped like each project's release. [console-oracles] 2026-12-08 (owner: "make a linux builder
too"). Nothing outside a temporary folder is touched."""
import importlib.util
import io
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CORE = ROOT_DIR / "console-oracle" / "ps3_oracle_core.py"


def load_core():
    spec = importlib.util.spec_from_file_location("oracle_core_badupdate_test", CORE)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(CORE.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(CORE.parent))
    return module


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


class BadUpdateStick(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = load_core()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.dl, self.stick = t / "dl", t / "stick"
        self.dl.mkdir()
        self.stick.mkdir()
        make_zip(self.dl / "Xbox360BadUpdate-Retail-USB.zip", {
            "Rock Band Blitz/BadUpdatePayload/default.xex": "BU", "Rock Band Blitz/BadUpdatePayload/stage.bin": "S",
            "Rock Band Blitz/Content/0000000000000000/5841122D/00000001/save": "SAVE",
            "Tony Hawk's American Wasteland/BadUpdatePayload/default.xex": "THAW"})
        make_zip(self.dl / "XeUnshackle.zip", {"XeUnshackle/BadUpdatePayload/default.xex": "XEU",
                                               "XeUnshackle/launch.ini": "[Plugins]\n",
                                               "XeUnshackle/README - IMPORTANT.txt": "x"})
        make_zip(self.dl / "rbblitz-trial.zip", {"Content/0000000000000000/5841122D/00080000/demo": "DEMO"})
        make_zip(self.dl / "xell-launch.zip", {"XeLL Launch/default.xex": "XLX", "XeLL Launch/xell.bin": "NEW"})
        with tarfile.open(self.dl / "XeLL_Reloaded-2stages-v0.993.tar.gz", "w:gz") as tf:
            info = tarfile.TarInfo("XeLL_Reloaded-2stages-v0.993/xell-2f.bin")
            info.size = 3
            tf.addfile(info, io.BytesIO(b"OLD"))
        self.core.BADUPDATE_DIR = self.dl
        self._orig_volume_info = self.core.usb_safety.usb_volume_info
        self._orig_mount_text = self.core.usb_safety.mount_text_problem
        self._orig_flags = (
            self.core.USB_WRITES_CLEARED,
            self.core.usb_safety.USB_WRITES_CLEARED,
            self.core.usb_safety._TEST_PROBE_OK,
        )
        self.core.USB_WRITES_CLEARED = True
        self.core.usb_safety.USB_WRITES_CLEARED = True
        self.core.usb_safety._TEST_PROBE_OK = True
        self.core.usb_safety.mount_text_problem = lambda _p: None
        self._stick_fs = "vfat"
        self._vol = self.core.usb_safety.VolumeInfo(
            fstype=self._stick_fs,
            mountpoint=str(self.stick.resolve()),
            device="/dev/sdb1",
            removable=True,
            usb_bus=True,
            parttype="ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",
            label="XBOX360",
            identity="SanDisk USB 16G (/dev/sdb)",
        )
        def _probe(_p):
            self._vol.fstype = self._stick_fs
            return self._vol
        self.core.usb_safety.usb_volume_info = _probe
        self.core.usb_filesystem = lambda p: self._stick_fs
        self._confirmed = self.core.usb_safety.device_identity(self._vol)
        self.b = self.core.BuilderBackend()
        self.b.run_bg = lambda fn: fn()
        self.b.save_cfg = lambda d: self.b.cfg.update(d)
        self.b.cfg.update({"x360_usb": str(self.stick), "x360_is_e": ""})
        self.logs = []
        self.b.log = self.logs.append

    def tearDown(self):
        self.core.usb_safety.usb_volume_info = self._orig_volume_info
        self.core.usb_safety.mount_text_problem = self._orig_mount_text
        (
            self.core.USB_WRITES_CLEARED,
            self.core.usb_safety.USB_WRITES_CLEARED,
            self.core.usb_safety._TEST_PROBE_OK,
        ) = self._orig_flags
        self.tmp.cleanup()

    def read(self, rel):
        return (self.stick / rel).read_text()

    def test_stick_has_everything_in_place(self):
        self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})
        self.assertEqual(self.read("BadUpdatePayload/default.xex"), "XEU")       # XeUnshackle over Bad Update
        self.assertEqual(self.read("BadUpdatePayload/stage.bin"), "S")
        self.assertEqual(self.read("Content/0000000000000000/5841122D/00080000/demo"), "DEMO")
        self.assertEqual(self.read("Apps/XeLL Launch/xell.bin"), "OLD")            # not a 360 E: xell-2f.bin
        self.assertIn("Default = Usb:\\Apps\\XeLL Launch\\default.xex", self.read("launch.ini"))
        self.assertFalse((self.stick / "README - IMPORTANT.txt").exists())
        self.assertFalse(any("THAW" in p.read_text() for p in self.stick.rglob("*") if p.is_file()))

    def test_360_e_keeps_new_xell(self):
        self.b.cfg["x360_is_e"] = "1"
        self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})
        self.assertEqual(self.read("Apps/XeLL Launch/xell.bin"), "NEW")

    def test_refuses_a_stick_that_is_not_fat32(self):
        self._stick_fs = "ntfs3"
        with self.assertRaises(ValueError):
            self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})
        self.assertEqual(list(self.stick.iterdir()), [])

    def test_refuses_a_stick_with_a_flash_file(self):
        (self.stick / "updflash.bin").write_text("x")
        with self.assertRaises(ValueError):
            self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})

    def test_missing_piece_is_named(self):
        (self.dl / "xell-launch.zip").unlink()
        with self.assertRaises(ValueError):
            self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})
        self.assertTrue(any(line.startswith("[MISSING] XeLL Launch") for line in self.logs))

    def test_paths_cannot_leave_the_stick(self):
        make_zip(self.dl / "zz-evil.zip", {"../../outside": "x", "/abs": "y"})
        self.b.action_x360_badupdate_usb({"usb_confirmed": self._confirmed})
        self.assertFalse((Path(self.tmp.name).parent / "outside").exists())


if __name__ == "__main__":
    unittest.main()
