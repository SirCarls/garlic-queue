"""Comprehensive unit tests for tools/apply_all_safeguards.py and patched behaviors."""

from __future__ import annotations

import importlib.util
import io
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

import apply_all_safeguards as aas  # noqa: E402


def _load_mod_from_path(mod_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class ApplyAllSafeguardsTests(unittest.TestCase):
    def test_killswitch_and_backup_dir_containment_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                with self.assertRaises(ValueError):
                    aas.apply_all(repo, apply=False)
            with self.assertRaises(ValueError):
                aas.apply_all(repo, apply=True, backup_dir=repo / "inside_backup")

    def test_x360_usb_safety_patch_blocks_archive_hazards_and_dedups_launch_ini(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "console-oracle").mkdir(parents=True)
            # Minimal realistic x360_usb_safety.py slice matching live anchors
            sample_usb_safety = (
                "from __future__ import annotations\n"
                "import ctypes\nimport os\nimport re\nimport shutil\n"
                "from dataclasses import dataclass\nfrom pathlib import Path\nfrom typing import Callable\n"
                "XELL_FIRST = ('updflash.bin', 'updxell.bin', 'kboot.conf', 'xenon.z', 'vmlinux')\n"
                "@dataclass\nclass VolumeInfo:\n    fstype: str = 'vfat'\n    mountpoint: str = ''\n    device: str = '/dev/sdb1'\n    removable: bool | None = True\n    usb_bus: bool | None = True\n    parttype: str = ''\n    partlabel: str = ''\n    label: str = ''\n    readonly: bool = False\n    is_system: bool = False\n    is_boot: bool = False\n    wsl_drive: str = ''\n    probe_note: str = ''\n"
                "@dataclass\nclass _SourceEntry:\n    path: str\n    size: int\n    read_bytes: Callable[[], bytes]\n"
                "def _clean_rel_parts(rel: str) -> list[str]:\n    return [p for p in rel.replace('\\\\', '/').split('/') if p]\n"
                "def safe_write_bytes(usb_root: Path, rel: str, data: bytes) -> Path:\n"
                "    dest = usb_root / rel\n"
                "    dest.parent.mkdir(parents=True, exist_ok=True)\n"
                "    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC\n"
                '    fd = os.open(dest, flags, 0o644)\n'
                '    with os.fdopen(fd, "wb") as f:\n'
                '        f.write(data)\n'
                '    return dest\n'
                "def safe_copy_file(src_file: Path, usb_root: Path, rel: str) -> Path:\n"
                "    dest = usb_root / rel\n"
                "    dest.parent.mkdir(parents=True, exist_ok=True)\n"
                "    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC\n"
                '    fd = os.open(dest, flags, 0o644)\n'
                '    with open(src_file, "rb") as src, os.fdopen(fd, "wb") as out:\n'
                '        shutil.copyfileobj(src, out, length=1024 * 1024)\n'
                '    return dest\n'
                "def _update_launch_ini(text: str, xex_name: str) -> str:\n"
                '    line = f"Default = Usb:\\\\Apps\\\\XeLL Launch\\\\{xex_name}"\n'
                '    if re.search(r"(?im)^\\s*Default\\s*=.*$", text):\n'
                '        text = re.sub(r"(?im)^\\s*Default\\s*=.*$", lambda _m: line, text, count=1)\n'
                '    text = text.replace("\\r\\n", "\\n").replace("\\r", "\\n").replace("\\n", "\\r\\n")\n'
                '    return text\n'
                "def run_planned(planned, log=print):\n"
                '    final_map: dict[str, tuple[str, _SourceEntry]] = {}\n'
                '    for rel, entry in planned:\n'
                '        final_map[rel.lower()] = (rel, entry)\n'
                '    final_writes = list(final_map.values())\n'
                '    return final_writes\n'
            )
            target = repo / "console-oracle" / "x360_usb_safety.py"
            target.write_text(sample_usb_safety, encoding="utf-8")

            # Dry run first
            dry = aas.apply_all(repo, apply=False, backup_dir=root / "baks")
            self.assertEqual(dry["files"][7]["status"], "WOULD_APPLY")

            # Apply and verify idempotency
            live1 = aas.apply_all(repo, apply=True, backup_dir=root / "baks")
            self.assertEqual(live1["files"][7]["status"], "APPLIED")
            live2 = aas.apply_all(repo, apply=True, backup_dir=root / "baks")
            self.assertEqual(live2["files"][7]["status"], "ALREADY_PATCHED")

            mod = _load_mod_from_path("patched_usb_safety", target)

            # 1. Verify _update_launch_ini removes duplicate Default= lines and uses CRLF
            ini_in = "[Paths]\nDefault = Hdd:\\old1.xex\ndefault = Usb:\\old2.xex\nliveblock = true\n"
            ini_out = mod._update_launch_ini(ini_in, "default.xex")
            self.assertEqual(ini_out.lower().count("default ="), 1)
            self.assertIn("\r\n", ini_out)

            # 2. Verify archive-level updflash.bin and root default.xex are hard-blocked
            bad_nand = [("updflash.bin", mod._SourceEntry("updflash.bin", 4, lambda: b"NAND"))]
            with self.assertRaises(ValueError):
                mod.run_planned(bad_nand)

            bad_e71 = [("default.xex", mod._SourceEntry("default.xex", 4, lambda: b"XEX2"))]
            with self.assertRaises(ValueError):
                mod.run_planned(bad_e71)

            # 3. Verify safe_write_bytes + safe_copy_file succeed with fsync + SHA-256 read-back
            usb = root / "usb"
            usb.mkdir()
            written = mod.safe_write_bytes(usb, "test.bin", b"hello-fat32")
            self.assertEqual(written.read_bytes(), b"hello-fat32")
            copied = mod.safe_copy_file(written, usb, "test_copy.bin")
            self.assertEqual(copied.read_bytes(), b"hello-fat32")

    def test_ps3_oracle_core_softlock_and_zip_symlink_hardening(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "console-oracle").mkdir(parents=True)
            sample_core = (
                "from __future__ import annotations\nimport hashlib\nimport os\nimport shutil\nimport zipfile\nfrom pathlib import Path\n"
                "WORK_DIR = Path('/tmp/work')\nX360_ELF = WORK_DIR / 'xenon_oracle.elf32'\n"
                "XELL_FIRST = ('updflash.bin', 'updxell.bin', 'kboot.conf', 'xenon.z', 'vmlinux')\n"
                "def _within(base: Path, target: Path) -> bool:\n    base, target = base.resolve(), target.resolve()\n    return target == base or base in target.parents\n"
                "def safe_extract_zip(archive: Path, dest: Path) -> None:\n"
                "    dest_resolved = dest.resolve()\n"
                '    with zipfile.ZipFile(archive, "r") as zf:\n'
                '        for member in zf.infolist():\n'
                '            if member.filename.startswith("/") or ".." in Path(member.filename).parts \\\n'
                '                    or not _within(dest_resolved, dest / member.filename):\n'
                '                raise RuntimeError(f"Blocked unsafe zip path: {member.filename}")\n'
                '            zf.extractall(dest)\n'
                'MAIN_C_TEMPLATE = r"""\n'
                'static int app_running = 1;\n'
                'static gcmContextData *gcm_ctx = NULL;\n'
                'static int init_video(void) {\n'
                '    void *host_addr = memalign(1024 * 1024, 1024 * 1024);\n'
                '    if (!host_addr) return -1;\n'
                '    if (rsxInit(&gcm_ctx, 0x10000, 1024 * 1024, host_addr) != 0 || !gcm_ctx) return -1;\n'
                '    return 0;\n'
                '}\n'
                'static void render_ui(void) {\n'
                '    loop_stage = "redraw: waiting for the last flip";\n'
                '    if (!first_fb) {\n'
                '        while (gcmGetFlipStatus() != 0) usleep(200);\n'
                '    }\n'
                '    loop_stage = "redraw: drawing";\n'
                '    u32 *fb = fb_buf[cur_fb];\n'
                '    tvui_canvas_t c = {fb_fill, fb, fb_w, fb_h};\n'
                '    tvui_draw(&ui, &c);\n'
                '\n'
                '    loop_stage = "redraw: flipping";\n'
                '    gcmResetFlipStatus();\n'
                '    while (gcmSetFlip(gcm_ctx, cur_fb) != 0) usleep(200);\n'
                '}\n'
                'static void client_close(int fd) {\n'
                '    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {\n'
                '        int n = recv(fd, sink, sizeof(sink), 0); /* > 0: leftover bytes; < 0: nothing yet (or an error) */\n'
                '        if (n == 0) break; /* the client closed: closing now keeps nothing here */\n'
                '    }\n'
                '}\n'
                'static void serve_link(void) {\n'
                '            size_t used = 0;\n'
                '            int ready = link_feed(l, buf + off, n - off, &used);\n'
                '            off += used;\n'
                '            if (!ready) continue;\n'
                '}\n'
                'int main(void) {\n'
                '    boot_step("start");\n'
                '    sys_ppu_thread_t watchdog_id;\n'
                '    int watchdog_on = sysThreadCreate(&watchdog_id, watchdog, NULL, 1500, 0x4000, THREAD_JOINABLE,\n'
                '                                      (char *)"oracle watchdog") == 0;\n'
                '    sysUtilRegisterCallback(0, sysutil_cb, NULL);\n'
                '    boot_step("sysmodule net");\n'
                '    sysModuleLoad(SYSMODULE_NET);\n'
                '    sysModuleLoad(SYSMODULE_NETCTL);\n'
                '\n'
                '    boot_step("video");\n'
                '    if (init_video() != 0) return 1;\n'
                '    while (app_running) {\n'
                '        /* Serve every connection that is waiting (up to 16) before drawing or sleeping. */\n'
                '        int served = 0;\n'
                '        for (int k = 0; k < 16; k++) {\n'
                '            net_served = 0;\n'
                '            loop_stage = "network";\n'
                '            poll_network();\n'
                '            if (!net_served) break;\n'
                '            served++;\n'
                '        }\n'
                '    }\n'
                '    stop_server();\n'
                '    if (gcm_ctx) rsxFinish(gcm_ctx, 1);\n'
                '    netCtlTerm();\n'
                '    netDeinitialize();\n'
                '    if (link_on) pl2303_stop();\n'
                '    if (bt_on) btusb_stop();\n'
                '    if (usb_up) usbEnd();\n'
                '    ioMouseEnd();\n'
                '    ioKbEnd();\n'
                '    ioPadEnd();\n'
                '    sysModuleUnload(SYSMODULE_NETCTL);\n'
                '    sysModuleUnload(SYSMODULE_NET);\n'
                '    return 0;\n'
                '}\n'
                '"""\n'
                'class BuilderBackend:\n'
                '    def __init__(self, cfg):\n        self.cfg = cfg\n'
                '    def log(self, m):\n        pass\n'
                '    def save_cfg(self, d):\n        pass\n'
                '    def action_x360_deploy(self, data: dict):\n'
                '        self.save_cfg(data)\n'
                '        ok, msg = check_xenon_elf(X360_ELF)\n'
                '        if not ok:\n'
                '            raise ValueError(f"Build the 360 program first ({msg}).")\n'
                '        usb = self.x360_usb_root()\n'
                '        dest = usb / "xenon.elf"\n'
                '        shutil.copy2(X360_ELF, dest)\n'
                '        self.log(f"[OK] Copied {X360_ELF.name} -> {dest.name} on the USB stick ({dest.stat().st_size:,} bytes).")\n'
                '    def x360_usb_root(self) -> Path:\n'
                '        usb_txt = self.cfg.get("x360_usb", "").strip()\n'
                '        usb = Path(usb_txt).expanduser() if usb_txt else None\n'
                '        if usb is None or not usb.is_absolute() or not usb.is_dir() or usb.resolve() == WORK_DIR.resolve() \\\n'
                '                or usb.resolve() in (Path(usb.anchor).resolve(), Path.home().resolve()):\n'
                '            raise ValueError("Set the 360\'s \'USB stick folder\' (Settings step) to the top folder of the USB stick "\n'
                '                             "(FAT32), as it shows up on this PC.")\n'
                '        # XeLL starts these before xenon.elf, and updflash.bin / updxell.bin rewrite the console\'s flash memory.\n'
                '        # Never put the oracle or the soft mod on a stick that has one of them at the top.\n'
                '        found = sorted(f.name for f in usb.iterdir() if f.name.lower() in XELL_FIRST)\n'
                '        if found:\n'
                '            raise ValueError(f"The USB stick has {\', \'.join(found)} at the top. XeLL would start that instead of the "\n'
                '                             "oracle (updflash.bin and updxell.bin even rewrite the 360\'s flash memory). Move it off "\n'
                '                             "the stick first, or use another stick.")\n'
                '        return usb\n'
                '    def _bu_put(self, usb: Path, rel: str, data: bytes) -> None:\n'
                '        root = usb.resolve()\n'
                '        dest = usb.joinpath(*[p for p in rel.split("/") if p]).resolve()\n'
                '        if root not in dest.parents:\n'
                '            raise ValueError(f"refused a path outside the stick: {rel}")\n'
                '        dest.parent.mkdir(parents=True, exist_ok=True)\n'
                '        dest.write_bytes(data)\n'
                '    def _finish_ini(self, usb: Path, text: str) -> None:\n'
                '        if True:\n'
                '            ini.write_text(text, encoding="utf-8")\n'
                '            default_set = True\n'
            )
            target = repo / "console-oracle" / "ps3_oracle_core.py"
            target.write_text(sample_core, encoding="utf-8")

            res = aas.apply_all(repo, apply=True, backup_dir=root / "baks")
            self.assertEqual(res["files"][8]["status"], "APPLIED")
            res2 = aas.apply_all(repo, apply=True, backup_dir=root / "baks")
            self.assertEqual(res2["files"][8]["status"], "ALREADY_PATCHED")

            mod = _load_mod_from_path("patched_ps3_core", target)
            self.assertIn("static volatile int app_running = 1;", mod.MAIN_C_TEMPLATE)
            self.assertIn("wait_flip_bounded(200)", mod.MAIN_C_TEMPLATE)
            self.assertIn("if (used == 0 && !ready) break;", mod.MAIN_C_TEMPLATE)
            self.assertIn("memset(api_key, 0, sizeof(api_key));", mod.MAIN_C_TEMPLATE)

            # Verify safe_extract_zip blocks symlink entries
            sym_zip = root / "sym.zip"
            with zipfile.ZipFile(sym_zip, "w") as zf:
                zi = zipfile.ZipInfo("evil_link")
                zi.create_system = 3
                zi.external_attr = (0o120777 << 16)
                zf.writestr(zi, "/etc/passwd")
            with self.assertRaises(RuntimeError):
                mod.safe_extract_zip(sym_zip, root / "unzipped")

            # Verify _bu_put blocks updflash.bin & root default.xex
            usb = root / "usb360"
            usb.mkdir()
            b = mod.BuilderBackend({"x360_usb": str(usb)})
            with self.assertRaises(ValueError):
                b._bu_put(usb, "updflash.bin", b"00")
            with self.assertRaises(ValueError):
                b._bu_put(usb, "default.xex", b"00")


if __name__ == "__main__":
    unittest.main()
