#!/usr/bin/env python3
"""Safe USB stick validation and Xbox 360 Bad Update stick builder (MIT).

Prevents writing to EFI System Partitions (ESP), internal/OS disks, system
folders, non-FAT32 partitions, or symlinks. Standard library only (Python 3.11+).

Can be imported by console-oracle/ps3_oracle_core.py and garlic_queue/consoles_tab.py,
or run directly from a terminal:

    python3 x360_usb_safety.py check /media/<you>/USB360
    python3 x360_usb_safety.py badupdate --usb /media/<you>/USB360 --downloads console-oracle/x360/badupdate --dry-run
    python3 x360_usb_safety.py badupdate --usb /media/<you>/USB360 --downloads console-oracle/x360/badupdate
    python3 x360_usb_safety.py deploy --usb /media/<you>/USB360 --elf console-oracle/x360/xenon_oracle.elf32
    python3 x360_usb_safety.py ps3-pkg --usb /media/<you>/USB360 --pkg console-oracle/ps3-math-node.pkg
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

# Files XeLL Reloaded boots before xenon.elf; the first two re-flash NAND.
XELL_FIRST = ("updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux")

# Rock Band Blitz demo title path on Xbox 360 FAT32 storage.
RBB_TITLE_ID = "5841122D"
RBB_TITLE_DIR = ("Content", "0000000000000000", RBB_TITLE_ID)
RBB_DEMO_SUBTYPES = {"00080000", "000D0000"}

# GPT / MBR partition types that must NEVER be written to.
FORBIDDEN_PARTTYPES = {
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b": "EFI System Partition (ESP)",
    "e3c9e316-0b5c-4db8-817d-f92df00215ae": "Microsoft Reserved Partition (MSR)",
    "de94bba4-06d1-4d40-a16a-bfd50179d6ac": "Windows Recovery Environment",
    "bc13c2ff-59e6-4262-a352-b275fd6f7172": "Linux Extended Boot Loader (XBOOTLDR)",
    "21686148-6449-6e6f-744e-656564454649": "BIOS Boot Partition",
    "426f6f74-0000-11aa-aa11-00306543ecac": "Apple Boot Partition",
    "0xef": "MBR EFI System Partition (0xEF)",
    "ef": "MBR EFI System Partition (0xEF)",
    "0x27": "Windows Recovery Partition (0x27)",
}

FORBIDDEN_LABELS = {
    "efi",
    "esp",
    "efi system partition",
    "efi system",
    "system reserved",
    "recovery",
    "winre",
    "winre_drv",
}

# Top-level entries that identify an EFI partition, OS disk, or bootable OS installer.
# Normal Xbox 360 / PS3 stick entries (Content, BadUpdatePayload, Apps, $SystemUpdate,
# Xbox360, PS3, launch.ini, xenon.elf, System Volume Information) are intentionally NOT listed.
EFI_AND_OS_ROOT_MARKERS = {
    "efi": "an EFI/ boot directory (EFI System Partition or bootable OS drive)",
    "startup.nsh": "an EFI shell startup script (startup.nsh)",
    "bootmgr": "Windows Boot Manager (bootmgr)",
    "bootnxt": "Windows Boot Manager (BOOTNXT)",
    "ntldr": "Windows bootloader (NTLDR)",
    "boot.ini": "Windows boot configuration (boot.ini)",
    "grldr": "GRUB4DOS bootloader (grldr)",
    "grub": "a GRUB bootloader folder",
    "vmlinuz": "a Linux kernel (vmlinuz)",
    "initrd.img": "a Linux initrd image",
    "windows": "a Windows OS folder",
    "program files": "a Windows Program Files folder",
    "program files (x86)": "a Windows Program Files folder",
    "users": "a Windows/macOS Users folder",
    "hiberfil.sys": "a Windows hibernation file",
    "pagefile.sys": "a Windows paging file",
    "swapfile.sys": "a Windows swap file",
    "etc": "a Unix /etc system folder",
    "usr": "a Unix /usr system folder",
    "var": "a Unix /var system folder",
    "sbin": "a Unix /sbin system folder",
    "bin": "a Unix /bin system folder",
    "lib": "a Unix /lib system folder",
    "mach_kernel": "a macOS kernel",
    "applications": "a macOS Applications folder",
    "library": "a macOS Library folder",
}

FORBIDDEN_POSIX_PREFIXES = (
    "/boot",
    "/efi",
    "/sys",
    "/proc",
    "/dev",
    "/etc",
    "/usr",
    "/var",
    "/lib",
    "/lib64",
    "/bin",
    "/sbin",
    "/opt",
    "/root",
    "/snap",
    "/run/initramfs",
    "/system",
    "/library",
    "/applications",
    "/private",
)

FAT32_FS_NAMES = {"vfat", "msdos", "fat", "fat32"}
UNSUPPORTED_ARCHIVE_EXTS = (".7z", ".rar", ".xz", ".bz2", ".zst", ".iso", ".img")
WIN_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
FAT_BAD_CHARS = set('<>:"|?*\x00')


# --- USB write gate -------------------------------------------------------------------------------------------
# Writing to a USB stick or any user-picked drive folder is switched off until the drive-safety code has passed
# an independent review (2026-12-14 review: FAILED). Dry runs and checks still work. Do not flip this by hand.
USB_WRITES_CLEARED = False
USB_OFF_MESSAGE = ("Writing to USB sticks and drive folders is switched off in this version until its drive-safety "
                   "check has passed an independent review. Nothing was written.")


# Tests inject a fake drive through volume_probe=. That door is refused in production once writing is on; a test
# flips this flag for its own in-memory run. Production never sets it.
_TEST_PROBE_OK = False


# Windows has its own switch: its drive checks need a review on a real Windows PC first.
WINDOWS_WRITES_CLEARED = False

# Oracle stick writes require both USB_WRITES_CLEARED and ORACLE_STICK_CLEARED.
ORACLE_STICK_CLEARED = False
ORACLE_STICK_NAMES = ("xenon.elf", "Apps/Garlic 360 Oracle/default.xex", "Apps/Garlic 360 Oracle/xell.bin")


def require_usb_writes_cleared() -> None:
    if not USB_WRITES_CLEARED or (os.name == "nt" and not WINDOWS_WRITES_CLEARED):
        raise PermissionError(USB_OFF_MESSAGE)


def write_oracle_file(usb_root: Path, rel: str, data: bytes) -> Path:
    """Write a 360 oracle file to the stick only when both USB_WRITES_CLEARED and ORACLE_STICK_CLEARED are on."""
    if not (USB_WRITES_CLEARED and ORACLE_STICK_CLEARED):
        raise PermissionError(USB_OFF_MESSAGE)
    return safe_write_bytes(usb_root, rel, data)
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class VolumeInfo:
    """Read-only description of the mounted filesystem holding a target path."""

    fstype: str = ""
    mountpoint: str = ""
    device: str = ""
    removable: bool | None = None
    usb_bus: bool | None = None
    parttype: str = ""
    partlabel: str = ""
    label: str = ""
    readonly: bool = False
    is_system: bool = False
    is_boot: bool = False
    wsl_drive: str = ""
    probe_note: str = ""
    identity: str = ""  # model, size, serial and bus of the whole drive, for the person to confirm
    disk_hazard: str = ""  # why the whole drive must not be written to (holds a system, boot or Windows volume)


# Device names are refused first, whatever the removable / USB flags say. On Linux a USB stick is a SCSI disk
# (/dev/sdX); everything else is refused by name: NVMe, SD/eMMC readers, loop, device-mapper, RAID, optical, RAM.
DENIED_DEVICE_PREFIXES = ("nvme", "mmcblk", "loop", "dm-", "md", "sr", "zram", "nbd", "ram", "fd", "vd", "xvd",
                          "hd", "mtd", "pmem", "zd", "ubd", "rbd", "bcache")
_LINUX_USB_DISK_NAME = re.compile(r"sd[a-z]{1,3}\d{0,3}")
_WINDOWS_DRIVE = re.compile(r"[A-Za-z]:")


def device_name_problem(device: str) -> str | None:
    """Why a device must be refused by its name alone, or None. Checked before anything else about the drive."""
    dev = str(device or "").strip()
    if not dev:
        return "the device behind this folder could not be identified"
    if _WINDOWS_DRIVE.fullmatch(dev):
        return None  # a Windows drive letter: its bus and type are proven separately, and both are required
    if not dev.startswith("/dev/"):
        return f"{dev} is not a drive (a network, virtual or stacked filesystem)"
    if dev.startswith("/dev/mapper/") or dev.startswith("/dev/disk/") or dev.count("/") != 2:
        return f"{dev} is a mapped or indirect device, not a plain USB stick"
    name = dev[len("/dev/"):].lower()
    for prefix in DENIED_DEVICE_PREFIXES:
        if name.startswith(prefix):
            return f"{dev} is an internal, virtual or card-reader device ({prefix}), never a USB stick"
    if not _LINUX_USB_DISK_NAME.fullmatch(name):
        return f"{dev} is not a USB stick device name (only /dev/sdX is accepted)"
    return None


def _flag(value) -> bool | None:
    """A yes/no from lsblk or sysfs, read strictly: older lsblk prints "0" and "1" as text, and bool("0") is True."""
    if value is True or value is False:
        return value
    if isinstance(value, int):
        return value == 1 if value in (0, 1) else None
    text = str(value).strip().lower() if value is not None else ""
    if text in ("1", "true"):
        return True
    if text in ("0", "false"):
        return False
    return None


def _both(a: bool | None, b: bool | None) -> bool | None:
    """Two sources for one fact: False if either says no, True only if one says yes and none says no."""
    if a is False or b is False:
        return False
    if a is True or b is True:
        return True
    return None


def _unescape_proc_mount(text: str) -> str:
    """Decode octal escapes used in /proc/mounts (\040, \011, \012, \134)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def _normalize_parttype(raw: str) -> str:
    return (raw or "").strip().strip("{}").lower()


