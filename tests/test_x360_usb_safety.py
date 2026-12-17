#!/usr/bin/env python3
"""Regression tests for x360_usb_safety.py: EFI System Partition blocking, internal-disk
blocking, symlink protection, Windows/WSL rules, and Bad Update archive layouts."""
from __future__ import annotations

import io
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

# Support running from tests/ inside the garlic-queue repo OR from the same folder as x360_usb_safety.py.
HERE = Path(__file__).resolve().parent
for cand in (HERE, HERE.parent / "console-oracle"):
    if (cand / "x360_usb_safety.py").is_file() and str(cand) not in sys.path:
        sys.path.insert(0, str(cand))

import x360_usb_safety as S


def said_yes(stick: Path) -> str:
    """The identity line a person would be shown for this (stand-in) stick, as if they had said yes to it."""
    usb, vol = S.validate_usb_stick(stick, volume_probe=lambda _p: fake_good_usb(stick))
    return S.device_identity(vol)


def make_zip(path: Path, files: dict[str, str | bytes]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def fake_good_usb(mount: Path) -> S.VolumeInfo:
    return S.VolumeInfo(
        fstype="vfat",
        mountpoint=str(mount.resolve()),
        device="/dev/sdb1",
        removable=True,
        usb_bus=True,
        parttype="ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",
        label="XBOX360",
    )


class UsbAndEfiSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.stick = self.root / "usb_stick"
        self.stick.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_accepts_clean_removable_fat32_usb(self):
        (self.stick / "System Volume Information").mkdir()
        (self.stick / "Xbox360").mkdir()
        usb, vol = S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))
        self.assertEqual(usb, self.stick.resolve())
        self.assertEqual(vol.fstype, "vfat")

    def test_refuses_gpt_efi_system_partition_uuid(self):
        def esp_probe(_p):
            v = fake_good_usb(self.stick)
            v.parttype = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
            return v
        with self.assertRaisesRegex(ValueError, "EFI System Partition"):
            S.validate_usb_stick(self.stick, volume_probe=esp_probe)

    def test_refuses_mbr_efi_partition_type_0xef(self):
        def mbr_esp(_p):
            v = fake_good_usb(self.stick)
            v.parttype = "0xEF"
            return v
        with self.assertRaisesRegex(ValueError, "EFI"):
            S.validate_usb_stick(self.stick, volume_probe=mbr_esp)

    def test_refuses_efi_directory_even_on_removable_fat32_usb(self):
        (self.stick / "EFI" / "BOOT").mkdir(parents=True)
        (self.stick / "EFI" / "BOOT" / "BOOTX64.EFI").write_bytes(b"MZ")
        with self.assertRaisesRegex(ValueError, "EFI"):
            S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))

    def test_refuses_top_level_efi_executable(self):
        (self.stick / "bootx64.efi").write_bytes(b"MZ")
        with self.assertRaisesRegex(ValueError, "EFI executable"):
            S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))

    def test_refuses_efi_volume_label(self):
        def esp_label(_p):
            v = fake_good_usb(self.stick)
            v.partlabel = "EFI System Partition"
            return v
        with self.assertRaisesRegex(ValueError, "EFI"):
            S.validate_usb_stick(self.stick, volume_probe=esp_label)

    def test_refuses_boot_efi_path_directly(self):
        reason = S._is_forbidden_system_path(Path("/boot/efi"))
        self.assertIsNotNone(reason)
        self.assertIn("system/boot path", reason)

    def test_refuses_mount_named_efi(self):
        efi_dir = self.root / "EFI"
        efi_dir.mkdir()
        with self.assertRaisesRegex(ValueError, "EFI System Partition"):
            S.validate_usb_stick(efi_dir, volume_probe=lambda _p: fake_good_usb(efi_dir))

    def test_refuses_internal_non_removable_nvme_fat32(self):
        def nvme_probe(_p):
            v = fake_good_usb(self.stick)
            v.device = "/dev/nvme0n1p1"
            v.removable = False
            v.usb_bus = False
            return v
        with self.assertRaisesRegex(ValueError, "nvme"):
            S.validate_usb_stick(self.stick, volume_probe=nvme_probe)

    def test_refuses_usb_enclosure_that_is_not_removable(self):
        # The rule is USB AND removable: an external SSD/HDD in a USB case (removable = no) is refused.
        def usb_ssd(_p):
            v = fake_good_usb(self.stick)
            v.removable = False
            v.usb_bus = True
            return v
        with self.assertRaisesRegex(ValueError, "USB hard drive"):
            S.validate_usb_stick(self.stick, volume_probe=usb_ssd)

    def test_refuses_removable_that_is_not_usb_and_unknowns(self):
        for rm, usb in ((True, False), (True, None), (None, True), (None, None)):
            def probe(_p, rm=rm, usb=usb):
                v = fake_good_usb(self.stick)
                v.removable, v.usb_bus = rm, usb
                return v
            with self.assertRaises(ValueError, msg=(rm, usb)):
                S.validate_usb_stick(self.stick, volume_probe=probe)

    def test_refuses_by_device_name_whatever_the_flags_say(self):
        for dev in ("/dev/nvme0n1p1", "/dev/mmcblk0p1", "/dev/loop0", "/dev/dm-0", "/dev/mapper/x", "/dev/md127",
                    "/dev/sr0", "/dev/zram0", "/dev/vda1", "tmpfs", "//server/share", ""):
            def probe(_p, dev=dev):
                v = fake_good_usb(self.stick)
                v.device = dev
                return v
            with self.assertRaises(ValueError, msg=dev):
                S.validate_usb_stick(self.stick, volume_probe=probe)
        self.assertIsNone(S.device_name_problem("/dev/sdb1"))
        self.assertIsNone(S.device_name_problem("E:"))

    def test_refuses_a_drive_that_also_holds_a_system_or_windows_volume(self):
        def probe(_p):
            v = fake_good_usb(self.stick)
            v.disk_hazard = "the same drive holds a Windows (NTFS) volume (/dev/sdb2)"
            return v
        with self.assertRaisesRegex(ValueError, "Windows"):
            S.validate_usb_stick(self.stick, volume_probe=probe)

    def test_yes_no_values_are_read_strictly(self):
        self.assertIs(S._flag("0"), False)
        self.assertIs(S._flag("1"), True)
        self.assertIs(S._flag(False), False)
        self.assertIs(S._flag(1), True)
        for unknown in (None, "", "yes?", 2, "maybe"):
            self.assertIsNone(S._flag(unknown))
        self.assertIs(S._both(True, False), False)
        self.assertIs(S._both(None, True), True)
        self.assertIsNone(S._both(None, None))

    def test_no_write_without_a_check_and_a_yes_for_this_exact_drive(self):
        with self.assertRaisesRegex(ValueError, "not been checked"):
            S.safe_write_bytes(self.stick, "a.bin", b"1")
        shown = said_yes(self.stick)
        with self.assertRaisesRegex(ValueError, "confirmation"):
            S.safe_write_bytes(self.stick, "a.bin", b"1")
        with self.assertRaisesRegex(ValueError, "confirmation"):
            S.confirm_writes(self.stick, shown.replace("sdb1", "sdc1"))
        S.confirm_writes(self.stick, shown)
        S.safe_write_bytes(self.stick, "a.bin", b"1")
        self.assertEqual((self.stick / "a.bin").read_bytes(), b"1")
        S.end_writes(self.stick)
        with self.assertRaisesRegex(ValueError, "not been checked"):
            S.safe_write_bytes(self.stick, "b.bin", b"1")
        self.assertFalse((self.stick / "b.bin").exists())

    def test_each_write_checks_the_drive_again(self):
        state = {"device": "/dev/sdb1", "removable": True}

        def probe(_p):
            v = fake_good_usb(self.stick)
            v.device, v.removable = state["device"], state["removable"]
            return v
        usb, vol = S.validate_usb_stick(self.stick, volume_probe=probe)
        S.confirm_writes(usb, S.device_identity(vol))
        S.safe_write_bytes(usb, "one.bin", b"1")
        state["device"] = "/dev/sdc1"  # another stick appeared at the same folder
        with self.assertRaisesRegex(ValueError, "changed"):
            S.safe_write_bytes(usb, "two.bin", b"2")
        self.assertFalse((self.stick / "two.bin").exists())
        with self.assertRaisesRegex(ValueError, "not been checked"):  # and the old yes is gone
            S.safe_write_bytes(usb, "three.bin", b"3")

    def test_a_yes_runs_out(self):
        shown = said_yes(self.stick)
        S.confirm_writes(self.stick, shown)
        S._TICKETS[str(self.stick.resolve())].confirmed_at -= S.CONFIRM_SECONDS + 5
        with self.assertRaisesRegex(ValueError, "confirmation"):
            S.safe_write_bytes(self.stick, "late.bin", b"1")

    def test_a_custom_probe_is_refused_once_writing_is_enabled(self):
        # The test door (volume_probe=) must close when the gate is on, so only the real probe decides a real drive.
        keep = (S.USB_WRITES_CLEARED, S._TEST_PROBE_OK)
        S.USB_WRITES_CLEARED, S._TEST_PROBE_OK = True, False
        try:
            with self.assertRaisesRegex(ValueError, "custom volume probe"):
                S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))
        finally:
            S.USB_WRITES_CLEARED, S._TEST_PROBE_OK = keep

    def test_open_fd_is_checked_against_the_confirmed_device(self):
        # Fix 2: even if the re-check passed, the actual open must land on the confirmed device.
        usb, vol = S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))
        S.confirm_writes(usb, S.device_identity(vol))
        real_fstat = S.os.fstat

        class Res:
            st_dev = 999999

        S.os.fstat = lambda fd: Res()
        try:
            with self.assertRaisesRegex(ValueError, "at the moment of writing"):
                S.safe_write_bytes(usb, "x.bin", b"1")
        finally:
            S.os.fstat = real_fstat
        self.assertFalse((self.stick / "x.bin").exists())

    def test_the_command_line_writes_nothing_without_a_person(self):
        elf = self.root / "x.elf32"
        elf.write_bytes(b"\x7fELF" + b"0" * 64)
        keep = S.usb_volume_info
        S.usb_volume_info = lambda _p: fake_good_usb(self.stick)
        try:
            self.assertEqual(S.main(["deploy", "--usb", str(self.stick), "--elf", str(elf)]), 1)
        finally:
            S.usb_volume_info = keep
        self.assertEqual(list(self.stick.iterdir()), [])

    def test_refuses_unknown_volume_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "could not verify"):
            S.validate_usb_stick(self.stick, volume_probe=lambda _p: S.VolumeInfo())

    def test_refuses_subfolder_inside_mountpoint(self):
        sub = self.stick / "subdir"
        sub.mkdir()
        with self.assertRaisesRegex(ValueError, r"top \(root\) folder"):
            S.validate_usb_stick(sub, volume_probe=lambda _p: fake_good_usb(self.stick))

    def test_refuses_readonly_mount(self):
        def ro_probe(_p):
            v = fake_good_usb(self.stick)
            v.readonly = True
            return v
        with self.assertRaisesRegex(ValueError, "read-only"):
            S.validate_usb_stick(self.stick, volume_probe=ro_probe)

    def test_refuses_non_fat32_filesystem(self):
        def exfat_probe(_p):
            v = fake_good_usb(self.stick)
            v.fstype = "exfat"
            return v
        with self.assertRaisesRegex(ValueError, "not FAT32"):
            S.validate_usb_stick(self.stick, volume_probe=exfat_probe)

    def test_refuses_windows_boot_markers(self):
        (self.stick / "bootmgr").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "Boot Manager"):
            S.validate_usb_stick(self.stick, volume_probe=lambda _p: fake_good_usb(self.stick))

    def test_refuses_xell_flash_files(self):
        (self.stick / "UPDFLASH.BIN").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "NAND"):
            S.validate_usb_stick(self.stick, check_xell=True, volume_probe=lambda _p: fake_good_usb(self.stick))
        usb, _ = S.validate_usb_stick(self.stick, check_xell=False, volume_probe=lambda _p: fake_good_usb(self.stick))
        self.assertEqual(usb, self.stick.resolve())

    def test_refuses_symlink_target_and_symlink_subdirs(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.root / "usb_link"
        link.symlink_to(self.stick)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            S.validate_usb_stick(link, volume_probe=lambda _p: fake_good_usb(self.stick))

        (self.stick / "Apps").symlink_to(outside)
        S.confirm_writes(self.stick, said_yes(self.stick))
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            S.safe_write_bytes(self.stick, "Apps/XeLL Launch/xell.bin", b"data")

    def test_refuses_wsl_c_drive_path(self):
        self.assertIsNotNone(S._is_forbidden_system_path(Path("/mnt/c")))
        self.assertIsNotNone(S._is_forbidden_system_path(Path("/mnt/c/Users")))
        self.assertIsNone(S._is_forbidden_system_path(Path("/mnt/e")))


class BadUpdateBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dl = self.root / "badupdate"
        self.stick = self.root / "usb"
        self.dl.mkdir()
        self.stick.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _populate_tricky_downloads(self):
        make_zip(self.dl / "Xbox360BadUpdate-v1.2.zip", {
            "Xbox360BadUpdate/Rock Band Blitz/USB/BadUpdatePayload/default.xex": "BU_ORIG",
            "Xbox360BadUpdate/Rock Band Blitz/USB/BadUpdatePayload/stage.bin": "STAGE",
            "Xbox360BadUpdate/Rock Band Blitz/USB/Content/0000000000000000/5841122D/00000001/save": "SAVE",
            "Xbox360BadUpdate/Tony Hawk/BadUpdatePayload/default.xex": "THAW",
        })
        make_zip(self.dl / "XeUnshackle-v1.0.zip", {
            "README.txt": "do not copy",
            "XeUnshackle/USB/BadUpdatePayload/default.xex": "XEU_WIN",
            "XeUnshackle/USB/launch.ini": "[Paths]\nDefault = Hdd:\\old.xex\n",
        })
        make_zip(self.dl / "rbblitz-trial.zip", {
            "5841122D/00080000/DEMOFILE": "DEMO_DATA",
        })
        make_zip(self.dl / "xell-launch.zip", {
            "XeLL Launch/Default.XEX": "XELL_XEX",
            "XeLL Launch/xell.bin": "XELL_WINCHESTER",
            "XeLL Launch/assets/icon.png": "PNG",
        })
        with tarfile.open(self.dl / "XeLL_Reloaded-2stages-v0.993.tar.gz", "w:gz") as tf:
            info = tarfile.TarInfo("XeLL_Reloaded-2stages-v0.993/xell-2f.bin")
            info.size = 7
            tf.addfile(info, io.BytesIO(b"XELL_2F"))
        make_zip(self.dl / "zz-evil.zip", {"../../escape.txt": "NO", "/etc/passwd": "NO"})

    def test_handles_nested_and_uppercase_layouts_and_crlf(self):
        self._populate_tricky_downloads()
        logs: list[str] = []
        S.build_badupdate_stick(
            self.stick,
            self.dl,
            is_360_e=False,
            log=logs.append,
            volume_probe=lambda _p: fake_good_usb(self.stick),
            confirmed_identity=said_yes(self.stick),
        )
        self.assertEqual((self.stick / "BadUpdatePayload/default.xex").read_text(), "XEU_WIN")
        self.assertEqual((self.stick / "BadUpdatePayload/stage.bin").read_text(), "STAGE")
        self.assertEqual((self.stick / "Content/0000000000000000/5841122D/00000001/save").read_text(), "SAVE")
        self.assertEqual((self.stick / "Content/0000000000000000/5841122D/00080000/DEMOFILE").read_text(), "DEMO_DATA")
        self.assertEqual((self.stick / "Apps/XeLL Launch/xell.bin").read_text(), "XELL_2F")
        self.assertEqual((self.stick / "Apps/XeLL Launch/assets/icon.png").read_text(), "PNG")
        ini_bytes = (self.stick / "launch.ini").read_bytes()
        self.assertIn(b"Default = Usb:\\Apps\\XeLL Launch\\Default.XEX\r\n", ini_bytes)
        self.assertFalse((self.stick / "README.txt").exists())
        self.assertFalse((self.root / "escape.txt").exists())

    def test_360_e_keeps_winchester_xell_and_dry_run_writes_nothing(self):
        self._populate_tricky_downloads()
        logs: list[str] = []
        S.build_badupdate_stick(
            self.stick,
            self.dl,
            is_360_e=True,
            dry_run=True,
            log=logs.append,
            volume_probe=lambda _p: fake_good_usb(self.stick),
        )
        self.assertEqual(list(self.stick.iterdir()), [])
        self.assertTrue(any("[DRY RUN]" in line for line in logs))

        S.build_badupdate_stick(
            self.stick,
            self.dl,
            is_360_e=True,
            dry_run=False,
            log=logs.append,
            volume_probe=lambda _p: fake_good_usb(self.stick),
            confirmed_identity=said_yes(self.stick),
        )
        self.assertEqual((self.stick / "Apps/XeLL Launch/xell.bin").read_text(), "XELL_WINCHESTER")

    def test_warns_on_unsupported_7z_archive(self):
        (self.dl / "XeUnshackle.7z").write_bytes(b"7z\xbc\xaf\x27\x1c")
        logs: list[str] = []
        with self.assertRaises(ValueError):
            S.build_badupdate_stick(
                self.stick,
                self.dl,
                log=logs.append,
                volume_probe=lambda _p: fake_good_usb(self.stick),
                confirmed_identity=said_yes(self.stick),
            )
        self.assertTrue(any("Skipped XeUnshackle.7z" in line for line in logs))



def setUpModule():
    # These tests run the guarded write code against temporary folders only. Everywhere else the gate stays off.
    S.USB_WRITES_CLEARED = True
    S._TEST_PROBE_OK = True


def tearDownModule():
    S.USB_WRITES_CLEARED = False
    S._TEST_PROBE_OK = False


if __name__ == "__main__":
    unittest.main()
