#!/usr/bin/env python3
"""Applies the final 6 audit patches inside garlic-queue-release/ (idempotent; skips already-patched files).

Round 1 + Round 2 audit fixes (19 files, 55 patches):
  - EFI/USB 6-layer fail-closed safety & Bad Update stick fixes
  - Xbox 360 main.c /ops-list buffer & poll_pads uninitialized stack fixes
  - oracle_common.c exact f32 sNaN widening & auth_slot lockout protection
  - oracle_client.py mixed MEM batch routing
  - bt_bridge.py root os.system removal, exact f32 widening, Content-Length guard
  - usb_bridge.py dead-link detection in _flush_input()
  - ps3_builder_web.py & ps3_builder_gui.py USB confirmations & masked keys
  - consoles_tab.py, consoles.py, find_servers.py, schedules_tab.py fixes
  - queue.py triage thinking-off bug ("triage" vs "log_triage"), retry_after reset, parallel steps lock
  - pool.py multi-server check_size routing, Member.fits() reasoning_effort, atomic .health/.thermal writes
  - client.py non-sticky fallback context_tokens, safe check_size() on None/list content
  - crosscheck.py thread-safe record() lock+tid, polarity mismatch guard in agree()
  - mcp_server.py missing-op validation, int imm handling, ask_model helper budget overhead
  - config.py atomic settings.toml writes
  - keys.py PID-scoped temp file with O_NOFOLLOW and cleanup on error

Run from inside the downloaded/synced `edited/` folder:
    python3 tools/finish_6_patches.py --dry-run
    python3 tools/finish_6_patches.py
"""
from __future__ import annotations

import argparse
import py_compile
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def backup_file(path: Path, stamp: str) -> Path:
    bak = path.with_name(f"{path.name}.{stamp}.bak")
    shutil.copyfile(path, bak)
    return bak


def patch_file(
    path: Path,
    replacements: list[tuple[str, str, str]],
    *,
    dry_run: bool,
    stamp: str,
) -> tuple[int, int, list[str]]:
    if not path.is_file():
        return 0, 0, [f"[SKIP] Missing file: {path}"]
    original = path.read_text(encoding="utf-8")
    text = original
    applied = 0
    already = 0
    warnings: list[str] = []

    for label, old, new in replacements:
        if new in text:
            already += 1
            continue
        count = text.count(old)
        if count == 0:
            warnings.append(f"[WARN] {path.name}: anchor not found for '{label}'")
            continue
        if count > 1:
            warnings.append(f"[WARN] {path.name}: anchor matched {count} times for '{label}'; skipped")
            continue
        text = text.replace(old, new, 1)
        applied += 1

    if text != original:
        if dry_run:
            print(f"[DRY RUN] Would patch {path} ({applied} change(s))")
        else:
            bak = backup_file(path, stamp)
            path.write_text(text, encoding="utf-8")
            print(f"[PATCHED] {path} ({applied} change(s); backup: {bak.name})")
            if path.suffix == ".py":
                py_compile.compile(str(path), doraise=True)
    elif already:
        print(f"[OK] {path} already patched ({already} check(s))")
    for w in warnings:
        print(w)
    return applied, already, warnings