def _base_block_device(dev_name: str) -> str:
    """Map a Linux partition kernel name (sdb1, nvme0n1p1, mmcblk0p1) to its parent disk."""
    m = re.fullmatch(r"(nvme\d+n\d+|mmcblk\d+|loop\d+)p\d+", dev_name)
    if m:
        return m.group(1)
    m = re.fullmatch(r"([a-z]+)\d+", dev_name)
    if m:
        return m.group(1)
    return dev_name


def _probe_linux_lsblk(device: str) -> dict:
    """Best-effort read-only lsblk query for partition type, transport, and removability."""
    try:
        proc = subprocess.run(
            [
                "lsblk", "-J", "-n", "-p",
                "-o", "NAME,PKNAME,TYPE,TRAN,RM,HOTPLUG,FSTYPE,PARTTYPE,PARTLABEL,LABEL,RO",
                device,
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        data = json.loads(proc.stdout)
        devs = data.get("blockdevices") or []
        if not devs:
            return {}
        info = dict(devs[0])
        pk = info.get("pkname")
        if pk and (not info.get("tran") or info.get("rm") is None):
            pk_path = pk if str(pk).startswith("/dev/") else f"/dev/{pk}"
            p2 = subprocess.run(
                ["lsblk", "-J", "-n", "-d", "-o", "TRAN,RM,HOTPLUG", pk_path],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if p2.returncode == 0 and p2.stdout.strip():
                pdevs = json.loads(p2.stdout).get("blockdevices") or []
                if pdevs:
                    if not info.get("tran"):
                        info["tran"] = pdevs[0].get("tran")
                    if info.get("rm") is None:
                        info["rm"] = pdevs[0].get("rm")
                    if info.get("hotplug") is None:
                        info["hotplug"] = pdevs[0].get("hotplug")
        return info
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


_HAZARD_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/usr", "/var", "/home", "[SWAP]")
_HAZARD_FSTYPES = {"ntfs": "a Windows (NTFS) volume", "ntfs3": "a Windows (NTFS) volume", "swap": "swap space",
                   "bitlocker": "a BitLocker volume", "crypto_luks": "an encrypted system volume",
                   "lvm2_member": "an LVM volume", "linux_raid_member": "a RAID member", "zfs_member": "a ZFS volume",
                   "btrfs": "a Linux system volume", "ext4": "a Linux volume", "ext3": "a Linux volume",
                   "ext2": "a Linux volume", "xfs": "a Linux volume", "apfs": "a macOS volume",
                   "hfsplus": "a macOS volume"}


def _mount_lines() -> list[tuple[str, str, str]]:
    """(device, mount point, filesystem) of every mounted filesystem, from the mount table's text alone."""
    with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
        rows = [line.split() for line in f]
    return [(_unescape_proc_mount(r[0]), _unescape_proc_mount(r[1]), r[2]) for r in rows if len(r) >= 4]


def mount_text_problem(typed: str) -> str | None:
    """Linux: why `typed` can't be a USB stick, judged from the mount table's text alone, or None. Nothing about the
    path or its drive is looked up, so a wrong path (an internal drive, a boot partition) is never even touched."""
    want = typed.rstrip("/") or "/"
    try:
        here = [(d, f) for d, m, f in _mount_lines() if m == want]
    except OSError as e:
        return f"the list of mounted drives can't be read ({e})"
    if not here:
        return "that is not the top folder of a mounted USB stick"
    if len(here) > 1:
        return "more than one filesystem is mounted on that folder"
    device, fs = here[0]
    problem = device_name_problem(device)
    if problem:
        return problem
    if fs.lower() not in FAT32_FS_NAMES:
        return f"it is {fs}, not FAT32"
    return None


def list_usb_sticks() -> list[tuple[str, str]]:
    """[(top folder, identity line)] of the USB sticks that pass every check. Read-only. Linux only for now: on
    Windows it is empty (see WINDOWS_WRITES_CLEARED)."""
    if os.name == "nt":
        return []
    out = []
    try:
        points = [m for _d, m, _f in _mount_lines()]
    except OSError:
        return []
    for point in points:
        if mount_text_problem(point) is not None:
            continue
        vol = usb_volume_info(Path(point))
        try:
            _check_volume(Path(point), vol)
        except ValueError:
            continue
        out.append((point, device_identity(vol)))
    return out


def _probe_linux_whole_disk(disk: str) -> tuple[str, str]:
    """(identity, hazard) for the whole drive that holds the stick's partition. Read-only. A drive that cannot be
    described, or that also holds a system, boot, swap or Windows volume, gets a hazard and is refused."""
    path = disk if disk.startswith("/dev/") else f"/dev/{disk}"
    try:
        proc = subprocess.run(
            ["lsblk", "-J", "-p", "-b", "-o", "NAME,TYPE,TRAN,MODEL,SERIAL,SIZE,FSTYPE,PARTTYPE,MOUNTPOINT", path],
            capture_output=True, text=True, timeout=3,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return "", "the whole drive could not be inspected (lsblk gave no answer)"
        devs = json.loads(proc.stdout).get("blockdevices") or []
    except (OSError, ValueError, subprocess.SubprocessError):
        return "", "the whole drive could not be inspected (lsblk is missing or failed)"
    if not devs:
        return "", "the whole drive could not be inspected"
    top = devs[0]
    try:
        gib = int(top.get("size") or 0) / (1024 ** 3)
    except (TypeError, ValueError):
        gib = 0.0
    identity = (f"{str(top.get('model') or 'unknown model').strip()}, {gib:.1f} GB, "
                f"serial {str(top.get('serial') or 'unknown').strip()}, bus {str(top.get('tran') or 'unknown').strip()}")
    stack = list(top.get("children") or []) + [top]
    while stack:
        node = stack.pop()
        stack.extend(node.get("children") or [])
        pt = _normalize_parttype(str(node.get("parttype") or ""))
        if pt in FORBIDDEN_PARTTYPES:
            return identity, f"the same drive holds a {FORBIDDEN_PARTTYPES[pt]} ({node.get('name')})"
        mnt = str(node.get("mountpoint") or "").strip()
        if mnt in _HAZARD_MOUNTS:
            return identity, f"the same drive holds a system volume mounted at {mnt} ({node.get('name')})"
        fs = str(node.get("fstype") or "").strip().lower()
        if fs in _HAZARD_FSTYPES:
            return identity, f"the same drive holds {_HAZARD_FSTYPES[fs]} ({node.get('name')})"
    return identity, ""


def _probe_linux_sysfs(device: str) -> tuple[bool | None, bool | None, str]:
    """Read /sys/block and /dev/disk/by-parttypeuuid for removability, USB bus, and GPT type."""
    try:
        real_dev = Path(device).resolve()
    except OSError:
        return None, None, ""
    if not str(real_dev).startswith("/dev/"):
        return None, None, ""
    part_name = real_dev.name
    disk_name = _base_block_device(part_name)
    removable: bool | None = None
    usb_bus: bool | None = None
    parttype = ""

    rm_file = Path(f"/sys/block/{disk_name}/removable")
    if rm_file.is_file():
        try:
            removable = rm_file.read_text(encoding="utf-8").strip() == "1"
        except OSError:
            pass

    sys_block = Path(f"/sys/block/{disk_name}")
    if sys_block.exists():
        try:
            sys_real = str(sys_block.resolve()).lower()
            usb_bus = "/usb" in sys_real
        except OSError:
            pass

    by_pt = Path("/dev/disk/by-parttypeuuid")
    if by_pt.is_dir():
        try:
            for link in by_pt.iterdir():
                try:
                    if link.resolve() == real_dev:
                        parttype = link.name.split(".", 1)[0].lower()
                        break
                except OSError:
                    continue
        except OSError:
            pass

    return removable, usb_bus, parttype


def _probe_windows_powershell(drive_letter: str) -> VolumeInfo | None:
    """Query Windows Get-Volume / Get-Partition / Get-Disk (read-only) from Windows or WSL 2."""
    letter = drive_letter.rstrip(":\\/").upper()
    if len(letter) != 1 or not letter.isalpha():
        return None
    ps_exe = "powershell.exe"
    script = (
        f"$d='{letter}';"
        "$v=Get-Volume -DriveLetter $d -ErrorAction SilentlyContinue;"
        "$p=Get-Partition -DriveLetter $d -ErrorAction SilentlyContinue;"
        "$k=if($p){Get-Disk -Number $p.DiskNumber -ErrorAction SilentlyContinue};"
        "[pscustomobject]@{"
        "fs=if($v){[string]$v.FileSystem}else{''};"
        "label=if($v){[string]$v.FileSystemLabel}else{''};"
        "driveType=if($v){[string]$v.DriveType}else{''};"
        "gptType=if($p){[string]$p.GptType}else{''};"
        "mbrType=if($p){[string]$p.MbrType}else{''};"
        "isSystem=if($p){[bool]$p.IsSystem}else{$false};"
        "isBoot=if($p){[bool]$p.IsBoot}else{$false};"
        "isReadOnly=if($p){[bool]$p.IsReadOnly}else{$false};"
        "busType=if($k){[string]$k.BusType}else{''};"
        "model=if($k){[string]$k.FriendlyName}else{''};"
        "serial=if($k){[string]$k.SerialNumber}else{''};"
        "size=if($k){[string]$k.Size}else{''};"
        "diskSystem=if($k){[bool]$k.IsSystem}else{$false};"
        "diskBoot=if($k){[bool]$k.IsBoot}else{$false};"
        # Every other partition on the SAME disk: an EFI/recovery/MSR GPT type, or a known OS/Windows filesystem,
        # on any of them means the whole drive is off-limits (same rule as the Linux whole-disk scan).
        "siblings=if($k){(Get-Partition -DiskNumber $k.Number -ErrorAction SilentlyContinue | ForEach-Object {"
        "  $g=[string]$_.GptType; $sv='';"
        "  try{$vv=Get-Volume -Partition $_ -ErrorAction SilentlyContinue; if($vv){$sv=[string]$vv.FileSystem}}catch{};"
        "  ($g + '|' + $sv) }) -join ';'}else{''};"
        "known=[bool]($v -and $p -and $k);"
        "} | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=6,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

    fs = (data.get("fs") or "").strip().lower()
    bus = (data.get("busType") or "").strip().lower()
    dtype = (data.get("driveType") or "").strip().lower()
    gpt = _normalize_parttype(data.get("gptType") or "")
    mbr = str(data.get("mbrType") or "").strip()
    if not gpt and mbr.isdigit():
        mbr_num = int(mbr)
        if mbr_num:
            gpt = f"0x{mbr_num:02x}"
    try:
        gib = int(str(data.get("size") or "0")) / (1024 ** 3)
    except ValueError:
        gib = 0.0
    known = data.get("known") is True
    hazard = ""
    if data.get("diskSystem") is True or data.get("diskBoot") is True:
        hazard = "the same drive holds a Windows system or boot volume"
    if not hazard:
        for entry in str(data.get("siblings") or "").split(";"):
            gpt, _, sib_fs = entry.partition("|")
            if _normalize_parttype(gpt) in FORBIDDEN_PARTTYPES:
                hazard = f"the same drive holds a {FORBIDDEN_PARTTYPES[_normalize_parttype(gpt)]}"
                break
            if sib_fs.strip().lower() in ("ntfs", "refs"):
                hazard = "the same drive holds a Windows (NTFS/ReFS) volume"
                break
    return VolumeInfo(
        identity=(f"{str(data.get('model') or 'unknown model').strip()}, {gib:.1f} GB, "
                  f"serial {str(data.get('serial') or 'unknown').strip()}, bus {bus or 'unknown'}"),
        disk_hazard=hazard,
        fstype=fs,
        mountpoint=f"{letter}:\\",
        device=f"{letter}:",
        # Unknown stays unknown (and is refused): only a described volume, partition and disk can say yes.
        removable=(dtype == "removable") if known and dtype else None,
        usb_bus=(bus == "usb") if known and bus else None,
        parttype=gpt,
        label=(data.get("label") or "").strip(),
        readonly=data.get("isReadOnly") is not False,
        is_system=data.get("isSystem") is not False,
        is_boot=data.get("isBoot") is not False,
        wsl_drive=letter,
    )


def _probe_windows_native(path: Path) -> VolumeInfo:
    """Inspect a Windows path using Win32 APIs plus Get-Partition for EFI/bus checks."""
    resolved = path.resolve()
    anchor = str(Path(resolved.anchor).resolve())
    letter = anchor[0].upper() if len(anchor) >= 2 and anchor[1] == ":" else ""
    info = VolumeInfo(mountpoint=anchor, device=f"{letter}:" if letter else "")

    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        dtype = kernel32.GetDriveTypeW(anchor)
        info.removable = (dtype == 2)
        fs_buf = ctypes.create_unicode_buffer(64)
        vol_buf = ctypes.create_unicode_buffer(260)
        if kernel32.GetVolumeInformationW(anchor, vol_buf, 260, None, None, None, fs_buf, 64):
            info.fstype = fs_buf.value.strip().lower()
            info.label = vol_buf.value.strip()
    except Exception:
        pass

    ps = _probe_windows_powershell(letter) if letter else None
    if ps is not None:
        if ps.fstype:
            info.fstype = ps.fstype
        if ps.label and not info.label:
            info.label = ps.label
        info.usb_bus = ps.usb_bus
        info.removable = _both(info.removable, ps.removable)
        info.identity = ps.identity
        info.disk_hazard = ps.disk_hazard
        info.parttype = ps.parttype
        info.is_system = ps.is_system
        info.is_boot = ps.is_boot
        info.readonly = ps.readonly
    return info


def usb_volume_info(path: Path) -> VolumeInfo:
    """Inspect the mounted volume holding `path` (read-only). Never modifies anything."""
    if os.name == "nt":
        return _probe_windows_native(path)

    target = str(path.resolve())
    best_mnt, best_dev, best_fs, best_opts = "", "", "", ""
    try:
        with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 4:
                    continue
                dev = _unescape_proc_mount(parts[0])
                mnt = _unescape_proc_mount(parts[1])
                fs = parts[2]
                opts = parts[3]
                if target == mnt or target.startswith(mnt.rstrip("/") + "/"):
                    # ">=": of two filesystems mounted on the same folder, the later line is the one on top
                    # (the one a write would really reach).
                    if len(mnt) >= len(best_mnt):
                        best_mnt, best_dev, best_fs, best_opts = mnt, dev, fs, opts
    except OSError as e:
        return VolumeInfo(probe_note=f"cannot read /proc/mounts: {e}")

    if not best_mnt:
        return VolumeInfo(probe_note="no matching mount entry found")

    readonly = "ro" in best_opts.split(",")
    info = VolumeInfo(
        fstype=best_fs.lower(),
        mountpoint=best_mnt,
        device=best_dev,
        readonly=readonly,
    )

    if info.fstype in ("9p", "drvfs"):
        m = re.fullmatch(r"/mnt/([a-zA-Z])", best_mnt)
        if m:
            letter = m.group(1).upper()
            info.wsl_drive = letter
            ps = _probe_windows_powershell(letter)
            info.device = f"{letter}:"
            if ps is not None:
                info.fstype = ps.fstype
                info.identity = ps.identity
                info.disk_hazard = ps.disk_hazard
                info.removable = ps.removable
                info.usb_bus = ps.usb_bus
                info.parttype = ps.parttype
                info.label = ps.label
                info.is_system = ps.is_system
                info.is_boot = ps.is_boot
                info.readonly = info.readonly or ps.readonly
            else:
                info.probe_note = (
                    f"WSL mount /mnt/{letter.lower()} could not be verified through Windows PowerShell"
                )
        return info

    if best_dev.startswith("/dev/"):
        # Proof that the mount table and the folder agree: the folder must live on exactly this device. Text
        # matching alone can be fooled by stacked, bind or remounted filesystems.
        try:
            same = os.stat(best_dev).st_rdev == os.stat(target).st_dev
        except OSError as e:
            return VolumeInfo(device=best_dev, probe_note=f"cannot confirm the device behind this folder: {e}")
        if not same:
            return VolumeInfo(device=best_dev, probe_note="the mount table and the folder disagree about which "
                                                          "device this is (another filesystem is mounted here)")
        rm, usb_bus, pt = _probe_linux_sysfs(best_dev)
        lb = _probe_linux_lsblk(best_dev)
        if lb:
            rm = _both(rm, _flag(lb.get("rm")))
            tran = str(lb.get("tran") or "").strip().lower()
            if tran:
                usb_bus = _both(usb_bus, tran == "usb")
            if lb.get("parttype"):
                pt = _normalize_parttype(str(lb["parttype"]))
            info.partlabel = str(lb.get("partlabel") or "").strip()
            info.label = str(lb.get("label") or "").strip()
            if _flag(lb.get("ro")) is not False:
                info.readonly = True  # read-only, or unknown: not written to
        info.removable = rm
        info.usb_bus = usb_bus
        info.parttype = _normalize_parttype(pt)
        if device_name_problem(best_dev) is None:
            info.identity, info.disk_hazard = _probe_linux_whole_disk(_base_block_device(Path(best_dev).name))
    return info


def usb_filesystem(path: Path) -> str:
    """Backward-compatible wrapper returning the detected filesystem name."""
    return usb_volume_info(path).fstype


def _is_forbidden_system_path(resolved: Path, work_dir: Path | None = None) -> str | None:
    """Return a plain reason if `resolved` is a system, home, boot, or EFI path, else None."""
    if work_dir is not None:
        try:
            wd = work_dir.resolve()
            if resolved == wd or wd in resolved.parents:
                return "that folder is inside the console-oracle workspace, not a USB stick"
        except OSError:
            pass

    try:
        home = Path.home().resolve()
        if resolved == home:
            return "that is your home folder, not a USB stick"
    except OSError:
        pass

    if os.name == "nt":
        sys_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
        norm = str(resolved).replace("/", "\\")
        low = norm.lower()
        if len(low) >= 2 and low[1] == ":" and low[:2] == sys_drive.lower():
            return f"that is on the Windows system drive ({sys_drive}\\), not a USB stick"
        for env_name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE"):
            val = os.environ.get(env_name, "").strip()
            if val:
                vp = Path(val).resolve()
                if resolved == vp or vp in resolved.parents:
                    return f"that is inside a Windows system/user folder ({env_name}), not a USB stick"
        return None

    posix = resolved.as_posix().rstrip("/") or "/"
    low = posix.lower()
    if low == "/":
        return "that is the system root (/), not a USB stick"
    if low == "/mnt/c" or low.startswith("/mnt/c/"):
        return "that is the Windows system drive (/mnt/c), not a USB stick"
    for prefix in FORBIDDEN_POSIX_PREFIXES:
        if low == prefix or low.startswith(prefix + "/"):
            return f"that is a system/boot path ({posix}), not a USB stick"
    if resolved.name.lower() in ("efi", "esp", "efi_system"):
        return f"the mount folder name ({resolved.name}) looks like an EFI System Partition"
    return None


def _check_root_contents(usb: Path, check_xell: bool = True) -> str | None:
    """Inspect top-level entries for EFI/OS boot markers and dangerous XeLL files."""
    try:
        entries = list(usb.iterdir())
    except OSError as e:
        return f"The USB stick folder can't be read ({e})."

    xell_hits: list[str] = []
    for entry in entries:
        low = entry.name.lower()
        if low in EFI_AND_OS_ROOT_MARKERS:
            return (
                f"Refused: {usb} contains {EFI_AND_OS_ROOT_MARKERS[low]} ({entry.name}). "
                "Never write console files to an EFI System Partition, OS drive, or OS installer stick."
            )
        if low.endswith(".efi"):
            return (
                f"Refused: {usb} contains an EFI executable ({entry.name}). "
                "This looks like an EFI System Partition or bootable OS drive."
            )
        if check_xell and low in XELL_FIRST:
            xell_hits.append(entry.name)

    if xell_hits:
        danger = (
            " updflash.bin/updxell.bin can re-flash the Xbox 360's NAND!"
            if any(h.lower() in ("updflash.bin", "updxell.bin") for h in xell_hits)
            else ""
        )
        return (
            f"The USB stick has {', '.join(sorted(xell_hits))} at the top: XeLL boots that before xenon.elf."
            f"{danger} Move it off the stick first, or use another stick."
        )
    return None


def validate_usb_stick(
    usb_path: str | Path,
    *,
    require_fat32: bool = True,
    check_xell: bool = True,
    work_dir: Path | None = None,
    volume_probe: Callable[[Path], VolumeInfo] | None = None,
) -> tuple[Path, VolumeInfo]:
    """Validate that `usb_path` is a safe, mounted, removable FAT32 USB stick root.

    Raises ValueError with a plain-English reason on ANY safety failure (fail-closed).
    Returns (resolved_path, VolumeInfo).
    """
    raw = str(usb_path or "").strip()
    if not raw:
        raise ValueError(
            "Set the USB stick folder to the top folder of a FAT32 USB stick first."
        )
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError(f"USB stick path must be an absolute path (got {raw!r}).")
    if os.name != "nt" and volume_probe is None:  # first, before the path is touched at all
        problem = mount_text_problem(str(p))
        if problem:
            raise ValueError(f"Refused ({p}): {problem}.")
    if p.is_symlink():
        raise ValueError(f"Refused: {p} is a symbolic link, not a real USB stick mount.")
    if not p.is_dir():
        raise ValueError(f"USB stick folder does not exist or is not a folder: {p}")

    resolved = p.resolve()

    sys_reason = _is_forbidden_system_path(resolved, work_dir=work_dir)
    if sys_reason:
        raise ValueError(f"Refused ({resolved}): {sys_reason}.")

    if volume_probe is not None and USB_WRITES_CLEARED and not _TEST_PROBE_OK:
        raise ValueError("Refused: a custom volume probe is only for tests and is not allowed once USB writing "
                         "is enabled.")
    probe = volume_probe or usb_volume_info
    vol = probe(resolved)
    _check_volume(resolved, vol, require_fat32=require_fat32)

    content_err = _check_root_contents(resolved, check_xell=check_xell)
    if content_err:
        raise ValueError(content_err)

    try:
        st_dev = os.stat(resolved).st_dev
    except OSError as e:
        raise ValueError(f"Refused ({resolved}): the folder can't be read ({e}).") from None
    _TICKETS[str(resolved)] = _Ticket(st_dev=st_dev, device=vol.device, probe=probe, require_fat32=require_fat32,
                                      identity=device_identity(vol), confirmed_at=0.0)
    return resolved, vol


def _check_volume(resolved: Path, vol: VolumeInfo, *, require_fat32: bool = True) -> None:
    """Every rule about the drive itself. Raises ValueError (fail-closed). Used when the stick is first checked
    and again right before each write."""
    name_reason = device_name_problem(vol.device)  # first, and never dependent on the flags below
    if name_reason and vol.device:
        raise ValueError(f"Refused ({resolved}): {name_reason}.")

    if vol.is_system or vol.is_boot:
        raise ValueError(
            f"Refused ({resolved}): this volume is marked as a Windows system/boot partition."
        )

    pt = _normalize_parttype(vol.parttype)
    if pt in FORBIDDEN_PARTTYPES:
        raise ValueError(
            f"Refused ({resolved}): this is a {FORBIDDEN_PARTTYPES[pt]} ({vol.parttype}). "
            "Never write to an EFI or OS boot partition."
        )

    for lbl in (vol.partlabel, vol.label):
        if lbl and lbl.strip().lower() in FORBIDDEN_LABELS:
            raise ValueError(
                f"Refused ({resolved}): partition/volume label {lbl!r} indicates an EFI or system partition."
            )

    if not vol.mountpoint:
        note = f" ({vol.probe_note})" if vol.probe_note else ""
        raise ValueError(
            f"Refused ({resolved}): could not verify the mounted volume{note}. "
            "Make sure the FAT32 USB stick is mounted cleanly and pick its top folder."
        )

    mnt_norm = str(Path(vol.mountpoint).resolve()) if os.name == "nt" else vol.mountpoint.rstrip("/") or "/"
    tgt_norm = str(resolved) if os.name == "nt" else resolved.as_posix().rstrip("/") or "/"
    is_root = (mnt_norm.lower() == tgt_norm.lower()) if os.name == "nt" else (mnt_norm == tgt_norm)
    if not is_root:
        raise ValueError(
            f"Refused ({resolved}): pick the top (root) folder of the USB stick ({vol.mountpoint}), "
            "not a subfolder inside another drive."
        )

    if vol.readonly:
        raise ValueError(f"Refused ({resolved}): the USB stick is mounted read-only.")

    if name_reason:
        raise ValueError(f"Refused ({resolved}): {name_reason}.")

    # Both must be proven: on the USB bus AND removable. A USB enclosure holding a fixed disk (removable = no), a
    # built-in card reader (not USB), or anything unknown is refused.
    if vol.removable is not True or vol.usb_bus is not True:
        if vol.removable is False or vol.usb_bus is False:
            raise ValueError(
                f"Refused ({resolved}): {vol.device or 'this drive'} is an internal/fixed disk or a USB hard "
                "drive, not a removable USB stick."
            )
        note = f" ({vol.probe_note})" if vol.probe_note else ""
        raise ValueError(
            f"Refused ({resolved}): could not confirm {vol.device or 'this drive'} is a removable USB stick{note}."
        )

    if vol.disk_hazard:
        raise ValueError(f"Refused ({resolved}): {vol.disk_hazard}. Use a USB stick that holds nothing else.")

    if require_fat32:
        fs = (vol.fstype or "").strip().lower()
        if not fs:
            note = f" ({vol.probe_note})" if vol.probe_note else ""
            raise ValueError(
                f"Refused ({resolved}): could not verify the stick is FAT32{note}."
            )
        if fs not in FAT32_FS_NAMES:
            raise ValueError(
                f"The stick is {fs}, not FAT32. Format it as FAT32 on the Xbox 360 first "
                "(Settings > System > Storage, pick the stick, Y, Format), then plug it in again."
            )


# ------------------------------------------------------------------ confirmation and re-checks

CONFIRM_SECONDS = 15 * 60  # how long one confirmation lasts


@dataclass
class _Ticket:
    st_dev: int
    device: str
    probe: Callable[[Path], VolumeInfo]
    require_fat32: bool
    identity: str
    confirmed_at: float


_TICKETS: dict[str, _Ticket] = {}


def device_identity(vol: VolumeInfo) -> str:
    """One line naming the exact drive, shown to the person before anything is written."""
    return (f"{vol.device or 'unknown device'} | {vol.identity or 'model unknown'} | "
            f"{(vol.fstype or 'unknown').upper()} | label {vol.label or '(none)'} | mounted at {vol.mountpoint}")


def stick_identity(usb_root: str | Path) -> str:
    """The identity line of a stick that validate_usb_stick() accepted, for a confirmation prompt."""
    ticket = _TICKETS.get(str(Path(usb_root).resolve()))
    if ticket is None:
        raise ValueError(f"Refused ({usb_root}): this folder has not been checked as a USB stick.")
    return ticket.identity


def confirm_writes(usb_root: str | Path, shown_identity: str) -> None:
    """Record the person's yes for this stick. `shown_identity` must be exactly the line they were shown
    (stick_identity), so a yes given for one drive can never count for another."""
    ticket = _TICKETS.get(str(Path(usb_root).resolve()))
    if ticket is None:
        raise ValueError(f"Refused ({usb_root}): this folder has not been checked as a USB stick.")
    if not shown_identity or shown_identity != ticket.identity:
        raise ValueError(
            f"Refused ({usb_root}): writing needs your confirmation of this exact drive first: {ticket.identity}"
        )
    ticket.confirmed_at = time.time()


def end_writes(usb_root: str | Path) -> None:
    """Forget the check and the confirmation: the next write needs both again."""
    _TICKETS.pop(str(Path(usb_root).resolve()), None)


def _recheck_before_write(usb_root: Path) -> tuple[Path, "_Ticket"]:
    """Right before every single write: the gate, the earlier check, the confirmation, and the drive itself again
    (same device number, same device, still a removable USB stick, still writable, still its top folder)."""
    require_usb_writes_cleared()
    resolved = Path(usb_root).resolve()
    ticket = _TICKETS.get(str(resolved))
    if ticket is None:
        raise ValueError(f"Refused ({resolved}): this folder has not been checked as a USB stick.")
    if not ticket.confirmed_at or not (0 <= time.time() - ticket.confirmed_at <= CONFIRM_SECONDS):
        raise ValueError(f"Refused ({resolved}): no current confirmation for this drive: {ticket.identity}")
    try:
        now_dev = os.stat(resolved).st_dev
    except OSError as e:
        end_writes(resolved)
        raise ValueError(f"Refused ({resolved}): the stick is no longer there ({e}).") from None
    if now_dev != ticket.st_dev:
        end_writes(resolved)
        raise ValueError(f"Refused ({resolved}): a different drive is mounted here now. Check and confirm again.")
    vol = ticket.probe(resolved)
    if vol.device != ticket.device or device_identity(vol) != ticket.identity:
        end_writes(resolved)
        raise ValueError(f"Refused ({resolved}): the drive changed since you confirmed it. Check and confirm again.")
    _check_volume(resolved, vol, require_fat32=ticket.require_fat32)
    return resolved, ticket


def _same_drive(fd: int, ticket: "_Ticket", what: str) -> None:
    if os.fstat(fd).st_dev != ticket.st_dev:
        raise ValueError(f"Refused ({what}): the drive changed at the moment of writing. Nothing was written.")


def _open_folder(root: Path, folders: list[str], ticket: "_Ticket") -> int:
    """A handle on root/folders, making the folders that are missing. Each level is opened from the handle of the one
    above, without following links, and must be on the confirmed drive before anything is made in it. So a drive
    swapped in at any moment is never written to."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        _same_drive(fd, ticket, str(root))
        for name in folders:
            try:
                deeper = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(name, 0o755, dir_fd=fd)
                deeper = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = deeper
            _same_drive(fd, ticket, name)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _write_chunks(usb_root: Path, rel: str, chunks) -> Path:
    """The only code that writes a file to a stick. An existing file is emptied only after it is proven to be on the
    confirmed drive; the result is flushed and read back."""
    root, ticket = _recheck_before_write(usb_root)
    parts = _clean_rel_parts(rel)
    if parts[-1].lower() in ("updflash.bin", "updxell.bin"):
        raise ValueError(f"Refused ({rel}): XeLL would write that file into the console's own memory.")
    if len(parts) == 1 and parts[0].lower() in XELL_FIRST:
        raise ValueError(f"Refused ({rel}): XeLL would start that file instead of xenon.elf.")
    dest = _assert_no_symlinks_on_path(root, parts)
    sent, back = hashlib.sha256(), hashlib.sha256()
    binary = getattr(os, "O_BINARY", 0)
    if os.name == "nt":  # no folder handles there: path by path, each one checked for links
        folder_fd, where = None, dest
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        folder_fd, where = _open_folder(root, parts[:-1], ticket), parts[-1]
    at = {} if folder_fd is None else {"dir_fd": folder_fd}
    try:
        fd = os.open(where, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | binary, 0o644, **at)
        with os.fdopen(fd, "wb") as out:
            _same_drive(fd, ticket, rel)
            os.ftruncate(fd, 0)
            for chunk in chunks:
                sent.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(fd)
        fd = os.open(where, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | binary, **at)
        with os.fdopen(fd, "rb") as check:
            for chunk in iter(lambda: check.read(1 << 20), b""):
                back.update(chunk)
    finally:
        if folder_fd is not None:
            os.close(folder_fd)
    if sent.digest() != back.digest():
        raise ValueError(f"{rel} doesn't read back as it was written. Try another stick.")
    return dest


# ------------------------------------------------------------------ safe writes

def _clean_rel_parts(rel: str) -> list[str]:
    """Validate and split a relative POSIX path destined for a FAT32 USB stick."""
    if not rel or "\x00" in rel:
        raise ValueError(f"refused empty or invalid relative path: {rel!r}")
    norm = rel.replace("\\", "/").lstrip("/")
    if norm.startswith("/") or ":" in norm:
        raise ValueError(f"refused absolute or drive-qualified path: {rel!r}")
    parts = [p for p in norm.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"refused path traversal outside the stick: {rel!r}")
    for part in parts:
        if any(ch in FAT_BAD_CHARS for ch in part):
            raise ValueError(f"refused FAT32-illegal character in path component: {part!r}")
        stem = part.split(".", 1)[0].strip().lower()
        if stem in WIN_RESERVED_NAMES:
            raise ValueError(f"refused reserved device name in path: {part!r}")
    return parts


def _assert_no_symlinks_on_path(usb_root: Path, parts: list[str]) -> Path:
    """Verify no existing component along usb_root/parts is a symlink and target stays in usb_root."""
    root = usb_root.resolve()
    cur = root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"refused to follow symbolic link on USB stick: {cur}")
    resolved = cur.resolve()
    if root not in resolved.parents:
        raise ValueError(f"refused a path outside the stick: {'/'.join(parts)}")
    return cur


def safe_write_bytes(usb_root: Path, rel: str, data: bytes) -> Path:
    """Write `data` to `usb_root/rel`."""
    return _write_chunks(usb_root, rel, [data])


def safe_mkdir(usb_root: Path, rel: str) -> Path:
    """Make the folder `usb_root/rel` (and its parents) with the same checks as a file write."""
    root, ticket = _recheck_before_write(usb_root)
    parts = _clean_rel_parts(rel)
    dest = _assert_no_symlinks_on_path(root, parts)
    if os.name == "nt":
        dest.mkdir(parents=True, exist_ok=True)
    else:
        os.close(_open_folder(root, parts, ticket))
    return dest


def safe_copy_file(src_file: Path, usb_root: Path, rel: str) -> Path:
    """Copy `src_file` to `usb_root/rel`."""
    require_usb_writes_cleared()
    if not src_file.is_file():
        raise ValueError(f"source file not found: {src_file}")
    with open(src_file, "rb") as src:
        return _write_chunks(usb_root, rel, iter(lambda: src.read(1 << 20), b""))


# ------------------------------------------------------------------ what the oracle needs on the stick

def oracle_stick_files(elf: Path, downloads: list[Path], is_360_e: bool) -> dict[str, bytes]:
    """{path on the stick: contents}: the oracle as xenon.elf, and XeLL Launch, which starts it. Reads only the PC's own
    files. XeLL Launch comes with the XeLL for the 360 E; every other 360 gets XeLL Reloaded's xell-2f.bin instead."""
    files = {"xenon.elf": elf.read_bytes()}
    launch: dict[str, bytes] = {}
    xell_2f = b""
    with contextlib.ExitStack() as stack:
        for folder in downloads:
            for name, entries in collect_badupdate_sources(folder, stack, lambda _m: None):
                if not launch:
                    launch = {rel: e.read_bytes() for rel, e in _pick_xell_launch_files(entries)
                              if rel.lower().endswith((".xex", "/xell.bin"))}
                if not xell_2f and "d4f08b4" not in name.lower():     # d4f08b4 is the 360 E build
                    hit = next((e for e in entries if e.path.rpartition("/")[2].lower() == "xell-2f.bin"), None)
                    xell_2f = hit.read_bytes() if hit else b""
    if not launch:
        raise ValueError("XeLL Launch isn't in x360/badupdate yet (see ABOUT.md there).")
    files.update(launch)
    if not is_360_e:
        if not xell_2f:
            raise ValueError("xell-2f.bin (XeLL Reloaded v0.993) isn't in x360/badupdate yet (see ABOUT.md there).")
        files["Apps/XeLL Launch/xell.bin"] = xell_2f
    return files


# ------------------------------------------------------------------ Bad Update builder

@dataclass
class _SourceEntry:
    path: str
    size: int
    read_bytes: Callable[[], bytes]


def _safe_archive_rel(raw: str) -> str | None:
    p = raw.replace("\\", "/").lstrip("./")
    if not p or p.startswith("/") or ":" in p or "\x00" in p:
        return None
    parts = PurePosixPath(p).parts
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def collect_badupdate_sources(
    downloads_dir: Path,
    stack: contextlib.ExitStack,
    log: Callable[[str], None],
) -> list[tuple[str, list[_SourceEntry]]]:
    """Read all supported downloads in `downloads_dir` (.zip, .tar/.tar.gz/.tgz, or folders)."""
    out: list[tuple[str, list[_SourceEntry]]] = []
    if not downloads_dir.is_dir():
        return out
    for item in sorted(downloads_dir.iterdir()):
        if item.name.startswith(".") or item.name.lower() in ("about.md", "readme.md", "readme.txt"):
            continue
        low = item.name.lower()
        entries: list[_SourceEntry] = []
        try:
            if item.is_dir() and not item.is_symlink():
                for f in sorted(item.rglob("*")):
                    if f.is_file() and not f.is_symlink():
                        rel = _safe_archive_rel(f.relative_to(item).as_posix())
                        if rel:
                            entries.append(_SourceEntry(rel, f.stat().st_size, lambda p=f: p.read_bytes()))
            elif low.endswith(".zip"):
                zf = stack.enter_context(zipfile.ZipFile(item, "r"))
                for info in zf.infolist():
                    if not info.is_dir():
                        rel = _safe_archive_rel(info.filename)
                        if rel:
                            entries.append(_SourceEntry(rel, info.file_size, lambda z=zf, i=info: z.read(i)))
            elif low.endswith((".tar", ".tar.gz", ".tgz")):
                tf = stack.enter_context(tarfile.open(item, "r:*"))
                for m in tf.getmembers():
                    if m.isfile():
                        rel = _safe_archive_rel(m.name)
                        if rel:
                            def _read_tar(t=tf, mm=m) -> bytes:
                                fh = t.extractfile(mm)
                                return fh.read() if fh is not None else b""
                            entries.append(_SourceEntry(rel, m.size, _read_tar))
            elif any(low.endswith(ext) for ext in UNSUPPORTED_ARCHIVE_EXTS):
                log(
                    f"[WARN] Skipped {item.name}: Python's built-in reader handles .zip, .tar.gz, or "
                    "an extracted folder. Extract it into a subfolder inside x360/badupdate/ and try again."
                )
                continue
            else:
                continue
        except (zipfile.BadZipFile, tarfile.TarError, OSError) as e:
            raise ValueError(f"x360/badupdate/{item.name} can't be opened ({e}). Download it again.") from e
        if entries:
            out.append((item.name, entries))
    return out


def _pick_badupdate_files(name: str, entries: list[_SourceEntry]) -> list[tuple[str, _SourceEntry]]:
    """Extract BadUpdatePayload/ and Content/ for Rock Band Blitz (supports nested or flat layouts)."""
    rbb_re = re.compile(r"(rock\s*band\s*blitz|rb\s*blitz|rbblitz)", re.I)
    picked: list[tuple[str, _SourceEntry]] = []
    for e in entries:
        parts = e.path.split("/")
        rbb_idx = next((i for i, part in enumerate(parts[:-1]) if rbb_re.search(part)), None)
        if rbb_idx is None:
            continue
        for j in range(rbb_idx + 1, len(parts) - 1):
            if parts[j].lower() in ("badupdatepayload", "content"):
                canon_top = "BadUpdatePayload" if parts[j].lower() == "badupdatepayload" else "Content"
                rel = "/".join([canon_top, *parts[j + 1:]])
                picked.append((rel, e))
                break
    if any(rel.startswith("BadUpdatePayload/") for rel, _ in picked):
        return picked

    if "xeunshackle" in name.lower() or any("xeunshackle" in e.path.lower() for e in entries):
        return []
    flat: list[tuple[str, _SourceEntry]] = []
    for e in entries:
        parts = e.path.split("/")
        for j in range(len(parts) - 1):
            if parts[j].lower() in ("badupdatepayload", "content"):
                canon_top = "BadUpdatePayload" if parts[j].lower() == "badupdatepayload" else "Content"
                rel = "/".join([canon_top, *parts[j + 1:]])
                flat.append((rel, e))
                break
    payload_files = {rel.split("/")[-1].lower() for rel, _ in flat if rel.startswith("BadUpdatePayload/")}
    if payload_files and len(payload_files - {"default.xex"}) > 0:
        return flat
    return []


def _pick_xeunshackle_files(name: str, entries: list[_SourceEntry]) -> list[tuple[str, _SourceEntry]]:
    """Extract XeUnshackle files anchored at BadUpdatePayload/ or launch.ini regardless of wrapper depth."""
    if "xeunshackle" not in name.lower() and not any("xeunshackle" in e.path.lower() for e in entries):
        return []
    prefix_parts: tuple[str, ...] | None = None
    for e in entries:
        parts = e.path.split("/")
        for i, part in enumerate(parts[:-1]):
            if part.lower() == "badupdatepayload":
                prefix_parts = tuple(parts[:i])
                break
        if prefix_parts is not None:
            break
    if prefix_parts is None:
        for e in entries:
            parts = e.path.split("/")
            if parts[-1].lower() == "launch.ini":
                prefix_parts = tuple(parts[:-1])
                break
    if prefix_parts is None:
        tops = {e.path.split("/")[0] for e in entries}
        prefix_parts = (next(iter(tops)),) if len(tops) == 1 and all("/" in e.path for e in entries) else ()

    picked: list[tuple[str, _SourceEntry]] = []
    plen = len(prefix_parts)
    for e in entries:
        parts = e.path.split("/")
        if tuple(parts[:plen]) != prefix_parts:
            continue
        rel_parts = parts[plen:]
        if not rel_parts:
            continue
        if rel_parts[-1].lower().startswith("readme") or rel_parts[-1].lower() in ("license", "license.txt"):
            continue
        if rel_parts[0].lower() == "badupdatepayload":
            rel_parts[0] = "BadUpdatePayload"
        picked.append(("/".join(rel_parts), e))
    return picked


def _pick_rbb_demo_files(entries: list[_SourceEntry]) -> list[tuple[str, _SourceEntry]]:
    """Extract Rock Band Blitz demo into Content/0000000000000000/5841122D/... from common archive layouts."""
    picked: list[tuple[str, _SourceEntry]] = []
    for e in entries:
        parts = e.path.split("/")
        low_parts = [p.lower() for p in parts]
        matched = False
        for i in range(len(parts) - 3):
            if (
                low_parts[i] == "content"
                and parts[i + 1] == RBB_TITLE_DIR[1]
                and parts[i + 2].upper() == RBB_TITLE_ID
            ):
                picked.append(("/".join(["Content", RBB_TITLE_DIR[1], RBB_TITLE_ID, *parts[i + 3:]]), e))
                matched = True
                break
        if matched:
            continue
        for i in range(len(parts) - 2):
            if parts[i] == RBB_TITLE_DIR[1] and parts[i + 1].upper() == RBB_TITLE_ID:
                picked.append(("/".join(["Content", RBB_TITLE_DIR[1], RBB_TITLE_ID, *parts[i + 2:]]), e))
                matched = True
                break
        if matched:
            continue
        for i in range(len(parts) - 2):
            if parts[i].upper() == RBB_TITLE_ID and parts[i + 1].upper() in RBB_DEMO_SUBTYPES:
                picked.append(("/".join(["Content", RBB_TITLE_DIR[1], RBB_TITLE_ID, *parts[i + 1:]]), e))
                matched = True
                break
        if matched:
            continue
        for i in range(len(parts) - 1):
            if parts[i].upper() in RBB_DEMO_SUBTYPES:
                picked.append(("/".join(["Content", RBB_TITLE_DIR[1], RBB_TITLE_ID, *parts[i:]]), e))
                break
    return picked


def _pick_xell_launch_files(entries: list[_SourceEntry]) -> list[tuple[str, _SourceEntry]]:
    """Find the folder holding xell.bin and a .xex (case-insensitive) and copy it + any subfolders."""
    dirs: dict[str, list[_SourceEntry]] = {}
    for e in entries:
        d, _, _ = e.path.rpartition("/")
        dirs.setdefault(d, []).append(e)
    for d, dentries in dirs.items():
        names = {e.path.rpartition("/")[2].lower() for e in dentries}
        if "xell.bin" in names and any(n.endswith(".xex") for n in names):
            prefix = (d + "/") if d else ""
            picked: list[tuple[str, _SourceEntry]] = []
            for e in entries:
                if e.path.startswith(prefix):
                    sub = e.path[len(prefix):]
                    if sub:
                        picked.append((f"Apps/XeLL Launch/{sub}", e))
            return picked
    return []


def _update_launch_ini(text: str, xex_name: str) -> str:
    r"""Set Default = Usb:\Apps\XeLL Launch\<xex_name> inside launch.ini with CRLF line endings."""
    line = f"Default = Usb:\\Apps\\XeLL Launch\\{xex_name}"
    if re.search(r"(?im)^\s*Default\s*=.*$", text):
        # Replace every Default = line so stale entries cannot linger
        lines_out = []
        replaced_any = False
        for raw_ln in text.splitlines():
            if re.match(r"^\s*Default\s*=", raw_ln, re.I):
                if not replaced_any:
                    lines_out.append(line)
                    replaced_any = True
            else:
                lines_out.append(raw_ln)
        text = "\n".join(lines_out) + ("\n" if text.endswith(("\n", "\r")) else "")
    elif re.search(r"(?im)^\[Paths\]\s*$", text):
        text = re.sub(r"(?im)^\[Paths\]\s*$", lambda _m: "[Paths]\n" + line, text, count=1)
    else:
        text = "[Paths]\n" + line + "\n\n" + text
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    return text


def build_badupdate_stick(
    usb_path: str | Path,
    downloads_dir: str | Path,
    *,
    is_360_e: bool = False,
    dry_run: bool = False,
    work_dir: Path | None = None,
    log: Callable[[str], None] = print,
    volume_probe: Callable[[Path], VolumeInfo] | None = None,
    confirmed_identity: str = "",
) -> dict[str, str]:
    """Assemble a Bad Update USB stick safely. Never formats, never deletes, never touches EFI.
    Writing needs `confirmed_identity`: the exact stick_identity() line the person said yes to."""
    if not dry_run:
        require_usb_writes_cleared()
    usb, vol = validate_usb_stick(
        usb_path,
        require_fat32=True,
        check_xell=True,
        work_dir=work_dir,
        volume_probe=volume_probe,
    )
    if not dry_run:
        confirm_writes(usb, confirmed_identity)
    dl_dir = Path(downloads_dir)
    if not dl_dir.is_dir():
        raise ValueError(f"Downloads folder does not exist: {dl_dir}")

    log(
        f"[SAFE] Verified USB target: {usb} (fs={vol.fstype}, device={vol.device or 'usb'}, "
        f"removable={vol.removable}, usb_bus={vol.usb_bus})"
    )

    with contextlib.ExitStack() as stack:
        sources = collect_badupdate_sources(dl_dir, stack, log)
        if not sources:
            raise ValueError(
                f"{dl_dir} has no usable downloads (.zip, .tar.gz, or extracted folders). "
                "See x360/badupdate/ABOUT.md."
            )

        done = {
            "system_update": "",
            "badupdate": "",
            "xeunshackle": "",
            "demo": "",
            "xell_launch": "",
            "xell_2f": "",
        }
        planned: list[tuple[str, _SourceEntry]] = []
        used_for_badupdate: set[str] = set()

        for name, entries in sources:
            picked = []
            for e in entries:
                parts = e.path.split("/")
                for i, part in enumerate(parts[:-1]):
                    if part.lower() == "$systemupdate":
                        picked.append(("/".join(["$SystemUpdate", *parts[i + 1:]]), e))
                        break
            if picked:
                planned.extend(picked)
                done["system_update"] = f"{name} ({len(picked)} files)"
                break

        for name, entries in sources:
            picked = _pick_badupdate_files(name, entries)
            if picked:
                used_for_badupdate.add(name)
                planned.extend(picked)
                done["badupdate"] = f"{name} ({len(picked)} files)"
                break

        for name, entries in sources:
            picked = _pick_xeunshackle_files(name, entries)
            if picked:
                planned.extend(picked)
                done["xeunshackle"] = f"{name} ({len(picked)} files)"
                break

        for name, entries in sources:
            if name in used_for_badupdate:
                continue
            picked = _pick_rbb_demo_files(entries)
            if picked:
                planned.extend(picked)
                done["demo"] = f"{name} ({len(picked)} files)"
                break

        for name, entries in sources:
            picked = _pick_xell_launch_files(entries)
            if picked:
                planned.extend(picked)
                done["xell_launch"] = f"{name} ({len(picked)} files)"
                break

        if done["xell_launch"] and not is_360_e:
            for name, entries in sources:
                hit = next((e for e in entries if e.path.rpartition("/")[2].lower() == "xell-2f.bin"), None)
                if hit is not None:
                    planned.append(("Apps/XeLL Launch/xell.bin", hit))
                    done["xell_2f"] = name
                    break

        final_map: dict[str, tuple[str, _SourceEntry]] = {}
        for rel, entry in planned:
            parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
            if len(parts) == 1:
                low_top = parts[0].lower()
                if low_top in XELL_FIRST:
                    raise ValueError(
                        f"Refused archive entry {rel!r}: XeLL runs {parts[0]} before xenon.elf (flash/boot hazard)."
                    )
                if low_top == "default.xex":
                    raise ValueError(
                        "Refused root default.xex from archive: causes E71 error on Xbox 360 (belongs in BadUpdatePayload/)."
                    )
            key = rel.lower()
            if key in final_map and final_map[key][0].lower() != "badupdatepayload/default.xex":
                log(f"[NOTE] Overwriting earlier staged path {final_map[key][0]} with {rel}")
            final_map[key] = (rel, entry)
        final_writes = list(final_map.values())

        total_bytes = sum(e.size for _, e in final_writes)
        try:
            free_bytes = shutil.disk_usage(usb).free
            if not dry_run and total_bytes > free_bytes:
                raise ValueError(
                    f"Not enough free space on {usb}: need {total_bytes / (1024 * 1024):.1f} MB, "
                    f"only {free_bytes / (1024 * 1024):.1f} MB free."
                )
        except OSError:
            pass

        if dry_run:
            log(f"[DRY RUN] Would write {len(final_writes)} files ({total_bytes:,} bytes) to {usb}:")
            for rel, entry in final_writes[:40]:
                log(f"  -> {rel} ({entry.size:,} bytes)")
            if len(final_writes) > 40:
                log(f"  ... and {len(final_writes) - 40} more files")
        else:
            for rel, entry in final_writes:
                safe_write_bytes(usb, rel, entry.read_bytes())

        default_set = False
        xell_dir = usb / "Apps" / "XeLL Launch"
        xex_name = None
        if dry_run:
            xex_cands = [
                rel.rpartition("/")[2]
                for rel, _ in final_writes
                if rel.lower().startswith("apps/xell launch/")
                and rel.count("/") == 2
                and rel.lower().endswith(".xex")
            ]
        elif xell_dir.is_dir():
            xex_cands = [f.name for f in xell_dir.iterdir() if f.is_file() and f.suffix.lower() == ".xex"]
        else:
            xex_cands = []
        if xex_cands:
            xex_cands.sort(key=lambda n: (n.lower() != "default.xex", n.lower()))
            xex_name = xex_cands[0]

        has_ini = any(rel.lower() == "launch.ini" for rel, _ in final_writes) or (usb / "launch.ini").is_file()
        if has_ini and xex_name:
            if dry_run:
                log(f"[DRY RUN] Would set Default = Usb:\\Apps\\XeLL Launch\\{xex_name} in launch.ini")
                default_set = True
            else:
                ini_path = usb / "launch.ini"
                if ini_path.is_file() and not ini_path.is_symlink():
                    text = ini_path.read_text(encoding="utf-8", errors="replace")
                    updated = _update_launch_ini(text, xex_name)
                    safe_write_bytes(usb, "launch.ini", updated.encode("utf-8"))
                    default_set = True

        for key, label in (
            ("badupdate", "Bad Update (Rock Band Blitz)"),
            ("xeunshackle", "XeUnshackle"),
            ("demo", "Rock Band Blitz demo"),
            ("xell_launch", "XeLL Launch"),
        ):
            if done[key]:
                log(f"[OK] {label}: from {done[key]}")
            else:
                log(f"[MISSING] {label}: not found in {dl_dir} (see ABOUT.md).")

        if done["system_update"]:
            log(f"[OK] Microsoft system update (17559): from {done['system_update']}")
        else:
            log("[NOTE] No $SystemUpdate in downloads (fine if the 360 is already on dashboard 17559).")

        if done["xell_launch"]:
            if is_360_e:
                log("[OK] 360 E: kept XeLL Launch's own xell.bin.")
            elif done["xell_2f"]:
                log(f"[OK] Non-E 360: replaced Apps/XeLL Launch/xell.bin with xell-2f.bin (from {done['xell_2f']}).")
            else:
                log(
                    "[WARN] Non-E 360 selected, but xell-2f.bin (XeLL Reloaded v0.993) was not found. "
                    "Add it or pass --e for a 360 E."
                )

        if default_set:
            log(f"[OK] launch.ini: Default set to Usb:\\Apps\\XeLL Launch\\{xex_name}")

        if not all(done[k] for k in ("badupdate", "xeunshackle", "demo", "xell_launch")):
            raise ValueError("The stick isn't complete yet: see [MISSING] above.")

        log("[OK] Stick ready for Bad Update.")
        return done


def _ask_person(usb: Path) -> str:
    """Show the exact drive and take a typed YES from a person at the keyboard. Anything else: "" (refused)."""
    identity = stick_identity(usb)
    print(f"About to write to this drive:\n  {identity}")
    if not sys.stdin or not sys.stdin.isatty():
        print("[REFUSED] No keyboard to confirm at, so nothing is written.", file=sys.stderr)
        return ""
    try:
        answer = input("Type YES (capitals) to write to it, anything else to stop: ")
    except (EOFError, KeyboardInterrupt):
        return ""
    return identity if answer.strip() == "YES" else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe USB validator and Xbox 360 Bad Update stick builder.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check whether a path is a safe FAT32 USB stick (never writes).")
    p_check.add_argument("usb", help="Mount path or drive root of the FAT32 USB stick")
    p_check.add_argument("--no-xell-check", action="store_true", help="Skip XeLL conflict check (for PS3 sticks)")

    p_bu = sub.add_parser("badupdate", help="Assemble a Bad Update USB stick safely.")
    p_bu.add_argument("--usb", required=True, help="Mount path or drive root of the FAT32 USB stick")
    p_bu.add_argument("--downloads", required=True, help="Path to x360/badupdate downloads folder")
    p_bu.add_argument("--e", action="store_true", help="Target console is an Xbox 360 E (Winchester)")
    p_bu.add_argument("--dry-run", action="store_true", help="Verify stick and show files without writing")

    p_dep = sub.add_parser("deploy", help="Safely copy xenon_oracle.elf32 to USB as xenon.elf.")
    p_dep.add_argument("--usb", required=True, help="Mount path or drive root of the FAT32 USB stick")
    p_dep.add_argument("--elf", required=True, help="Path to xenon_oracle.elf32")

    p_pkg = sub.add_parser("ps3-pkg", help="Safely copy ps3-math-node.pkg to a FAT32 USB stick.")
    p_pkg.add_argument("--usb", required=True, help="Mount path or drive root of the FAT32 USB stick")
    p_pkg.add_argument("--pkg", required=True, help="Path to ps3-math-node.pkg")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "check":
            usb, vol = validate_usb_stick(args.usb, require_fat32=True, check_xell=not args.no_xell_check)
            print(
                f"[SAFE] {usb} passed all checks (fs={vol.fstype}, device={vol.device}, "
                f"removable={vol.removable}, usb_bus={vol.usb_bus}, label={vol.label!r})"
            )
            return 0
        if args.cmd == "badupdate":
            if args.dry_run:
                build_badupdate_stick(args.usb, args.downloads, is_360_e=args.e, dry_run=True)
                return 0
            require_usb_writes_cleared()
            usb, _ = validate_usb_stick(args.usb, require_fat32=True, check_xell=True)
            build_badupdate_stick(usb, args.downloads, is_360_e=args.e, confirmed_identity=_ask_person(usb))
            return 0
        if args.cmd == "deploy":
            require_usb_writes_cleared()
            usb, _ = validate_usb_stick(args.usb, require_fat32=True, check_xell=True)
            confirm_writes(usb, _ask_person(usb))
            dest = safe_copy_file(Path(args.elf), usb, "xenon.elf")
            print(f"[OK] Safely copied to {dest} ({dest.stat().st_size:,} bytes)")
            return 0
        if args.cmd == "ps3-pkg":
            require_usb_writes_cleared()
            usb, _ = validate_usb_stick(args.usb, require_fat32=True, check_xell=False)
            confirm_writes(usb, _ask_person(usb))
            dest = safe_copy_file(Path(args.pkg), usb, "ps3-math-node.pkg")
            print(f"[OK] Safely copied to {dest} ({dest.stat().st_size:,} bytes)")
            return 0
    except PermissionError as e:
        print(f"[OFF] {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"[REFUSED] {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