def build_patch_plan(root: Path) -> dict[Path, list[tuple[str, str, str]]]:
    oracle = root / "console-oracle"
    gq = root / "garlic_queue"

    return {
        # -------------------- console-oracle --------------------
        oracle / "ps3_oracle_core.py": [
            (
                "import x360_usb_safety",
                "import ops_table  # noqa: E402 (the shared PS3 / Xbox 360 instruction table)",
                "import ops_table  # noqa: E402 (the shared PS3 / Xbox 360 instruction table)\n"
                "import x360_usb_safety as usb_safety  # noqa: E402 (fail-closed EFI/USB safety guards)",
            ),
            (
                "delegate usb_filesystem to x360_usb_safety",
                'def usb_filesystem(path: Path) -> str:\n'
                '    """The file system type of the drive holding path ("vfat" for FAT32 on Linux), or "" if this system can\'t say.\n'
                '    Reads /proc/mounts only: nothing is mounted, checked or changed."""\n'
                '    try:\n'
                '        target = str(path.resolve())\n'
                '        best, fs = "", ""\n'
                '        with open("/proc/mounts", encoding="utf-8", errors="replace") as f:\n'
                '            for line in f:\n'
                '                parts = line.split()\n'
                '                if len(parts) < 3:\n'
                '                    continue\n'
                '                mnt = parts[1].replace("\\\\040", " ")\n'
                '                if (target == mnt or target.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):\n'
                '                    best, fs = mnt, parts[2]\n'
                '        return fs\n'
                '    except OSError:\n'
                '        return ""',
                'def usb_filesystem(path: Path) -> str:\n'
                '    """The file system type of the drive holding path (Linux, Windows, and WSL 2; read-only)."""\n'
                '    return usb_safety.usb_filesystem(path)',
            ),
            (
                "PS3 client_close stop spinning on socket error",
                '    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {\n'
                '        int n = recv(fd, sink, sizeof(sink), 0); /* > 0: leftover bytes; < 0: nothing yet (or an error) */\n'
                '        if (n == 0) break; /* the client closed: closing now keeps nothing here */\n'
                '    }',
                '    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {\n'
                '        int n = recv(fd, sink, sizeof(sink), 0);\n'
                '        if (n == 0) break; /* the client closed: closing now keeps nothing here */\n'
                '        if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) break;\n'
                '    }',
            ),
            (
                "action_x360_deploy use safe_copy_file",
                '        usb = self.x360_usb_root()\n'
                '        dest = usb / "xenon.elf"\n'
                '        shutil.copy2(X360_ELF, dest)',
                '        usb = self.x360_usb_root(require_fat32=True)\n'
                '        dest = usb_safety.safe_copy_file(X360_ELF, usb, "xenon.elf")',
            ),
            (
                "x360_usb_root fail-closed EFI and removable USB validation",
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
                '        return usb',
                '    def x360_usb_root(self, require_fat32: bool = True) -> Path:\n'
                '        usb, _ = usb_safety.validate_usb_stick(\n'
                '            self.cfg.get("x360_usb", ""),\n'
                '            require_fat32=require_fat32,\n'
                '            check_xell=True,\n'
                '            work_dir=WORK_DIR,\n'
                '        )\n'
                '        return usb',
            ),
            (
                "action_x360_softmod_usb use safe_write_bytes",
                '                dest.parent.mkdir(parents=True, exist_ok=True)\n'
                '                with zf.open(info) as src, open(dest, "wb") as out:\n'
                '                    shutil.copyfileobj(src, out)\n'
                '                count += 1',
                '                usb_safety.safe_write_bytes(usb, "/".join(parts), zf.read(info))\n'
                '                count += 1',
            ),
            (
                "action_x360_badupdate_usb delegate to usb_safety.build_badupdate_stick",
                '    def action_x360_badupdate_usb(self, data: dict):\n'
                '        """Make the Bad Update stick from the user\'s own downloads (README "Bad Update", step 2), on any system."""\n'
                '        self.save_cfg(data)\n'
                '        usb = self.x360_usb_root()\n'
                '        fs = usb_filesystem(usb)\n'
                '        if fs and fs not in ("vfat", "msdos", "fat", "fat32", "FAT32"):\n'
                '            raise ValueError(f"The stick is {fs}, not FAT32. Format it on the 360 first (README: Bad Update, step 2.1: "\n'
                '                             "Settings > System > Storage, pick the stick, Y, Format), then plug it into this PC again.")\n'
                '        sources = self._bu_sources()\n'
                '        if not sources:\n'
                '            raise ValueError("x360/badupdate/ is empty. Download the files its ABOUT.md lists into it first.")\n'
                '        is_e = str(self.cfg.get("x360_is_e", "")).strip() in ("1", "true", "yes")\n'
                '        self.run_bg(lambda: self._x360_badupdate_copy(usb, sources, is_e))  # big copies: off the window\'s thread',
                '    def action_x360_badupdate_usb(self, data: dict):\n'
                '        """Make the Bad Update stick from the user\'s own downloads (README "Bad Update", step 2), on any system."""\n'
                '        self.save_cfg(data)\n'
                '        usb = self.x360_usb_root(require_fat32=True)\n'
                '        is_e = str(self.cfg.get("x360_is_e", "")).strip() in ("1", "true", "yes")\n'
                '        self.run_bg(\n'
                '            lambda: usb_safety.build_badupdate_stick(\n'
                '                usb, BADUPDATE_DIR, is_360_e=is_e, work_dir=WORK_DIR, log=self.log\n'
                '            )\n'
                '        )',
            ),
        ],
        oracle / "x360" / "source" / "main.c": [
            (
                "increase OUT_CAP and hdr size for /ops-list",
                '#define MAX_CONN 4\n'
                '#define REQ_CAP (ORACLE_MAX_BATCH * ORACLE_REC_SIZE + 4096)',
                '#define MAX_CONN 4\n'
                '#define REQ_CAP (ORACLE_MAX_BATCH * ORACLE_REC_SIZE + 4096)\n'
                '#define OUT_CAP (256 * 1024) /* holds GET /ops-list for all 1,152 Xbox 360 ops */',
            ),
            (
                "expand conn_t hdr and out buffers",
                '    char hdr[384];\n'
                '    size_t hdr_len, hdr_sent;\n'
                '    size_t out_len, out_sent;\n'
                '    uint8_t req[REQ_CAP + 1];\n'
                '    uint8_t out[REQ_CAP];',
                '    char hdr[512];\n'
                '    size_t hdr_len, hdr_sent;\n'
                '    size_t out_len, out_sent;\n'
                '    uint8_t req[REQ_CAP + 1];\n'
                '    uint8_t out[OUT_CAP];',
            ),
            (
                "expand link_reply_buf",
                'static uint8_t link_reply_buf[REQ_CAP + 512];',
                'static uint8_t link_reply_buf[OUT_CAP + 512];',
            ),
            (
                "expand bt_reply_buf",
                'static uint8_t bt_reply_buf[REQ_CAP + 512];',
                'static uint8_t bt_reply_buf[OUT_CAP + 512];',
            ),
            (
                "reply() avoid silent 0-byte 200 OK",
                '    const char *st = status == 200 ? "OK" : status == 204 ? "No Content" : status == 401 ? "Unauthorized" : status == 403 ? "Forbidden" :\n'
                '        status == 404 ? "Not Found" : status == 411 ? "Length Required" :\n'
                '        status == 413 ? "Payload Too Large" : status == 429 ? "Too Many Requests" : "Bad Request";\n'
                '    if (len > sizeof(c->out)) len = 0;\n'
                '    memcpy(c->out, body, len);',
                '    if (len > sizeof(c->out)) {\n'
                '        static const char over[] = "{\\"error\\":\\"Response too large for console buffer\\"}";\n'
                '        status = 500;\n'
                '        ctype = "application/json";\n'
                '        body = over;\n'
                '        len = sizeof(over) - 1;\n'
                '    }\n'
                '    const char *st = status == 200 ? "OK" : status == 204 ? "No Content" : status == 401 ? "Unauthorized" : status == 403 ? "Forbidden" :\n'
                '        status == 404 ? "Not Found" : status == 411 ? "Length Required" :\n'
                '        status == 413 ? "Payload Too Large" : status == 429 ? "Too Many Requests" : status == 500 ? "Internal Server Error" : "Bad Request";\n'
                '    memcpy(c->out, body, len);',
            ),
            (
                "clamp hdr_len after snprintf",
                '    c->hdr_len = h > 0 ? (size_t)h : 0;',
                '    c->hdr_len = (h <= 0) ? 0 : ((size_t)h >= sizeof(c->hdr) ? sizeof(c->hdr) - 1 : (size_t)h);',
            ),
            (
                "poll_pads() zero-initialize controller_data_s and skip disconnected ports",
                '    for (int p = 0; p < 4; p++) {\n'
                '        struct controller_data_s c;\n'
                '        if (get_controller_data(&c, p)) tvui_seen(&ui, TVUI_DEV_PAD);',
                '    for (int p = 0; p < 4; p++) {\n'
                '        struct controller_data_s c;\n'
                '        memset(&c, 0, sizeof(c));\n'
                '        if (!get_controller_data(&c, p)) { old_btn[p] = 0; continue; }\n'
                '        tvui_seen(&ui, TVUI_DEV_PAD);',
            ),
        ],
        oracle / "oracle" / "oracle_common.c": [
            (
                "auth_slot() do not evict actively locked-out slots",
                '    /* Never evict an address that is locked out right now. */\n'
                '    for (int i = 0; i < AUTH_SLOTS; i++) {\n'
                '        auth_slot_t *a = &auth_slots[i];\n'
                '        if (a->fails == 0 && (a->until_ms == 0 || (int32_t)(now_ms - a->until_ms) >= 0)) { oldest = a; break; }\n'
                '    }\n'
                '    memset(oldest, 0, sizeof(*oldest));',
                '    /* Never evict an address that is locked out right now. */\n'
                '    auth_slot_t *free_slot = NULL;\n'
                '    for (int i = 0; i < AUTH_SLOTS; i++) {\n'
                '        auth_slot_t *a = &auth_slots[i];\n'
                '        if (a->fails == 0 && (a->until_ms == 0 || (int32_t)(now_ms - a->until_ms) >= 0)) { free_slot = a; break; }\n'
                '    }\n'
                '    if (free_slot) oldest = free_slot;\n'
                '    else if (oldest->until_ms && (int32_t)(now_ms - oldest->until_ms) < 0) return oldest;\n'
                '    memset(oldest, 0, sizeof(*oldest));',
            ),
            (
                "json_get_fbits() preserve exact f32 hex sNaN and denormal bits",
                '    if (tmp[0] == \'0\' && (tmp[1] == \'x\' || tmp[1] == \'X\') && strlen(tmp) == 18) {\n'
                '        uint8_t raw[8];\n'
                '        if (parse_hex_any(tmp, raw, 8) != 8) return -1;\n'
                '        *bits = be64_load(raw);\n'
                '        return 1;\n'
                '    }',
                '    if (tmp[0] == \'0\' && (tmp[1] == \'x\' || tmp[1] == \'X\')) {\n'
                '        size_t tlen = strlen(tmp);\n'
                '        if (tlen == 18) {\n'
                '            uint8_t raw[8];\n'
                '            if (parse_hex_any(tmp, raw, 8) != 8) return -1;\n'
                '            *bits = be64_load(raw);\n'
                '            return 1;\n'
                '        }\n'
                '#ifndef ORACLE_HELPERS_ONLY\n'
                '        if (tlen == 10) {\n'
                '            uint8_t raw[4];\n'
                '            if (parse_hex_any(tmp, raw, 4) != 4) return -1;\n'
                '            *bits = oracle_f32_to_f64_bits(be32_load(raw));\n'
                '            return 1;\n'
                '        }\n'
                '#endif\n'
                '    }',
            ),
        ],
        oracle / "tools" / "oracle_client.py": [
            (
                "route mixed batches containing any MEM op to /exec-mem",
                '        if cases and self.ops[self.index[cases[0]["key"]]].cls & T.MEM:\n'
                '            return self.run_mem(cases)',
                '        if any(self.ops[self.index[c["key"]]].cls & T.MEM for c in cases):\n'
                '            return self.run_mem(cases)',
            ),
        ],
        oracle / "tools" / "bt_bridge.py": [
            (
                "import subprocess in bt_bridge.py",
                'import socket\n'
                'import struct',
                'import socket\n'
                'import struct\n'
                'import subprocess',
            ),
            (
                "exact f32_to_f64_bits widening in f64_bits() to match oracle_common.c",
                '        if len(h) == 8:\n'
                '            f = struct.unpack(">f", bytes.fromhex(h))[0]\n'
                '            return struct.unpack(">Q", struct.pack(">d", f))[0]',
                '        if len(h) == 8:\n'
                '            w = int(h, 16)\n'
                '            sign = (w >> 31) << 63\n'
                '            e, m = (w >> 23) & 0xFF, w & 0x7FFFFF\n'
                '            if e == 0xFF:\n'
                '                return sign | (0x7FF << 52) | (m << 29)\n'
                '            if e == 0:\n'
                '                if m == 0:\n'
                '                    return sign\n'
                '                e = 1\n'
                '                while not (m & 0x800000):\n'
                '                    m <<= 1\n'
                '                    e -= 1\n'
                '                m &= 0x7FFFFF\n'
                '            return sign | ((e - 127 + 1023) << 52) | (m << 29)',
            ),
            (
                "guard field index bounds in Oracle.sweep()",
                '        if None in (seed, start, count) or index >= len(self.ops):',
                '        if None in (seed, start, count) or index >= len(self.ops) or field >= len(names):',
            ),
            (
                "guard invalid Content-Length in do_POST()",
                '            n = int(self.headers.get("Content-Length") or 0)',
                '            try:\n'
                '                n = int(self.headers.get("Content-Length") or 0)\n'
                '            except ValueError:\n'
                '                return self._send(400, b\'{"error":"Invalid Content-Length"}\')',
            ),
            (
                "replace root os.system(btmgmt) with subprocess.run",
                '        os.system(f"btmgmt --index {self.adapter.replace(\'hci\', \'\')} class 5 64 >/dev/null 2>&1")',
                '        try:\n'
                '            subprocess.run(\n'
                '                ["btmgmt", "--index", self.adapter.replace("hci", ""), "class", "5", "64"],\n'
                '                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,\n'
                '            )\n'
                '        except (OSError, subprocess.SubprocessError):\n'
                '            pass',
            ),
        ],
        oracle / "tools" / "usb_bridge.py": [
            (
                "mark bridge dead on OSError during _flush_input()",
                '        while select.select([self.fd], [], [], 0)[0]:\n'
                '            try:\n'
                '                if not (self.sock.recv(65536) if self.sock else os.read(self.fd, 65536)):\n'
                '                    break\n'
                '            except BlockingIOError:\n'
                '                break',
                '        while select.select([self.fd], [], [], 0)[0]:\n'
                '            try:\n'
                '                if not (self.sock.recv(65536) if self.sock else os.read(self.fd, 65536)):\n'
                '                    self.dead = True\n'
                '                    raise LinkError("serial port closed")\n'
                '            except BlockingIOError:\n'
                '                break\n'
                '            except OSError as e:\n'
                '                self.dead = True\n'
                '                raise LinkError(f"serial read failed: {e}") from e',
            ),
        ],
        oracle / "ps3_builder_web.py": [
            (
                "mask PS3 api_key input",
                '<div class="inline"><input id="api_key"><button type="button" onclick="randKey()">Random</button></div>',
                '<div class="inline"><input id="api_key" type="password" autocomplete="off"><button type="button" onclick="randKey()">Random</button></div>',
            ),
            (
                "mask Xbox 360 x360_key input",
                '<div class="inline"><input id="x360_key"><button type="button" onclick="randKey360()">Random</button></div>',
                '<div class="inline"><input id="x360_key" type="password" autocomplete="off"><button type="button" onclick="randKey360()">Random</button></div>',
            ),
            (
                "require confirmation before USB writes in Web UI",
                '      <button onclick="runAction(\'/api/x360_softmod_usb\')">First time: put Peer Pressure on the USB stick</button>\n'
                '      <button onclick="runAction(\'/api/x360_badupdate_usb\')">Or: make the Bad Update stick (from x360/badupdate/)</button>\n'
                '      <button class="pu" onclick="runAction(\'/api/x360_deploy\')">C. Copy to USB as xenon.elf</button>',
                '      <button onclick="usbAction(\'/api/x360_softmod_usb\', \'Put Peer Pressure installer on\')">First time: put Peer Pressure on the USB stick</button>\n'
                '      <button onclick="usbAction(\'/api/x360_badupdate_usb\', \'Write Bad Update files to\')">Or: make the Bad Update stick (from x360/badupdate/)</button>\n'
                '      <button class="pu" onclick="usbAction(\'/api/x360_deploy\', \'Copy xenon.elf to\')">C. Copy to USB as xenon.elf</button>',
            ),
            (
                "add usbAction confirm helper in Web UI",
                'async function runAction(path, extra) {\n'
                '  await apiPost(path, Object.assign(gatherCfg(), extra || {}));\n'
                '  pollState();\n'
                '}',
                'async function runAction(path, extra) {\n'
                '  await apiPost(path, Object.assign(gatherCfg(), extra || {}));\n'
                '  pollState();\n'
                '}\n'
                'async function usbAction(path, label) {\n'
                '  const cfg = gatherCfg();\n'
                '  if (!cfg.x360_usb) { alert(\'Set the 360 USB folder first.\'); return; }\n'
                '  if (!confirm(label + \' USB stick:\\n\\n\' + cfg.x360_usb + \'\\n\\nMake sure this is your FAT32 Xbox 360 USB stick.\')) return;\n'
                '  await runAction(path);\n'
                '}',
            ),
        ],
        oracle / "ps3_builder_gui.py": [
            (
                "import is_lan_ipv4 in ps3_builder_gui.py",
                'from ps3_oracle_core import BT_ADDR_RE, LOCAL_STATE, BuilderBackend, ensure_local_state_dirs, new_api_key',
                'from ps3_oracle_core import BT_ADDR_RE, LOCAL_STATE, BuilderBackend, ensure_local_state_dirs, is_lan_ipv4, new_api_key',
            ),
            (
                "guard status_loop against unexpected exceptions",
                '                st = self.b.console_status(which)',
                '                try:\n'
                '                    st = self.b.console_status(which)\n'
                '                except Exception:\n'
                '                    st = {"state": "offline", "ident": self.b.console_ident(which)}',
            ),
            (
                "remove outdated TV-screen key hint",
                '            messagebox.showwarning("Wrong key", "A console answered but didn\'t accept the key in Settings.\\n\\n"\n'
                '                                   "The key is built into the console program: copy it from the program\'s "\n'
                '                                   "TV screen, or rebuild and reinstall.", parent=self.root)',
                '            messagebox.showwarning("Wrong key", "A console answered but didn\'t accept the key in Settings.\\n\\n"\n'
                '                                   "The key is built into the console program and never shown on the TV: "\n'
                '                                   "rebuild and reinstall the console program.", parent=self.root)',
            ),
            (
                "confirm USB writes in desktop wizard",
                '            self.busy_button(box, "Put Peer Pressure on the stick (first time only)",\n'
                '                             self.act(self.b.action_x360_softmod_usb)).pack(anchor="w", pady=(8, 0))\n'
                '            tk.Checkbutton(box, text="This 360 is a 360 E (for the Bad Update stick)", variable=self.x360_is_e,\n'
                '                           bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG\n'
                '                           ).pack(anchor="w", pady=(8, 0))\n'
                '            self.busy_button(box, "Or: make the Bad Update stick (from x360/badupdate/)",\n'
                '                             self.act(self.b.action_x360_badupdate_usb)).pack(anchor="w", pady=(4, 0))\n'
                '            self.busy_button(box, "Copy to USB stick", self.act(self.b.action_x360_deploy), GREEN\n'
                '                             ).pack(anchor="w", pady=(8, 0))',
                '            def confirm_usb(title, fn):\n'
                '                def go():\n'
                '                    stick = self.v["x360_usb"].get().strip()\n'
                '                    if not stick:\n'
                '                        messagebox.showerror("Pick a USB stick", "Set the USB stick folder in Settings first.", parent=self.root)\n'
                '                        return\n'
                '                    if messagebox.askyesno(title, f"{title} on this FAT32 USB stick?\\n\\n{stick}", parent=self.root):\n'
                '                        self.run(fn, self.cfg())\n'
                '                return go\n'
                '            self.busy_button(box, "Put Peer Pressure on the stick (first time only)",\n'
                '                             confirm_usb("Put Peer Pressure on stick", self.b.action_x360_softmod_usb)).pack(anchor="w", pady=(8, 0))\n'
                '            tk.Checkbutton(box, text="This 360 is a 360 E (for the Bad Update stick)", variable=self.x360_is_e,\n'
                '                           bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG\n'
                '                           ).pack(anchor="w", pady=(8, 0))\n'
                '            self.busy_button(box, "Or: make the Bad Update stick (from x360/badupdate/)",\n'
                '                             confirm_usb("Make the Bad Update stick", self.b.action_x360_badupdate_usb)).pack(anchor="w", pady=(4, 0))\n'
                '            self.busy_button(box, "Copy to USB stick", confirm_usb("Copy xenon.elf to stick", self.b.action_x360_deploy), GREEN\n'
                '                             ).pack(anchor="w", pady=(8, 0))',
            ),
            (
                "validate LAN IPv4 before webbrowser.open",
                '        if self.use_ps3.get():\n'
                '            button(row2, "Open PS3 page", lambda: webbrowser.open(\n'
                '                f"http://{self.v[\'ps3_ip\'].get()}:{self.v[\'port\'].get()}/")).pack(side="left", padx=(0, 8))\n'
                '        if self.use_360.get():\n'
                '            button(row2, "Open 360 page", lambda: webbrowser.open(\n'
                '                f"http://{self.v[\'x360_ip\'].get()}:{self.v[\'x360_port\'].get()}/")).pack(side="left", padx=(0, 8))',
                '        def open_console_page(ip_key, port_key):\n'
                '            ip, port = self.v[ip_key].get().strip(), self.v[port_key].get().strip()\n'
                '            if not is_lan_ipv4(ip) or not port.isdigit() or not (1024 <= int(port) <= 65535):\n'
                '                messagebox.showwarning("Invalid address", "Enter a private LAN IPv4 address and valid port first.", parent=self.root)\n'
                '                return\n'
                '            webbrowser.open(f"http://{ip}:{port}/")\n'
                '        if self.use_ps3.get():\n'
                '            button(row2, "Open PS3 page", lambda: open_console_page("ps3_ip", "port")).pack(side="left", padx=(0, 8))\n'
                '        if self.use_360.get():\n'
                '            button(row2, "Open 360 page", lambda: open_console_page("x360_ip", "x360_port")).pack(side="left", padx=(0, 8))',
            ),
        ],
        # -------------------- garlic_queue --------------------
        gq / "consoles_tab.py": [
            (
                "PS3 copy_to_usb EFI and FAT32 validation",
                '        target = Path(stick) / "ps3-math-node.pkg"\n'
                '        try:\n'
                '            import shutil\n'
                '            shutil.copyfile(pkg, target)\n'
                '        except OSError as e:\n'
                '            show(f"[FAIL] Couldn\'t copy to the stick: {e}")\n'
                '            return',
                '        try:\n'
                '            import importlib.util\n'
                '            sf = consoles.oracle_folder(current_settings()) / "x360_usb_safety.py"\n'
                '            spec = importlib.util.spec_from_file_location("gq_usb_safety", sf)\n'
                '            usb_safety = importlib.util.module_from_spec(spec)\n'
                '            spec.loader.exec_module(usb_safety)\n'
                '            safe_stick, _ = usb_safety.validate_usb_stick(stick, require_fat32=True, check_xell=False)\n'
                '            target = usb_safety.safe_copy_file(pkg, safe_stick, "ps3-math-node.pkg")\n'
                '        except (ValueError, OSError) as e:\n'
                '            show(f"[FAIL] Refused or couldn\'t copy to the stick: {e}")\n'
                '            return',
            ),
            (
                "add confirm dialog to Make the Bad Update stick button",
                '    step_button(easy360, "Or first: make the Bad Update stick (from x360/badupdate/)",\n'
                '                lambda: start("Make the Bad Update stick", badupdate_stick)).grid(row=4, column=0, sticky="w",\n'
                '                                                                                  pady=(4, 2))',
                '    step_button(easy360, "Or first: make the Bad Update stick (from x360/badupdate/)",\n'
                '                lambda: start(\n'
                '                    "Make the Bad Update stick",\n'
                '                    badupdate_stick,\n'
                '                    confirm=f"Write the Bad Update files to this FAT32 USB stick?\\n\\n{fields[\'x360_usb\'].get().strip() or \'(no stick picked yet)\'}\\n\\nNothing on the stick is deleted.",\n'
                '                )).grid(row=4, column=0, sticky="w", pady=(4, 2))',
            ),
            (
                "disable 360 E Checkbutton when Xbox 360 is unticked",
                '                if isinstance(w, (ttk.Entry, ttk.Button)):\n'
                '                    w.state(["!disabled"] if on else ["disabled"])\n'
                '                for inner in w.winfo_children():\n'
                '                    if isinstance(inner, (ttk.Entry, ttk.Button)):\n'
                '                        inner.state(["!disabled"] if on else ["disabled"])',
                '                if isinstance(w, (ttk.Entry, ttk.Button, ttk.Checkbutton)):\n'
                '                    w.state(["!disabled"] if on else ["disabled"])\n'
                '                for inner in w.winfo_children():\n'
                '                    if isinstance(inner, (ttk.Entry, ttk.Button, ttk.Checkbutton)):\n'
                '                        inner.state(["!disabled"] if on else ["disabled"])',
            ),
            (
                "pass check_webman=(which == 'ps3') to consoles.why_silent",
                '                    st = dict(st, state=consoles.why_silent(ident[0], ident[1]))',
                '                    st = dict(st, state=consoles.why_silent(ident[0], ident[1], check_webman=(which == "ps3")))',
            ),
        ],
        gq / "consoles.py": [
            (
                "only probe webMAN MOD port 80 for PS3",
                'def why_silent(host, port, port_open=None):',
                'def why_silent(host, port, port_open=None, check_webman=True):',
            ),
            (
                "gate port 80 probe on check_webman",
                '    if port != 80 and port_open(str(address), 80):\n'
                '        return "app-closed"',
                '    if check_webman and port != 80 and port_open(str(address), 80):\n'
                '        return "app-closed"',
            ),
            (
                "pass check_webman=(which == 'ps3') in console_status",
                '        return {"state": why_silent(parts.hostname or "", parts.port or 80, port_open=port_open)}',
                '        return {"state": why_silent(parts.hostname or "", parts.port or 80, port_open=port_open, check_webman=(which == "ps3"))}',
            ),
            (
                "add x360_is_e to SETTING_KEYS",
                'SETTING_KEYS = ("ps3_ip", "port", "ftp_user", "ftp_pass", "x360_ip", "x360_port", "x360_usb", "use_ps3", "use_360")',
                'SETTING_KEYS = ("ps3_ip", "port", "ftp_user", "ftp_pass", "x360_ip", "x360_port", "x360_usb", "use_ps3", "use_360", "x360_is_e")',
            ),
        ],
        gq / "find_servers.py": [
            (
                "include planned server custom ports in find() scan",
                '    ports = sorted(set(PORTS) | {host_port(s.base_url)[1] for _, s in set_up_servers(settings)})',
                '    ports = sorted(\n'
                '        set(PORTS)\n'
                '        | {host_port(s.base_url)[1] for _, s in set_up_servers(settings)}\n'
                '        | {host_port(s.base_url)[1] for _, s in planned_with_key(settings)}\n'
                '    )',
            ),
        ],
        gq / "schedules_tab.py": [
            (
                "use O_NOFOLLOW when reading test request file in withdraw_test",
                '    try:\n'
                '        with open(path, "rb") as f:\n'
                '            head = f.read(200).decode("utf-8", errors="replace")',
                '    try:\n'
                '        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)\n'
                '        fd = os.open(path, flags)\n'
                '        with os.fdopen(fd, "rb") as f:\n'
                '            head = f.read(200).decode("utf-8", errors="replace")',
            ),
        ],
        gq / "queue.py": [
            (
                "fix triage task kind check ('triage', not 'log_triage') so thinking turns off",
                '                quick = job["kind"] == "log_triage" and not job.get("reasoning_effort")',
                '                quick = job["kind"] in ("triage", "log_triage") and not job.get("reasoning_effort")',
            ),
            (
                "reset self.retry_after on successful step",
                '            job["error"], job["fails"] = None, 0\n'
                '            self.unavailable = 0',
                '            job["error"], job["fails"] = None, 0\n'
                '            self.unavailable = 0\n'
                '            self.retry_after = None',
            ),
            (
                "protect steps[0] increment inside guard lock in _run_parallel",
                '            finally:\n'
                '                with guard:\n'
                '                    busy.discard(job["id"])\n'
                '            steps[0] += 1\n'
                '            if max_steps and steps[0] >= max_steps:\n'
                '                stop.set()',
                '            finally:\n'
                '                with guard:\n'
                '                    busy.discard(job["id"])\n'
                '                    steps[0] += 1\n'
                '                    if max_steps and steps[0] >= max_steps:\n'
                '                        stop.set()',
            ),
        ],
        gq / "pool.py": [
            (
                "Member.fits() honor reasoning_effort flipping enable_thinking",
                '    def fits(self, messages, max_tokens, enable_thinking):\n'
                '        try:\n'
                '            self.client.check_size(messages, self.client.reply_tokens(max_tokens, enable_thinking))\n'
                '            return True\n'
                '        except PromptTooLarge:\n'
                '            return False',
                '    def fits(self, messages, max_tokens, enable_thinking, reasoning_effort=None):\n'
                '        switch = self.s.enable_thinking if enable_thinking is None else enable_thinking\n'
                '        if enable_thinking is None and reasoning_effort and self.s.enable_thinking:\n'
                '            switch = "off" if reasoning_effort == "none" else "on"\n'
                '        try:\n'
                '            self.client.check_size(messages, self.client.reply_tokens(max_tokens, switch))\n'
                '            return True\n'
                '        except PromptTooLarge:\n'
                '            return False',
            ),
            (
                "Member.remember() atomic write to avoid torn .health reads",
                '    def remember(self, on):\n'
                '        try:\n'
                '            self._health_file.write_text(f"{\'on\' if on else \'off\'} {time.time():.0f}\\n", encoding="ascii")\n'
                '        except OSError:\n'
                '            pass',
                '    def remember(self, on):\n'
                '        try:\n'
                '            tmp = self._health_file.with_name(f".{self._health_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")\n'
                '            tmp.write_text(f"{\'on\' if on else \'off\'} {time.time():.0f}\\n", encoding="ascii")\n'
                '            os.replace(tmp, self._health_file)\n'
                '        except OSError:\n'
                '            pass',
            ),
            (
                "Member.thermal() atomic write to avoid torn .thermal reads",
                '        try:\n'
                '            self._thermal_file.write_text(json.dumps(dict(state, _asked=time.time(), **track)), encoding="utf-8")\n'
                '        except OSError:\n'
                '            pass',
                '        try:\n'
                '            tmp = self._thermal_file.with_name(f".{self._thermal_file.name}.{os.getpid()}.{threading.get_ident()}.tmp")\n'
                '            tmp.write_text(json.dumps(dict(state, _asked=time.time(), **track)), encoding="utf-8")\n'
                '            os.replace(tmp, self._thermal_file)\n'
                '        except OSError:\n'
                '            pass',
            ),
            (
                "ServerPool.check_size() succeed if ANY paired server fits (don't reject on smaller main server)",
                '    def check_size(self, messages, max_reply_tokens=None):\n'
                '        return self.client.check_size(messages, max_reply_tokens)',
                '    def check_size(self, messages, max_reply_tokens=None):\n'
                '        usable = [m for m in self.members if not m.unpaired] or self.members\n'
                '        last_err = None\n'
                '        for m in usable:\n'
                '            try:\n'
                '                return m.client.check_size(messages, max_reply_tokens)\n'
                '            except PromptTooLarge as e:\n'
                '                last_err = e\n'
                '        if last_err is not None:\n'
                '            raise last_err\n'
                '        return self.client.check_size(messages, max_reply_tokens)',
            ),
            (
                "ServerPool.chat() pass reasoning_effort to fits() and check usable[0] on PromptTooLarge",
                '        candidates = [m for m in usable if m.fits(messages, max_tokens, enable_thinking)]\n'
                '        if not candidates:\n'
                '            # Too big everywhere: the first server\'s own size check says by how much.\n'
                '            self.client.check_size(messages, self.client.reply_tokens(max_tokens, enable_thinking))\n'
                '            raise PromptTooLarge(0, 0)',
                '        candidates = [m for m in usable if m.fits(messages, max_tokens, enable_thinking, reasoning_effort)]\n'
                '        if not candidates:\n'
                '            # Too big everywhere: the first usable server\'s own size check says by how much.\n'
                '            usable[0].client.check_size(messages, usable[0].client.reply_tokens(max_tokens, enable_thinking))\n'
                '            raise PromptTooLarge(0, 0)',
            ),
            (
                "ServerPool._cross_checked() pass reasoning_effort to fits()",
                '        others = [m for m in self.members if m is not first and not m.unpaired\n'
                '                  and m.fits(hinted, kw.get("max_tokens"), kw.get("enable_thinking"))]',
                '        others = [m for m in self.members if m is not first and not m.unpaired\n'
                '                  and m.fits(hinted, kw.get("max_tokens"), kw.get("enable_thinking"), kw.get("reasoning_effort"))]',
            ),
        ],
        gq / "client.py": [
            (
                "do not permanently cache fallback_context_tokens when server was unreachable",
                '        self._context = int(found) if found else self.s.fallback_context_tokens\n'
                '        return self._context',
                '        if found:\n'
                '            self._context = int(found)\n'
                '            return self._context\n'
                '        return self.s.fallback_context_tokens',
            ),
            (
                "handle None or list message content in Client.check_size()",
                '        text = "".join(m.get("content", "") for m in messages)',
                '        parts = []\n'
                '        for m in messages:\n'
                '            c = m.get("content")\n'
                '            if isinstance(c, list):\n'
                '                parts.append(" ".join(p.get("text", "") for p in c if isinstance(p, dict)))\n'
                '            elif c:\n'
                '                parts.append(str(c))\n'
                '        text = "".join(parts)',
            ),
        ],
        gq / "crosscheck.py": [
            (
                "import threading and add _LOCK and POLARITY words in crosscheck.py",
                'import re\n'
                'import time',
                'import re\n'
                'import threading\n'
                'import time\n'
                '\n'
                '_LOCK = threading.Lock()\n'
                'POLARITY = frozenset({\n'
                '    "yes", "no", "true", "false", "valid", "invalid", "pass", "passed", "fail", "failed",\n'
                '    "not", "none", "never", "always", "signed", "unsigned", "big", "little", "same", "different",\n'
                '})',
            ),
            (
                "reject opposite polarity words even when numbers match in agree()",
                '    na, nb = _numbers(fa), _numbers(fb)\n'
                '    if na or nb:\n'
                '        return na == nb',
                '    na, nb = _numbers(fa), _numbers(fb)\n'
                '    if na or nb:\n'
                '        if na != nb:\n'
                '            return False\n'
                '        pa = {w for w in _words(NUMBER.sub(" ", fa)).split() if w in POLARITY}\n'
                '        pb = {w for w in _words(NUMBER.sub(" ", fb)).split() if w in POLARITY}\n'
                '        if pa and pb and pa != pb:\n'
                '            return False\n'
                '        return True',
            ),
            (
                "thread-safe locking and thread-unique temp file in crosscheck.record()",
                '        path = Path(folder) / FILE\n'
                '        try:\n'
                '            data = json.loads(path.read_text(encoding="utf-8"))\n'
                '        except (OSError, ValueError):\n'
                '            data = {}\n'
                '        one = data.setdefault(server, {"agreed": 0, "overruled": 0, "disputed": 0, "unchecked": 0})\n'
                '        one[outcome] = int(one.get(outcome, 0)) + 1\n'
                '        one["last"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())\n'
                '        path.parent.mkdir(parents=True, exist_ok=True)\n'
                '        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")\n'
                '        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")\n'
                '        os.replace(tmp, path)',
                '        with _LOCK:\n'
                '            path = Path(folder) / FILE\n'
                '            try:\n'
                '                data = json.loads(path.read_text(encoding="utf-8"))\n'
                '            except (OSError, ValueError):\n'
                '                data = {}\n'
                '            one = data.setdefault(server, {"agreed": 0, "overruled": 0, "disputed": 0, "unchecked": 0})\n'
                '            one[outcome] = int(one.get(outcome, 0)) + 1\n'
                '            one["last"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())\n'
                '            path.parent.mkdir(parents=True, exist_ok=True)\n'
                '            tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")\n'
                '            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")\n'
                '            os.replace(tmp, path)',
            ),
        ],
        gq / "mcp_server.py": [
            (
                "validate required op and normalize scalar imm in tool_oracle_exec",
                '    def tool_oracle_exec(self, args):\n'
                '        operands = args.get("operands") or {}\n'
                '        if not isinstance(operands, dict):\n'
                '            raise ValueError("operands must be an object, such as {\\"fb\\": \\"0x3ff8000000000000\\"}")\n'
                '        extra = ["--op", str(args["op"]), "--operands", json.dumps(operands)]\n'
                '        if args.get("imm"):\n'
                '            extra += ["--imm", ",".join(str(int(x)) for x in args["imm"])]\n'
                '        return self._oracle("exec", extra, on=args.get("console") or None)',
                '    def tool_oracle_exec(self, args):\n'
                '        op = self._text_arg(args, "op", required=True)\n'
                '        operands = args.get("operands") or {}\n'
                '        if not isinstance(operands, dict):\n'
                '            raise ValueError("operands must be an object, such as {\\"fb\\": \\"0x3ff8000000000000\\"}")\n'
                '        extra = ["--op", op, "--operands", json.dumps(operands)]\n'
                '        imm = args.get("imm")\n'
                '        if imm is not None and imm != []:\n'
                '            if isinstance(imm, (int, str)):\n'
                '                imm = [imm]\n'
                '            if not isinstance(imm, list):\n'
                '                raise ValueError("imm must be a list of integers, e.g. [4]")\n'
                '            extra += ["--imm", ",".join(str(int(x)) for x in imm)]\n'
                '        return self._oracle("exec", extra, on=args.get("console") or None)',
            ),
            (
                "validate required op in tool_oracle_compare and tool_oracle_sweep",
                '    def tool_oracle_compare(self, args):\n'
                '        cases = int(args.get("cases") or 200)\n'
                '        if not 1 <= cases <= 5000:\n'
                '            raise ValueError("cases must be 1..5000")\n'
                '        return self._oracle("compare", ["--op", str(args["op"]), "--cases", str(cases)], on="both")\n'
                '\n'
                '    def tool_oracle_sweep(self, args):\n'
                '        extra = ["--op", str(args["op"]), "--count", str(int(args.get("count") or 1 << 20))]',
                '    def tool_oracle_compare(self, args):\n'
                '        op = self._text_arg(args, "op", required=True)\n'
                '        cases = int(args.get("cases") or 200)\n'
                '        if not 1 <= cases <= 5000:\n'
                '            raise ValueError("cases must be 1..5000")\n'
                '        return self._oracle("compare", ["--op", op, "--cases", str(cases)], on="both")\n'
                '\n'
                '    def tool_oracle_sweep(self, args):\n'
                '        op = self._text_arg(args, "op", required=True)\n'
                '        extra = ["--op", op, "--count", str(int(args.get("count") or 1 << 20))]',
            ),
            (
                "leave 24-token per-message headroom in tool_ask_model helper budget",
                '                        budget_chars=int(self.client.prompt_budget(None) * self.s.chars_per_token))',
                '                        budget_chars=max(0, int((self.client.prompt_budget(None) - 24) * self.s.chars_per_token)))',
            ),
        ],
        gq / "config.py": [
            (
                "atomic write in set_value_in_file",
                '    path.parent.mkdir(parents=True, exist_ok=True)\n'
                '    path.write_text("\\n".join(l for l in lines) + "\\n", encoding="utf-8")\n'
                '    return path\n'
                '\n'
                '\n'
                'def set_server_value_in_file(path, server, key, value):',
                '    path.parent.mkdir(parents=True, exist_ok=True)\n'
                '    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")\n'
                '    tmp.write_text("\\n".join(l for l in lines) + "\\n", encoding="utf-8")\n'
                '    os.replace(tmp, path)\n'
                '    return path\n'
                '\n'
                '\n'
                'def set_server_value_in_file(path, server, key, value):',
            ),
            (
                "atomic write in set_server_value_in_file",
                '    path.parent.mkdir(parents=True, exist_ok=True)\n'
                '    path.write_text("\\n".join(lines) + "\\n", encoding="utf-8")\n'
                '    return path',
                '    path.parent.mkdir(parents=True, exist_ok=True)\n'
                '    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")\n'
                '    tmp.write_text("\\n".join(lines) + "\\n", encoding="utf-8")\n'
                '    os.replace(tmp, path)\n'
                '    return path',
            ),
        ],
        gq / "keys.py": [
            (
                "PID-scoped O_NOFOLLOW temp key file with cleanup on error",
                '    tmp = path.with_name(path.name + ".new")\n'
                '    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n'
                '    with os.fdopen(fd, "w", encoding="utf-8") as f:\n'
                '        f.write(key + "\\n")\n'
                '    os.replace(tmp, path)',
                '    tmp = path.with_name(f"{path.name}.{os.getpid()}.new")\n'
                '    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)\n'
                '    try:\n'
                '        fd = os.open(tmp, flags, 0o600)\n'
                '        with os.fdopen(fd, "w", encoding="utf-8") as f:\n'
                '            f.write(key + "\\n")\n'
                '        os.replace(tmp, path)\n'
                '    except BaseException:\n'
                '        tmp.unlink(missing_ok=True)\n'
                '        raise',
            ),
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply the remaining audit patches inside garlic-queue-release/ (skips already-patched files).")
    ap.add_argument("target", nargs="?", type=Path, default=HERE, help="Folder containing the copied files (default: this folder)")
    ap.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    args = ap.parse_args(argv)

    root = args.target.expanduser().resolve()
    if not (root / "console-oracle").is_dir() or not (root / "garlic_queue").is_dir():
        print(f"[ERROR] {root} is missing console-oracle/ or garlic_queue/.", file=sys.stderr)
        return 1

    stamp = time.strftime("%Y%m%d-%H%M%S")
    total_applied = 0
    total_warnings = 0
    for target, reps in build_patch_plan(root).items():
        applied, _already, warnings = patch_file(target, reps, dry_run=args.dry_run, stamp=stamp)
        total_applied += applied
        total_warnings += len(warnings)

    print(f"\nDone ({'DRY RUN' if args.dry_run else 'PATCHED'}): {total_applied} patch(es), {total_warnings} warning(s).")
    if not args.dry_run:
        print("Next: run `python3 -m unittest discover -s tests -v`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
