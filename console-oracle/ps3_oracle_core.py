#!/usr/bin/env python3
from __future__ import annotations
import base64
import ftplib
import hashlib
import html
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

# CODE_DIR holds the builder's own files (this file, oracle/, tools/, x360/source): it is only read. WORK_DIR holds
# everything a build creates or downloads (.runtime, .ps3dev, .xenondev, source/, build/, x360/, keys, .pkg/.elf32).
# When GARLIC_CONSOLE_WORK_DIR is unset (standalone launch_webui.sh), WORK_DIR == CODE_DIR.
CODE_DIR = Path(__file__).resolve().parent
_WORK_OVERRIDE = os.environ.get("GARLIC_CONSOLE_WORK_DIR", "").strip()
WORK_DIR = Path(_WORK_OVERRIDE).expanduser().resolve() if _WORK_OVERRIDE else CODE_DIR

USB_WRITES_CLEARED = False
USB_OFF_MESSAGE = ("Writing to USB sticks and drive folders is switched off in this version until its drive-safety "
                   "check has passed an independent review. Nothing was written.")

RUNTIME_DIR = WORK_DIR / ".runtime"
ENV_DIR = RUNTIME_DIR / "env"
ENV_BIN = ENV_DIR / "bin"
ENV_LIB = ENV_DIR / "lib"
SHIM_DIR = RUNTIME_DIR / "shims"
LOCAL_STATE = WORK_DIR / ".local_state"
TOOLCHAIN_DIR = WORK_DIR / ".ps3dev"
SOURCE_DIR = WORK_DIR / "source"
BUILD_DIR = WORK_DIR / "build"
CONFIG_FILE = WORK_DIR / "builder_config.json"  # holds your keys and addresses: never publish it
ORACLE_DIR = CODE_DIR / "oracle"

sys.path.insert(0, str(ORACLE_DIR))
import ops_table  # noqa: E402  (the shared PS3 / Xbox 360 instruction table)
import x360_usb_safety as usb_safety  # noqa: E402 (fail-closed EFI/USB safety guards)


def install_oracle_sources(dest: Path, target: str) -> str:
    """Copy the shared oracle C files into a source folder and generate its op table."""
    dest.mkdir(parents=True, exist_ok=True)
    names = ["oracle_common.c", "oracle_common.h", "tvui.c", "tvui.h", "link.c", "link.h", "btadapter.c", "btadapter.h"]
    if target == "ps3":
        names += ["ps3_pl2303.c", "ps3_pl2303.h", "btlink.c", "btlink.h", "ps3_btusb.c", "ps3_btusb.h"]
    for name in names:
        shutil.copy2(ORACLE_DIR / name, dest / name)
    (dest / "oracle_ops.h").write_text(ops_table.gen_header(target), encoding="utf-8")
    page = (ORACLE_DIR / "page.html").read_text(encoding="utf-8")
    (dest / "oracle_page.h").write_text(ops_table.gen_page_header(page), encoding="utf-8")
    return ops_table.table_hash(ops_table.table(target))

# Compiled into the PS3 program, so pinned to exact commits and checked by SHA-256.
TINYEXPR_COMMIT = "ba2e32bbcc2d1e644a7e132d24c2f542821cabe0"
FONT8X8_COMMIT = "8e279d2d864e79128e96188a6b9526cfa3fbfef9"
C_DEPS = (
    ("tinyexpr.c", f"https://raw.githubusercontent.com/codeplea/tinyexpr/{TINYEXPR_COMMIT}/tinyexpr.c",
     "d98452135db9fbd7c233b23e66103450d785df5251067799ddf3cc6bbd96611a"),
    ("tinyexpr.h", f"https://raw.githubusercontent.com/codeplea/tinyexpr/{TINYEXPR_COMMIT}/tinyexpr.h",
     "6644032507c078167a7ec6e134b6f5bd2147f4d96d955923285dac8c6feb16d8"),
    ("font8x8_basic.h", f"https://raw.githubusercontent.com/dhepper/font8x8/{FONT8X8_COMMIT}/font8x8_basic.h",
     "49d8df366296b203ca3211bc0672cf2a762135bf12710735b6292756b19dffd5"),
)
PS3DEV_RELEASES_API = "https://api.github.com/repos/ps3dev/ps3dev/releases"

# Xbox 360 (libxenon). Pinned to the commit the 360 program was checked against.
LIBXENON_COMMIT = "6be28d945d6a26919ec451db62c2b23bda0cd6a4"
LIBXENON_TARBALL = f"https://github.com/Free60Project/libxenon/archive/{LIBXENON_COMMIT}.tar.gz"
X360_CODE_DIR = CODE_DIR / "x360"
X360_DIR = WORK_DIR / "x360"
XENON_DIR = WORK_DIR / ".xenondev"
XENON_PREFIX = XENON_DIR / "xenon"
X360_ELF = X360_DIR / "xenon_oracle.elf32"
# Peer Pressure (grimdoomer), the Xbox 360 soft mod. Not shipped: the user downloads its release zips from
# https://github.com/grimdoomer/Xbox360PeerPressure/releases and puts them in x360/peer-pressure/ (see ABOUT.md there).
PEER_PRESSURE_DIR = next((d for d in (X360_DIR / "peer-pressure", X360_CODE_DIR / "peer-pressure") if d.is_dir()),
                         X360_DIR / "peer-pressure")
# Files XeLL Reloaded starts before xenon.elf; the first two rewrite the console's flash memory.
XELL_FIRST = ("updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux")
PEER_PRESSURE_RELEASES = "https://github.com/grimdoomer/Xbox360PeerPressure/releases"
# Rock Band Blitz demo, the game Peer Pressure's installer starts from (its title ID on the 360).
RBB_TITLE_DIR = ("Content", "0000000000000000", "5841122D")
# Bad Update stick from the user's own downloads (README "Bad Update"); see x360/badupdate/ABOUT.md.
BADUPDATE_DIR = next((d for d in (X360_DIR / "badupdate", X360_CODE_DIR / "badupdate") if d.is_dir()),
                     X360_DIR / "badupdate")


def usb_filesystem(path: Path) -> str:
    """The file system type of the drive holding path (Linux, Windows, and WSL 2; read-only)."""
    return usb_safety.usb_filesystem(path)
# Host build tools for the cross compiler, installed into the portable runtime (conda-forge).
HOST_ONLY_VARS = ("CPPFLAGS", "LDFLAGS", "CC", "CXX")  # for building the cross compiler, not libxenon
X360_TOOLCHAIN_PKGS = ("gcc", "gxx", "make", "bison", "flex", "texinfo", "wget", "patch", "m4", "diffutils",
                       "gmp", "mpfr", "mpc", "isl", "zlib", "findutils", "gawk", "perl")

RFC1918_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

BUILD_CONFIG_H_TEMPLATE = """\
#pragma once
#define DEFAULT_PORT {port}
#define DEFAULT_API_KEY "{api_key}"
#define APP_ID_STR "{appid}"
#define BUILD_STAMP "{stamp}"
"""

MAKEFILE_TEMPLATE = """\
.SUFFIXES:
ifeq ($(strip $(PSL1GHT)),)
$(error "PSL1GHT is not set")
endif

TARGET      := ps3-math-node
BUILDDIR    := build
TITLE       := {title}
APPID       := {appid}
CONTENTID   := UP0001-$(APPID)_00-0000111122223333
ICON0       := $(CURDIR)/ICON0.PNG

include $(PSL1GHT)/ppu_rules

CFLAGS      := -O2 -Wall -mcpu=cell -maltivec $(MACHDEP) -Isource -I$(PSL1GHT)/ppu/include
LDFLAGS     := $(MACHDEP) -L$(PSL1GHT)/ppu/lib
LIBS        := -lrsx -lgcm_sys -lsysutil -lio -lnet -lnetctl -lusb -lsysmodule -lrt -llv2 -lm

OBJS        := build/main.o build/tinyexpr.o build/oracle_common.o build/tvui.o build/link.o build/ps3_pl2303.o build/btlink.o build/btadapter.o build/ps3_btusb.o

.PHONY: all pkg clean
.PRECIOUS: $(TARGET).self

all: $(TARGET).self

build:
\t@mkdir -p build

build/%.o: source/%.c source/build_config.h source/oracle_ops.h source/oracle_common.h source/oracle_page.h source/tvui.h source/link.h source/ps3_pl2303.h source/btlink.h source/btadapter.h source/ps3_btusb.h | build
\t$(CC) $(CFLAGS) -c $< -o $@

$(TARGET).elf: $(OBJS)
\t$(CC) $(LDFLAGS) $(OBJS) $(LIBS) -o $@

pkg: $(TARGET).pkg

clean:
\t@rm -rf build $(TARGET).elf $(TARGET).self $(TARGET).fake.self $(TARGET).pkg $(TARGET).gnpdrm.pkg
"""

MAIN_C_TEMPLATE = r"""/* PlayStation 3 Cell PPU + RSX + Backwards-Compatible PS2 Oracle (PSL1GHT).
 * Hardened, Fast & User-Friendly TV UI edition (v2.23.0 suite):
 * - Fast RSX display: draws TV UI into cached main-RAM shadow buffer with 64-bit
 *   paired fills and bursts only dirty rows into RSX VRAM (huge speedup at 1080p).
 * - Fast LAN throughput: enables TCP_NODELAY, coalesces small HTTP replies into 1
 *   TCP send, and throttles TV redraws to 1 Hz during active garlic-queue bursts
 *   while keeping 30 Hz controller responsiveness and non-blocking XMB flips.
 * - Live RSX GPU module: queries real RSX VRAM/IO/clocks via gcmGetConfiguration()
 *   and serves GET /api/rsx + POST /rsx-surface (pitch/swizzle/format sizing).
 * - Safe PS2 Backwards-Compatibility module: read-only detection of CECHA/CECHB
 *   (full EE+GS hardware) vs CECHC/CECHE (partial GS hardware) vs non-BC models
 *   via IDPS Product Sub Code byte 7 (immediately scrubbed from RAM, NEVER logged
 *   or transmitted) + optional USRDIR/ps2_model.txt override for HEN; serves
 *   GET /api/ps2 + POST /ps2-check (ELF/IRX inspection, strict Not assessed tag
 *   for live MIPS R5900 execution).
 * - User-friendly controls: D-pad + Left Stick navigation, Cross=Select,
 *   Circle=Back/Cancel/Clear, Square=Self-test (with live "Running..." redraw),
 *   Triangle=Quick Setup Guide, startup held-button guard, 2-press Exit confirm.
 * - Hardened safety: clamped snprintf headers, JSON string escaping, stack
 *   X-API-Key scrubbing, bounded serve_link(), and zero flash/NAND writes.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <inttypes.h>
#include <ctype.h>
#include <math.h>
#include <errno.h>
#include <malloc.h>
#include <unistd.h>
#include <sys/time.h>
#include <sys/socket.h>
#include <netinet/in.h>
/* PSL1GHT ships no <netinet/tcp.h>; lv2's BSD-style stack uses standard TCP_NODELAY=1. */
#ifndef TCP_NODELAY
#define TCP_NODELAY 1
#endif
#include <arpa/inet.h>
#include <net/net.h>
#include <net/netctl.h>
#include <rsx/rsx.h>
#include <sysutil/video.h>
#include <sysutil/sysutil.h>
#include <sysmodule/sysmodule.h>
#include <io/pad.h>
#include <io/kb.h>
#include <io/mouse.h>
#include <usb/usb.h>
#include <sys/file.h>
#include <sys/thread.h>
#include <ppu-lv2.h>
#include <stdarg.h>
#include "build_config.h"
#include "tinyexpr.h"
#include "oracle_common.h"
#include "tvui.h"
#include "link.h"
#include "ps3_pl2303.h"
#include "btlink.h"
#include "btadapter.h"
#include "ps3_btusb.h"

#ifndef SO_NBIO
#define SO_NBIO 0x1200
#endif

#ifndef BUILD_STAMP
#define BUILD_STAMP "unknown"
#endif

LV2_SYSCALL lv2_get_console_id(uint8_t *out16) {
    lv2syscall1(870, (u64)(uintptr_t)out16);
    return_to_user_prog(s32);
}

#define CONFIG_PATH "/dev_hdd0/game/" APP_ID_STR "/USRDIR/config.txt"
#define APIKEY_PATH "/dev_hdd0/game/" APP_ID_STR "/USRDIR/api_key.txt"
#define PS2MOD_PATH "/dev_hdd0/game/" APP_ID_STR "/USRDIR/ps2_model.txt"
#define BUF_SIZE (ORACLE_MAX_BATCH * ORACLE_REC_SIZE + 4096)
#define MAX_EXPR 256
#define MAX_PAREN_DEPTH 16
#define MAX_RECV_CHUNKS 1024
#define CHUNK_TIMEOUT_MS 250
#define CLOSE_WAIT_MS 250 /* how long a finished connection waits for the client to close first */
#define MAX_REQ_MS 5000
#define MAX_STRUCT_FMT 32
#define MAX_STRUCT_BYTES 128

typedef union {
    __vector unsigned char vu8;
    __vector float vf32;
    uint8_t u8[16];
    uint32_t u32[4];
    float f32[4];
} __attribute__((aligned(16))) vmx_reg_t;

static volatile int app_running = 1; /* PS3_SOFTLOCK_HARDENED_V1 */
static const char *volatile loop_stage = "startup";
static volatile u32 loop_turns = 0, renders = 0, presents = 0;
static void trace(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static int server_fd = -1;
static int server_active = 0;
static int current_port = DEFAULT_PORT;
static int req_count = 0;
static int blocked_count = 0;
static int dirty = 1;
static uint32_t boot_ms = 0, last_net_ms = 0;
static char api_key[64] = DEFAULT_API_KEY;
static char last_status[80] = "Waiting for first request";

#define RECENT_CALLS 3
static char recent_calls[RECENT_CALLS][TVUI_LINE_LEN];
static int recent_count = 0;
static const char *call_via = "network";

/* Zero-allocation circular activity log (RAM-only, zero HDD fsync overhead, no secrets/IDPS). */
#define LOG_CAP 32
#define LOG_TEXT_LEN 72
typedef struct {
    uint32_t ms;
    uint32_t color;
    char text[LOG_TEXT_LEN];
} log_entry_t;

static log_entry_t app_logs[LOG_CAP];
static unsigned log_head = 0;
static unsigned log_total = 0;
static int log_mode = 0;
static int log_scroll = 0;

/* ----------------------------------------------------- security helpers */

static void secure_wipe(void *ptr, size_t n) {
    volatile unsigned char *p = (volatile unsigned char *)ptr;
    while (n--) *p++ = 0;
}

static void json_escape_copy(char *dst, size_t dst_sz, const char *src) {
    if (dst_sz == 0) return;
    size_t j = 0;
    for (size_t i = 0; src && src[i] && j + 1 < dst_sz; i++) {
        unsigned char ch = (unsigned char)src[i];
        if (ch == '"' || ch == '\\') {
            if (j + 2 >= dst_sz) break;
            dst[j++] = '\\';
            dst[j++] = (char)ch;
        } else if (ch >= 0x20 && ch <= 0x7E) {
            dst[j++] = (char)ch;
        } else {
            dst[j++] = ' ';
        }
    }
    dst[j] = '\0';
}

/* ------------------------------------------- RSX GPU & PS2 BC hardware info */

typedef struct {
    int ready;
    int hw_ok;
    u32 vram_mb;
    u32 io_mb;
    u32 core_mhz;
    u32 mem_mhz;
    u32 ping_us;
    int width;
    int height;
    int pitch;
} rsx_hw_info_t;

typedef struct {
    int probed;
    int has_ps2_hw;     /* 1 on CECHA/CECHB (EE+GS) and CECHC/CECHE (GS-only) */
    int has_ee_hw;      /* 1 on CECHA/CECHB only */
    int has_gs_hw;      /* 1 on CECHA/CECHB/CECHC/CECHE */
    int has_ps2emu_dir; /* /dev_flash/ps2emu readable */
    int has_ps2_emu;    /* /dev_flash/ps2emu/ps2_emu.self (full EE+GS) */
    int has_ps2_gxemu;  /* /dev_flash/ps2emu/ps2_gxemu.self (partial GS) */
    int has_ps2_netemu; /* /dev_flash/ps2emu/ps2_netemu.self (software) */
    int has_ps2iso_dir; /* /dev_hdd0/PS2ISO (CFW Cobra / webMAN MOD) */
    int has_ps2_classics; /* /dev_hdd0/game/PS2U10000 (HEN PS2 Classics Placeholder) */
    char model_code[24];
    char bc_mode[24];   /* "full_ee_gs", "partial_gs_only", "software_only", "unknown_hen" */
    char emu_hint[24];  /* "ps2_emu", "ps2_gxemu", "ps2_netemu" */
    char summary[64];
} ps2_bc_info_t;

static rsx_hw_info_t rsx_info;
static ps2_bc_info_t ps2_info;
static char model_txt[80] = "PlayStation 3 Cell PPU";

static void set_ps2_tier(const char *model, const char *bc_mode, const char *emu, int ee, int gs, const char *sum) {
    ps2_info.probed = 1;
    ps2_info.has_ee_hw = ee;
    ps2_info.has_gs_hw = gs;
    ps2_info.has_ps2_hw = (ee || gs) ? 1 : 0;
    snprintf(ps2_info.model_code, sizeof(ps2_info.model_code), "%s", model);
    snprintf(ps2_info.bc_mode, sizeof(ps2_info.bc_mode), "%s", bc_mode);
    snprintf(ps2_info.emu_hint, sizeof(ps2_info.emu_hint), "%s", emu);
    snprintf(ps2_info.summary, sizeof(ps2_info.summary), "%s", sum);
}

static int apply_ps2_override_file(void) {
    FILE *f = fopen(PS2MOD_PATH, "r");
    if (!f) return 0;
    char buf[32] = {0};
    int got = (fscanf(f, "%31s", buf) == 1);
    fclose(f);
    if (!got) return 0;
    for (char *p = buf; *p; p++) *p = (char)tolower((unsigned char)*p);
    if (strcmp(buf, "cecha") == 0 || strcmp(buf, "full") == 0 || strcmp(buf, "ee_gs") == 0) {
        set_ps2_tier("CECHA (override)", "full_ee_gs", "ps2_emu", 1, 1, "PS2 BC: CECHA Full HW (EE+GS / ps2_emu)");
        return 1;
    }
    if (strcmp(buf, "decha") == 0) {
        set_ps2_tier("DECHA (override)", "full_ee_gs", "ps2_emu", 1, 1, "PS2 BC: DECHA Full HW (EE+GS / ps2_emu)");
        return 1;
    }
    if (strcmp(buf, "cechb") == 0) {
        set_ps2_tier("CECHB (override)", "full_ee_gs", "ps2_emu", 1, 1, "PS2 BC: CECHB Full HW (EE+GS / ps2_emu)");
        return 1;
    }
    if (strcmp(buf, "cechc") == 0 || strcmp(buf, "partial") == 0 || strcmp(buf, "gs") == 0) {
        set_ps2_tier("CECHC (override)", "partial_gs_only", "ps2_gxemu", 0, 1, "PS2 BC: CECHC Partial HW (GS / ps2_gxemu)");
        return 1;
    }
    if (strcmp(buf, "ceche") == 0) {
        set_ps2_tier("CECHE (override)", "partial_gs_only", "ps2_gxemu", 0, 1, "PS2 BC: CECHE Partial HW (GS / ps2_gxemu)");
        return 1;
    }
    if (strcmp(buf, "slim") == 0 || strcmp(buf, "cech2000") == 0 || strcmp(buf, "cech2100") == 0 ||
        strcmp(buf, "cech2500") == 0 || strcmp(buf, "cech3000") == 0) {
        set_ps2_tier("Slim (override)", "software_netemu", "ps2_netemu", 0, 0, "PS2 SW: Slim (ps2_netemu + GS/ELF tools)");
        return 1;
    }
    if (strcmp(buf, "superslim") == 0 || strcmp(buf, "cech4000") == 0 ||
        strcmp(buf, "cech4200") == 0 || strcmp(buf, "cech4300") == 0) {
        set_ps2_tier("SuperSlim (ovr)", "software_netemu", "ps2_netemu", 0, 0, "PS2 SW: SuperSlim (ps2_netemu + tools)");
        return 1;
    }
    if (strcmp(buf, "none") == 0 || strcmp(buf, "netemu") == 0) {
        set_ps2_tier("Non-BC (override)", "software_netemu", "ps2_netemu", 0, 0, "PS2 SW: Non-BC (ps2_netemu + GS/ELF tools)");
        return 1;
    }
    return 0;
}

/* Read-only, privacy-safe PS2 BC detection: reads ONLY IDPS byte 7 (Product Sub Code)
 * via syscall 870 and immediately wipes the 16-byte IDPS buffer from stack RAM.
 * IDPS is NEVER logged, displayed, or transmitted. Gracefully degrades on PS3HEN. */
static void detect_ps2_bc_hardware(void) {
    memset(&ps2_info, 0, sizeof(ps2_info));
    sysFSStat st;
    ps2_info.has_ps2emu_dir = (sysLv2FsStat("/dev_flash/ps2emu", &st) == 0);
    ps2_info.has_ps2_emu = (sysLv2FsStat("/dev_flash/ps2emu/ps2_emu.self", &st) == 0);
    ps2_info.has_ps2_gxemu = (sysLv2FsStat("/dev_flash/ps2emu/ps2_gxemu.self", &st) == 0);
    ps2_info.has_ps2_netemu = (sysLv2FsStat("/dev_flash/ps2emu/ps2_netemu.self", &st) == 0);
    ps2_info.has_ps2iso_dir = (sysLv2FsStat("/dev_hdd0/PS2ISO", &st) == 0);
    ps2_info.has_ps2_classics = (sysLv2FsStat("/dev_hdd0/game/PS2U10000", &st) == 0);

    if (apply_ps2_override_file()) {
        snprintf(model_txt, sizeof(model_txt), "PlayStation 3 %s (Cell PPU + RSX)", ps2_info.model_code);
        return;
    }

    uint8_t idps[16];
    memset(idps, 0, sizeof(idps));
    s32 rc = lv2_get_console_id(idps);
    uint8_t sub_code = (rc == 0) ? idps[7] : 0;
    secure_wipe(idps, sizeof(idps));

    if (rc == 0 && sub_code != 0) {
        switch (sub_code) {
            case 0x01:
                set_ps2_tier("CECHA", "full_ee_gs", "ps2_emu", 1, 1, "PS2 BC: CECHA Full HW (EE+GS / ps2_emu)");
                break;
            case 0x02:
                set_ps2_tier("CECHB", "full_ee_gs", "ps2_emu", 1, 1, "PS2 BC: CECHB Full HW (EE+GS / ps2_emu)");
                break;
            case 0x03:
                set_ps2_tier("CECHC", "partial_gs_only", "ps2_gxemu", 0, 1, "PS2 BC: CECHC Partial HW (GS / ps2_gxemu)");
                break;
            case 0x04:
                set_ps2_tier("CECHE", "partial_gs_only", "ps2_gxemu", 0, 1, "PS2 BC: CECHE Partial HW (GS / ps2_gxemu)");
                break;
            case 0x05: case 0x06: case 0x07: case 0x08:
                set_ps2_tier("Phat Non-BC", "software_netemu", "ps2_netemu", 0, 0,
                             "PS2 SW: Phat Non-BC (ps2_netemu + tools)");
                break;
            case 0x09: case 0x0A: case 0x0B: case 0x0C:
                set_ps2_tier("PS3 Slim", "software_netemu", "ps2_netemu", 0, 0,
                             "PS2 SW: Slim (ps2_netemu + GS/ELF tools)");
                break;
            case 0x0D: case 0x0E: case 0x0F: case 0x10:
                set_ps2_tier("PS3 SuperSlim", "software_netemu", "ps2_netemu", 0, 0,
                             "PS2 SW: SuperSlim (ps2_netemu + tools)");
                break;
            default: {
                char mcode[24];
                snprintf(mcode, sizeof(mcode), "PS3-rev0x%02x", (unsigned)sub_code);
                set_ps2_tier(mcode, "software_netemu", "ps2_netemu", 0, 0,
                             "PS2 SW: Non-BC (ps2_netemu + tools)");
                break;
            }
        }
        snprintf(model_txt, sizeof(model_txt), "PlayStation 3 %s (Cell PPU + RSX)", ps2_info.model_code);
    } else {
        /* HEN or restricted LV2: PS2 GS/ELF/BIN.ENC tools & ps2_netemu still work on Slim/Super Slim! */
        set_ps2_tier("PS3 (HEN/Std)", "software_netemu_hen", "ps2_netemu", 0, 0,
                     ps2_info.has_ps2_netemu
                         ? "PS2 SW: HEN/Slim (ps2_netemu OK + tools)"
                         : "PS2 SW: HEN/Slim (GS/ELF/IRX tools OK)");
        snprintf(model_txt, sizeof(model_txt), "PlayStation 3 (Cell PPU + RSX)");
    }
}

uint32_t oracle_now_ms(void);

static void log_push(uint32_t color, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void log_push(uint32_t color, const char *fmt, ...) {
    log_entry_t *e = &app_logs[log_head];
    e->ms = boot_ms ? (uint32_t)(oracle_now_ms() - boot_ms) : 0u;
    e->color = color ? color : TVUI_TEXT;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(e->text, sizeof(e->text), fmt, ap);
    va_end(ap);
    for (char *p = e->text; *p; p++) {
        if ((unsigned char)*p < 0x20 || (unsigned char)*p > 0x7E) *p = ' ';
    }
    log_head = (log_head + 1u) % LOG_CAP;
    log_total++;
    dirty = 1;
}

static void recent_push(const char *what, int status) {
    for (int k = RECENT_CALLS - 1; k > 0; k--) memcpy(recent_calls[k], recent_calls[k - 1], TVUI_LINE_LEN);
    if (status == 200)
        snprintf(recent_calls[0], TVUI_LINE_LEN, "#%-4d %-7s %.44s", req_count, call_via, what);
    else
        snprintf(recent_calls[0], TVUI_LINE_LEN, "#%-4d %-7s %.36s (e%d)", req_count, call_via, what, status);
    if (recent_count < RECENT_CALLS) recent_count++;
    log_push(status == 200 ? TVUI_GREEN : TVUI_RED, "%s", recent_calls[0]);
    dirty = 1;
}

static char ps3_ip[64] = "Checking LAN...";
static uint32_t my_ip, my_mask; /* host order; 0 until known */

/* Fast double-buffered RSX display with cached main-RAM shadow buffer */
static gcmContextData *gcm_ctx = NULL;
static void *rsx_host_mem = NULL;
static u32 *fb_buf[2] = {NULL, NULL};
static u32 fb_off[2] = {0, 0};
static u32 *shadow_fb = NULL;
static u32 *shown_fb[2] = {NULL, NULL};
static u32 *rsx_scratch = NULL;
static u32 rsx_scratch_off = 0;
static int fb_w = 1280, fb_h = 720, fb_pitch = 5120, fb_stride = 1280;
static int cur_fb = 0, first_fb = 1;

static tvui_t ui;
static link_t lk;
static link_t bk;
static btlink_t bt;
static int bt_port = -1;
static int bt_session = 0;
static unsigned bt_requests = 0;
static int help_mode = 0;
static char test_msg[TVUI_LINE_LEN] = "";
static uint32_t test_color = 0;
enum { B_SERVER, B_PORT_DOWN, B_PORT_UP, B_SAVE, B_SELFTEST, B_SPEED, B_LOGS, B_HELP, B_EXIT };

static volatile int menu_closed = 0;
static void sysutil_cb(u64 status, u64 param, void *userdata) {
    (void)param;
    (void)userdata;
    if (status == SYSUTIL_EXIT_GAME) app_running = 0;
    if (status == SYSUTIL_MENU_CLOSE || status == SYSUTIL_DRAW_END) menu_closed = 1;
}

const char *oracle_model(void) {
    return model_txt;
}

uint32_t oracle_now_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (uint32_t)((uint64_t)tv.tv_sec * 1000u + (uint64_t)tv.tv_usec / 1000u);
}

static long elapsed_ms(const struct timeval *start) {
    struct timeval now;
    gettimeofday(&now, NULL);
    return (now.tv_sec - start->tv_sec) * 1000L + (now.tv_usec - start->tv_usec) / 1000L;
}

static int init_video(void) {
    rsx_host_mem = memalign(1024 * 1024, 1024 * 1024);
    if (!rsx_host_mem) return -1;
    if (rsxInit(&gcm_ctx, 0x10000, 1024 * 1024, rsx_host_mem) != 0 || !gcm_ctx) {
        free(rsx_host_mem);
        rsx_host_mem = NULL;
        return -1;
    }

    videoState state;
    videoResolution res;
    if (videoGetState(0, 0, &state) != 0 ||
        videoGetResolution(state.displayMode.resolution, &res) != 0 ||
        res.width <= 0 || res.height <= 0) {
        goto fail;
    }

    fb_w = res.width;
    fb_h = res.height;
    fb_pitch = ((fb_w * 4) + 63) & ~63;
    fb_stride = fb_pitch / 4;

    videoConfiguration vcfg;
    memset(&vcfg, 0, sizeof(vcfg));
    vcfg.resolution = state.displayMode.resolution;
    vcfg.format = VIDEO_BUFFER_FORMAT_XRGB;
    vcfg.aspect = VIDEO_ASPECT_AUTO;
    vcfg.pitch = (u32)fb_pitch;

    int cfg_ok = 0;
    for (int tries = 0; tries < 20; tries++) {
        if (videoConfigure(0, &vcfg, NULL, 0) == 0) { cfg_ok = 1; break; }
        usleep(20000);
    }
    if (!cfg_ok) goto fail;

    for (int tries = 0; tries < 50; tries++) {
        if (videoGetState(0, 0, &state) == 0 && state.state != VIDEO_STATE_BUSY) break;
        usleep(10000);
    }

    gcmSetFlipMode(GCM_FLIP_VSYNC);
    size_t fb_bytes = (size_t)fb_h * (size_t)fb_pitch;
    for (int i = 0; i < 2; i++) {
        fb_buf[i] = (u32 *)rsxMemalign(64, fb_bytes);
        if (!fb_buf[i] || rsxAddressToOffset(fb_buf[i], &fb_off[i]) != 0 ||
            gcmSetDisplayBuffer(i, fb_off[i], (u32)fb_pitch, (u32)fb_w, (u32)fb_h) != 0) {
            goto fail;
        }
    }
    gcmResetFlipStatus();

    /* Allocate cached main-RAM shadow + per-backbuffer diff buffers for fast 1080p redraws. */
    shadow_fb = (u32 *)memalign(64, fb_bytes);
    shown_fb[0] = (u32 *)memalign(64, fb_bytes);
    shown_fb[1] = (u32 *)memalign(64, fb_bytes);
    if (shadow_fb && shown_fb[0] && shown_fb[1]) {
        memset(shadow_fb, 0, fb_bytes);
        memset(shown_fb[0], 0xFF, fb_bytes);
        memset(shown_fb[1], 0xFF, fb_bytes);
    } else {
        free(shadow_fb);
        free(shown_fb[0]);
        free(shown_fb[1]);
        shadow_fb = shown_fb[0] = shown_fb[1] = NULL;
    }

    /* Allocate 4 KiB offscreen RSX VRAM scratch buffer for real GPU fence/VRAM checks. */
    rsx_scratch = (u32 *)rsxMemalign(64, 4096);
    if (rsx_scratch && rsxAddressToOffset(rsx_scratch, &rsx_scratch_off) != 0) {
        rsx_scratch = NULL;
        rsx_scratch_off = 0;
    }

    /* Probe live RSX GPU hardware configuration (read-only) with Hz->MHz guard. */
    gcmConfiguration gcfg;
    memset(&gcfg, 0, sizeof(gcfg));
    gcmGetConfiguration(&gcfg);
    u32 cfreq = gcfg.coreFreq > 10000u ? (gcfg.coreFreq / 1000000u) : gcfg.coreFreq;
    u32 mfreq = gcfg.memoryFreq > 10000u ? (gcfg.memoryFreq / 1000000u) : gcfg.memoryFreq;
    rsx_info.ready = 1;
    rsx_info.vram_mb = (u32)(gcfg.localSize / (1024u * 1024u));
    rsx_info.io_mb = (u32)(gcfg.ioSize / (1024u * 1024u));
    rsx_info.core_mhz = cfreq;
    rsx_info.mem_mhz = mfreq;
    rsx_info.width = fb_w;
    rsx_info.height = fb_h;
    rsx_info.pitch = fb_pitch;
    return 0;

fail:
    free(rsx_host_mem);
    rsx_host_mem = NULL;
    gcm_ctx = NULL;
    fb_buf[0] = fb_buf[1] = NULL;
    return -1;
}

/* Exercises real offscreen RSX VRAM + monotonic command-buffer fence without touching display buffers. */
static u32 rsx_fence_seq = 0x52530000u;
static int rsx_selftest(void) {
    if (!gcm_ctx || !rsx_scratch) {
        rsx_info.hw_ok = 0;
        return 0;
    }
    u32 ref = ++rsx_fence_seq;
    if (ref <= 1u) ref = rsx_fence_seq = 0x52530001u; /* avoid 0 and exit ref 1 */
    struct timeval t0, t1;
    gettimeofday(&t0, NULL);
    volatile u32 *v = (volatile u32 *)rsx_scratch;
    u32 seed = 0xA55A0000u ^ (ref & 0xFFFFu);
    for (u32 k = 0; k < 256u; k++) v[k] = seed ^ (k * 0x01010101u);
    rsxFlushBuffer(gcm_ctx);
    rsxFinish(gcm_ctx, ref);
    int ok = 1;
    for (u32 k = 0; k < 256u; k++) {
        if (v[k] != (seed ^ (k * 0x01010101u))) { ok = 0; break; }
        v[k] = 0u;
    }
    gettimeofday(&t1, NULL);
    long du = (t1.tv_sec - t0.tv_sec) * 1000000L + (t1.tv_usec - t0.tv_usec);
    rsx_info.ping_us = du > 0 ? (u32)du : 1u;
    rsx_info.hw_ok = ok;
    return ok;
}

/* Fast 64-bit paired rectangle fill (runs in cached main RAM when shadow_fb is active). */
static void fb_fill(void *ctx, int x, int y, int w, int h, uint32_t rgb) {
    u32 *fb = (u32 *)ctx;
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > fb_w) w = fb_w - x;
    if (y + h > fb_h) h = fb_h - y;
    if (w <= 0 || h <= 0) return;
    u64 pair = ((u64)rgb << 32) | (u64)rgb;
    for (int j = y; j < y + h; j++) {
        u32 *row = fb + (size_t)j * (size_t)fb_stride + x;
        int i = 0;
        if ((((uintptr_t)row) & 7u) != 0 && i < w) row[i++] = rgb;
        u64 *row64 = (u64 *)(row + i);
        int pairs = (w - i) >> 1;
        for (int k = 0; k < pairs; k++) row64[k] = pair;
        i += pairs << 1;
        if (i < w) row[i] = rgb;
    }
}

/* Push ONLY modified rows from cached shadow_fb into RSX VRAM using strictly 8-byte aligned u64 stores. */
static void blit_shadow_to_vram(int buf_idx) {
    u32 *dst = fb_buf[buf_idx];
    u32 *prev = shown_fb[buf_idx];
    size_t row_bytes = (size_t)fb_w * sizeof(u32);
    /* fb_stride is 64-byte aligned (multiple of 16 u32s), so row_u64 always stays within row pitch. */
    size_t row_u64 = ((size_t)fb_w + 1u) >> 1;
    for (int y = 0; y < fb_h; y++) {
        size_t off = (size_t)y * (size_t)fb_stride;
        u32 *src_row = shadow_fb + off;
        u32 *prev_row = prev + off;
        if (memcmp(src_row, prev_row, row_bytes) == 0) continue;
        memcpy(prev_row, src_row, row_bytes);
        const u64 *s64 = (const u64 *)src_row;
        volatile u64 *d64 = (volatile u64 *)(dst + off);
        for (size_t k = 0; k < row_u64; k++) d64[k] = s64[k];
    }
}

/* All TV lines are strictly <= 66 chars and <= 11 lines so nothing overlaps on 480p/720p/1080p. */
static void update_panel(void) {
    int i = 0;

    if (log_mode) {
        unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
        int max_scroll = avail > 8u ? (int)(avail - 8u) : 0;
        if (log_scroll < 0) log_scroll = 0;
        if (log_scroll > max_scroll) log_scroll = max_scroll;
        tvui_set_line(&ui, i++, TVUI_CYAN,
                      "PS3 Activity Log (%u/%u) | L1/R1 Scroll | O Back",
                      avail, log_total);
        if (avail == 0) {
            tvui_set_line(&ui, i++, TVUI_MUTED, "No log entries recorded yet.");
        } else {
            unsigned shown_n = avail < 8u ? avail : 8u;
            for (unsigned k = 0; k < shown_n; k++) {
                unsigned age = (unsigned)log_scroll + k;
                unsigned idx = (log_head + LOG_CAP - 1u - age) % LOG_CAP;
                const log_entry_t *e = &app_logs[idx];
                unsigned sec = e->ms / 1000u;
                tvui_set_line(&ui, i++, e->color, "[%02u:%02u] %.56s",
                              (sec / 60u) % 100u, sec % 60u, e->text);
            }
        }
        if (ui.nlines != i) { ui.nlines = i; ui.laid_out = 0; dirty = 1; }
        tvui_set_label(&ui, B_SERVER, server_active ? "Stop server" : "Start server");
        tvui_set_label(&ui, B_LOGS, "Back");
        tvui_set_label(&ui, B_HELP, "Quick help");
        tvui_set_note(&ui, TVUI_MUTED, "Dark UI | L1/R1 scroll logs | GET /api/logs | O=Back");
        if (ui.dirty) dirty = 1;
        return;
    }

    if (help_mode) {
        tvui_set_line(&ui, i++, TVUI_CYAN,   "PS3 Quick Setup Guide (Press Triangle or Circle to return)");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "1. Address : http://%s:%d/ (local LAN only)", ps3_ip, current_port);
        tvui_set_line(&ui, i++, TVUI_TEXT,   "2. On PC   : Use garlic-queue --on ps3 with your API key.");
        tvui_set_line(&ui, i++, TVUI_CYAN,   "3. RSX GPU : /api/rsx, /rsx-test, /rsx-surface (%uMB)",
                      (unsigned)rsx_info.vram_mb);
        tvui_set_line(&ui, i++, ps2_info.has_ps2_hw ? TVUI_GREEN : TVUI_TEXT,
                      "4. %.60s", ps2_info.summary);
        tvui_set_line(&ui, i++, TVUI_TEXT,   "5. Logs    : Select 'Logs' or call GET /api/logs on LAN.");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "6. Safety  : Key & IDPS stay hidden; NEVER writes flash.");
        tvui_set_line(&ui, i++, TVUI_MUTED,  "Controls   : D-pad/Stick move | X press | Square=Test");
        if (ui.nlines != i) { ui.nlines = i; ui.laid_out = 0; dirty = 1; }
        tvui_set_label(&ui, B_SERVER, server_active ? "Stop server" : "Start server");
        tvui_set_label(&ui, B_LOGS, "Logs");
        tvui_set_label(&ui, B_HELP, "Back");
        tvui_set_note(&ui, TVUI_CYAN, "Press Triangle, Circle, or 'Back' to return to status.");
        if (ui.dirty) dirty = 1;
        return;
    }

    if (!server_active) {
        tvui_set_line(&ui, i++, TVUI_RED, "Status  : PAUSED - Select 'Start server' to resume");
    } else if (my_ip) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "Status  : READY - Listening for garlic-queue (--on ps3)");
    } else {
        tvui_set_line(&ui, i++, TVUI_YELLOW, "Status  : WAITING FOR LAN - Check Ethernet / Wi-Fi");
    }

    tvui_set_line(&ui, i++, my_ip ? TVUI_CYAN : TVUI_YELLOW,
                  "Address : http://%s:%d/ (home LAN only)", ps3_ip, current_port);
    tvui_set_line(&ui, i++, TVUI_TEXT,
                  "Safety  : Local LAN only | Key hidden | Read-only flash");
    tvui_set_line(&ui, i++, rsx_info.hw_ok ? TVUI_CYAN : TVUI_YELLOW,
                  "RSX GPU : %dx%d %uMB %u/%uMHz (%uus %s)",
                  rsx_info.width, rsx_info.height, (unsigned)rsx_info.vram_mb,
                  (unsigned)rsx_info.core_mhz, (unsigned)rsx_info.mem_mhz,
                  (unsigned)rsx_info.ping_us, rsx_info.hw_ok ? "OK" : "CHK");
    tvui_set_line(&ui, i++, ps2_info.has_ps2_hw ? TVUI_GREEN : (ps2_info.has_ps2_netemu ? TVUI_CYAN : TVUI_MUTED),
                  "%.64s", ps2_info.summary);
    {
        unsigned up_m = (unsigned)((oracle_now_ms() - boot_ms) / 60000u);
        tvui_set_line(&ui, i++, TVUI_TEXT,
                      "Counts  : %d req | %d blk | %u ops | Up %uh %02um",
                      req_count, blocked_count, oracle_num_ops, up_m / 60u, up_m % 60u);
    }
    tvui_set_line(&ui, i++, TVUI_TEXT, "Last    : %.54s", last_status);

    if (bt_port >= 0 && i < 10) {
        tvui_set_line(&ui, i++, bt_session ? TVUI_GREEN : TVUI_YELLOW,
                      "BT KB   : Port %d (%s, %u reqs)",
                      bt_port + 1, bt_session ? "ready" : "waiting key", bt_requests);
    }
    if (pl2303_ready() && i < 10) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "USB Link: %.36s (%u reqs)", pl2303_status(), lk.requests);
    }
    if (bta_ready() && i < 10) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "BT Link : %.36s (%u reqs)", bta_status(), bk.requests);
    }
    /* Show the latest 2 timestamped log lines right on the home card (capped at 10 total lines). */
    unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
    for (unsigned k = 0; k < avail && k < 2u && i < 10; k++) {
        unsigned idx = (log_head + LOG_CAP - 1u - k) % LOG_CAP;
        const log_entry_t *e = &app_logs[idx];
        unsigned sec = e->ms / 1000u;
        tvui_set_line(&ui, i++, k == 0 ? e->color : TVUI_MUTED,
                      "Log %02u:%02u %.54s", (sec / 60u) % 100u, sec % 60u, e->text);
    }

    if (ui.nlines != i) {
        ui.nlines = i;
        ui.laid_out = 0;
        dirty = 1;
    }
    tvui_set_label(&ui, B_SERVER, server_active ? "Stop server" : "Start server");
    tvui_set_label(&ui, B_LOGS, "Logs");
    tvui_set_label(&ui, B_HELP, "Quick help");

    if (test_msg[0]) {
        tvui_set_note(&ui, test_color, "%.65s", test_msg);
    } else if (!my_ip) {
        tvui_set_note(&ui, TVUI_YELLOW, "Connect LAN cable/Wi-Fi, or press Triangle for Help.");
    } else {
        tvui_set_note(&ui, TVUI_MUTED, "Tip: Square=Test | Logs(L)=History | Triangle=Help");
    }
    if (ui.dirty) dirty = 1;
}

static void render_ui(void) {
    loop_stage = "redraw: waiting for flip";
    if (!first_fb) {
        for (int w = 0; w < 1000 && gcmGetFlipStatus() != 0; w++) usleep(200);
    }
    loop_stage = "redraw: drawing";
    if (shadow_fb && shown_fb[0] && shown_fb[1]) {
        tvui_canvas_t c = {fb_fill, shadow_fb, fb_w, fb_h};
        tvui_draw(&ui, &c);
        blit_shadow_to_vram(cur_fb);
    } else {
        u32 *fb = fb_buf[cur_fb];
        tvui_canvas_t c = {fb_fill, fb, fb_w, fb_h};
        tvui_draw(&ui, &c);
    }

    loop_stage = "redraw: flipping";
    gcmResetFlipStatus();
    for (int w = 0; w < 1000 && gcmSetFlip(gcm_ctx, cur_fb) != 0; w++) usleep(200);
    rsxFlushBuffer(gcm_ctx);
    gcmSetWaitFlip(gcm_ctx);

    cur_fb ^= 1;
    first_fb = 0;
    dirty = 0;
    renders++;
}

static void draw_now(void) {
    if (!gcm_ctx || !fb_buf[0] || !fb_buf[1]) return;
    update_panel();
    render_ui();
}

static int present_again(void) {
    if (first_fb || gcmGetFlipStatus() != 0) return 0;
    gcmResetFlipStatus();
    if (gcmSetFlip(gcm_ctx, cur_fb ^ 1) != 0) return 0;
    rsxFlushBuffer(gcm_ctx);
    gcmSetWaitFlip(gcm_ctx);
    presents++;
    return 1;
}

static void refresh_ip(void) {
    char prev[64];
    snprintf(prev, sizeof(prev), "%s", ps3_ip);
    s32 state = 0;
    if (netCtlGetState(&state) == 0 && state == NET_CTL_STATE_IPObtained) {
        union net_ctl_info info;
        memset(&info, 0, sizeof(info));
        if (netCtlGetInfo(NET_CTL_INFO_IP_ADDRESS, &info) == 0 && info.ip_address[0] != '\0') {
            snprintf(ps3_ip, sizeof(ps3_ip), "%s", info.ip_address);
            struct in_addr a;
            my_ip = inet_aton(info.ip_address, &a) ? ntohl(a.s_addr) : 0;
            union net_ctl_info nm;
            memset(&nm, 0, sizeof(nm));
            my_mask = (netCtlGetInfo(NET_CTL_INFO_NETMASK, &nm) == 0 && inet_aton(nm.netmask, &a)) ? ntohl(a.s_addr) : 0;
            if (strcmp(prev, ps3_ip) != 0) { log_push(TVUI_CYAN, "LAN IP ready: %s:%d", ps3_ip, current_port); dirty = 1; }
            return;
        }
    }
    snprintf(ps3_ip, sizeof(ps3_ip), "No LAN IP");
    my_ip = my_mask = 0;
    if (strcmp(prev, ps3_ip) != 0) dirty = 1;
}

static void load_config(void) {
    FILE *f = fopen(CONFIG_PATH, "r");
    if (f) {
        int p = DEFAULT_PORT;
        if (fscanf(f, "%d", &p) == 1 && p >= 1024 && p <= 65535) current_port = p;
        fclose(f);
    }
    FILE *kf = fopen(APIKEY_PATH, "r");
    if (kf) {
        char k[64] = {0};
        if (fscanf(kf, "%63s", k) == 1 && strlen(k) >= 16) snprintf(api_key, sizeof(api_key), "%s", k);
        secure_wipe(k, sizeof(k));
        fclose(kf);
    }
}

static void save_config(void) {
    FILE *f = fopen(CONFIG_PATH, "w");
    if (f) {
        fprintf(f, "%d\n", current_port);
        fclose(f);
        snprintf(last_status, sizeof(last_status), "Saved port %d", current_port);
        snprintf(test_msg, sizeof(test_msg), "Saved port %d to HDD.", current_port);
        test_color = TVUI_GREEN;
    } else {
        snprintf(last_status, sizeof(last_status), "Save failed");
        snprintf(test_msg, sizeof(test_msg), "Could not save port to HDD.");
        test_color = TVUI_RED;
    }
    dirty = 1;
}

static void stop_server(void) {
    if (server_fd >= 0) { close(server_fd); server_fd = -1; }
    server_active = 0;
    snprintf(last_status, sizeof(last_status), "Server paused");
    dirty = 1;
}

static void start_server(void) {
    stop_server();
    refresh_ip();
    server_fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (server_fd < 0) { snprintf(last_status, sizeof(last_status), "Socket error"); dirty = 1; return; }

    int opt = 1;
    setsockopt(server_fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    setsockopt(server_fd, SOL_SOCKET, SO_NBIO, &opt, sizeof(opt));

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_len = sizeof(addr);
    addr.sin_family = AF_INET;
    addr.sin_port = htons((u16)current_port);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);

    if (bind(server_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 || listen(server_fd, 8) < 0) {
        close(server_fd);
        server_fd = -1;
        snprintf(last_status, sizeof(last_status), "Port %d busy", current_port);
        dirty = 1;
        return;
    }
    server_active = 1;
    snprintf(last_status, sizeof(last_status), "Listening on :%d", current_port);
    dirty = 1;
}

static int valid_math_expr(const char *s) {
    if (!s[0]) return 0;
    int depth = 0;
    for (size_t i = 0; s[i]; i++) {
        unsigned char c = (unsigned char)s[i];
        if (!(isalnum(c) || strchr("+-*/^()., _", c))) return 0;
        if (c == '(' && ++depth > MAX_PAREN_DEPTH) return 0;
        if (c == ')' && --depth < 0) return 0;
    }
    return depth == 0;
}

static void normalize_expr(char *expr) {
    char *r = expr, *w = expr;
    while (*r) {
        if (r[0] == '*' && r[1] == '*') { *w++ = '^'; r += 2; }
        else { *w++ = *r++; }
    }
    *w = '\0';
}

#define LINK_CLIENT (-100)
static uint8_t link_out[BUF_SIZE + 2048];
static size_t link_out_len;

static void client_close(int fd) {
    if (fd == LINK_CLIENT) return;
    struct timeval start;
    gettimeofday(&start, NULL);
    struct timeval tv = { .tv_sec = 0, .tv_usec = 50 * 1000 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    char sink[256];
    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {
        sysUtilCheckCallback();
        int n = recv(fd, sink, sizeof(sink), 0);
        if (n == 0) break;
        if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) break;
    }
    close(fd);
}

static void send_all(int fd, const char *data, size_t len) {
    if (!data || len == 0) return;
    if (fd == LINK_CLIENT) {
        if (len > sizeof(link_out) - link_out_len) len = sizeof(link_out) - link_out_len;
        memcpy(link_out + link_out_len, data, len);
        link_out_len += len;
        return;
    }
    struct timeval start;
    gettimeofday(&start, NULL);
    size_t sent = 0;
    while (sent < len) {
        if (elapsed_ms(&start) >= MAX_REQ_MS) break;
        int n = send(fd, data + sent, len - sent, 0);
        if (n <= 0) break;
        sent += (size_t)n;
    }
}

/* Fast coalesced HTTP sender: sends header + small body in 1 TCP packet (no Nagle split). */
static void send_http_packet(int client, const char *hdr, size_t hlen, const void *body, size_t blen) {
    if (client != LINK_CLIENT && hlen + blen <= 2048u) {
        char pkt[2048];
        memcpy(pkt, hdr, hlen);
        if (blen > 0 && body) memcpy(pkt + hlen, body, blen);
        send_all(client, pkt, hlen + blen);
        return;
    }
    send_all(client, hdr, hlen);
    if (blen > 0 && body) send_all(client, (const char *)body, blen);
}

static size_t clamp_sn(int n, size_t cap) {
    if (n <= 0) return 0;
    return (size_t)n >= cap ? cap - 1 : (size_t)n;
}

static int last_http_status = 200;

static void send_json(int client, int status, const char *body) {
    last_http_status = status;
    char header[384];
    const char *st = (status == 200) ? "OK" :
                     (status == 401) ? "Unauthorized" :
                     (status == 403) ? "Forbidden" :
                     (status == 404) ? "Not Found" :
                     (status == 411) ? "Length Required" :
                     (status == 413) ? "Payload Too Large" :
                     (status == 429) ? "Too Many Requests" :
                     (status == 500) ? "Internal Server Error" : "Bad Request";
    size_t blen = strlen(body);
    int h = snprintf(header, sizeof(header),
                     "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\n"
                     "X-Content-Type-Options: nosniff\r\n"
                     "X-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
                     "Cache-Control: no-store\r\n"
                     "Content-Length: %lu\r\nConnection: close\r\n\r\n",
                     status, st, (unsigned long)blen);
    send_http_packet(client, header, clamp_sn(h, sizeof(header)), body, blen);
}

static void send_html(int client, const uint8_t *html, size_t blen) {
    char header[640];
    int h = snprintf(header, sizeof(header),
                     "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                     "X-Content-Type-Options: nosniff\r\n"
                     "X-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\nCache-Control: no-store\r\n"
                     "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                     "connect-src 'self'; frame-ancestors 'none'\r\n"
                     "Content-Length: %lu\r\nConnection: close\r\n\r\n",
                     (unsigned long)blen);
    send_http_packet(client, header, clamp_sn(h, sizeof(header)), html, blen);
}

static void send_reply(int client, const oracle_reply_t *r) {
    char header[384];
    const char *st = (r->status == 200) ? "OK" : (r->status == 404) ? "Not Found" : "Bad Request";
    int h = snprintf(header, sizeof(header),
                     "HTTP/1.1 %d %s\r\nContent-Type: %s\r\n"
                     "X-Content-Type-Options: nosniff\r\nCache-Control: no-store\r\n"
                     "Content-Length: %lu\r\nConnection: close\r\n\r\n",
                     r->status, st, r->ctype, (unsigned long)r->len);
    send_http_packet(client, header, clamp_sn(h, sizeof(header)), r->body, r->len);
}

static int recv_http_request(int client, char *buf, size_t max_len) {
    struct timeval start;
    gettimeofday(&start, NULL);
    size_t total = 0;
    int expected_total = -1;

    for (int chunk = 0; chunk < MAX_RECV_CHUNKS && total < max_len - 1; chunk++) {
        if (elapsed_ms(&start) >= MAX_REQ_MS) break;
        int n = recv(client, buf + total, max_len - 1 - total, 0);
        if (n <= 0) break;
        total += (size_t)n;
        buf[total] = '\0';

        if (expected_total < 0) {
            char *hdr_end = strstr(buf, "\r\n\r\n");
            if (hdr_end) {
                size_t hdr_len = (size_t)(hdr_end - buf) + 4;
                int is_get = (strncmp(buf, "GET ", 4) == 0 || strncmp(buf, "HEAD ", 5) == 0);
                char te[32] = {0}, cl_str[24] = {0};
                if (get_header_value(buf, "Transfer-Encoding", te, sizeof(te))) return -3;
                long cl = 0;
                if (get_header_value(buf, "Content-Length", cl_str, sizeof(cl_str))) {
                    char *endp = NULL;
                    errno = 0;
                    cl = strtol(cl_str, &endp, 10);
                    if (errno != 0 || endp == cl_str || *endp != '\0' || cl < 0) return -3;
                } else if (!is_get) {
                    return -4;
                }
                if (hdr_len >= max_len || (size_t)cl >= max_len - hdr_len) return -2;
                expected_total = (int)(hdr_len + (size_t)cl);
            }
        }
        if (expected_total >= 0 && (int)total >= expected_total) break;
    }
    if (total == 0) return 0;
    if (expected_total < 0 || (int)total < expected_total) return -5;
    if ((int)total > expected_total) {
        total = (size_t)expected_total;
        buf[total] = '\0';
    }
    return (int)total;
}

/* ------------------------------------------- RSX GPU & PS2 BC HTTP endpoints */

static void handle_rsx_info(int client) {
    char resp[720];
    snprintf(resp, sizeof(resp),
             "{\"ready\":%s,\"hw_selftest_ok\":%s,\"fence_ping_us\":%u,"
             "\"vram_mb\":%u,\"io_mb\":%u,\"core_mhz\":%u,\"mem_mhz\":%u,"
             "\"width\":%d,\"height\":%d,\"pitch_bytes\":%d,\"pixel_format\":\"XRGB8888\","
             "\"formats\":[\"A8R8G8B8\",\"D24S8\",\"W16Z16Y16X16_FLOAT\",\"W32Z32Y32X32_FLOAT\",\"DXT1\",\"DXT5\"],"
             "\"read_only\":true,\"note\":\"PS3 RSX GPU; use --on x360 for 32-bit PPC CR0/carry\"}",
             rsx_info.ready ? "true" : "false", rsx_info.hw_ok ? "true" : "false", (unsigned)rsx_info.ping_us,
             (unsigned)rsx_info.vram_mb, (unsigned)rsx_info.io_mb,
             (unsigned)rsx_info.core_mhz, (unsigned)rsx_info.mem_mhz,
             rsx_info.width, rsx_info.height, rsx_info.pitch);
    send_json(client, 200, resp);
}

static void handle_rsx_test(int client) {
    int ok = rsx_selftest();
    char resp[384];
    snprintf(resp, sizeof(resp),
             "{\"ok\":%s,\"vram_mb\":%u,\"core_mhz\":%u,\"mem_mhz\":%u,\"fence_ping_us\":%u}",
             ok ? "true" : "false", (unsigned)rsx_info.vram_mb,
             (unsigned)rsx_info.core_mhz, (unsigned)rsx_info.mem_mhz, (unsigned)rsx_info.ping_us);
    send_json(client, ok ? 200 : 500, resp);
    snprintf(last_status, sizeof(last_status), "/rsx-test %s (%uus)", ok ? "OK" : "FAIL", (unsigned)rsx_info.ping_us);
}

static void handle_rsx_surface(int client, const char *body) {
    char fmt[32] = {0};
    uint64_t w = 0, h = 0, align = 128, swz = 0;
    if (!json_get_str(body, "format", fmt, sizeof(fmt)) ||
        !json_get_u64(body, "width", &w) || !json_get_u64(body, "height", &h) ||
        w == 0 || h == 0 || w > 4096 || h > 4096) {
        send_json(client, 400, "{\"error\":\"Requires format, width (1..4096), and height (1..4096)\"}");
        return;
    }
    if (json_find_val(body, "align") && (!json_get_u64(body, "align", &align) || align == 0 || align > 4096)) {
        send_json(client, 400, "{\"error\":\"align must be 1..4096\"}");
        return;
    }
    if (json_find_val(body, "swizzled")) json_get_u64(body, "swizzled", &swz);
    for (char *p = fmt; *p; p++) *p = (char)toupper((unsigned char)*p);

    uint64_t pitch = 0, total = 0;
    const char *kind = NULL;
    if (strcmp(fmt, "A8R8G8B8") == 0) { kind = "color_unorm8"; pitch = w * 4; }
    else if (strcmp(fmt, "D24S8") == 0) { kind = "depth_stencil"; pitch = w * 4; }
    else if (strcmp(fmt, "R5G6B5") == 0 || strcmp(fmt, "A1R5G5B5") == 0) { kind = "color_16bit"; pitch = w * 2; }
    else if (strcmp(fmt, "B8") == 0) { kind = "color_8bit"; pitch = w; }
    else if (strcmp(fmt, "W16Z16Y16X16_FLOAT") == 0 || strcmp(fmt, "FP16") == 0) { kind = "color_fp16"; pitch = w * 8; }
    else if (strcmp(fmt, "W32Z32Y32X32_FLOAT") == 0 || strcmp(fmt, "FP32") == 0) { kind = "color_fp32"; pitch = w * 16; }
    else if (strcmp(fmt, "DXT1") == 0) {
        kind = "bc1";
        uint64_t bw = (w + 3u) / 4u, bh = (h + 3u) / 4u;
        pitch = bw * 8u;
        total = pitch * bh;
    } else if (strcmp(fmt, "DXT5") == 0) {
        kind = "bc3";
        uint64_t bw = (w + 3u) / 4u, bh = (h + 3u) / 4u;
        pitch = bw * 16u;
        total = pitch * bh;
    } else {
        send_json(client, 400, "{\"error\":\"Unsupported RSX format (A8R8G8B8|D24S8|R5G6B5|A1R5G5B5|B8|FP16|FP32|DXT1|DXT5)\"}");
        return;
    }

    if (total == 0) {
        if (!swz) pitch = ((pitch + align - 1u) / align) * align;
        total = pitch * h;
    }
    int pot_ok = ((w & (w - 1u)) == 0) && ((h & (h - 1u)) == 0);
    char resp[512];
    snprintf(resp, sizeof(resp),
             "{\"format\":\"%s\",\"kind\":\"%s\",\"width\":%" PRIu64 ",\"height\":%" PRIu64 ","
             "\"swizzled\":%s,\"pot_valid\":%s,\"pitch_bytes\":%" PRIu64 ",\"total_bytes\":%" PRIu64 ","
             "\"rsx_vram_mb\":%u,\"endian\":\"big\"}",
             fmt, kind, w, h, swz ? "true" : "false", pot_ok ? "true" : "false", pitch, total, (unsigned)rsx_info.vram_mb);
    send_json(client, 200, resp);
    snprintf(last_status, sizeof(last_status), "/rsx-surface %s %" PRIu64 "x%" PRIu64, fmt, w, h);
}

static void handle_ps2_info(int client) {
    char resp[1024], safe_sum[96], safe_mod[48];
    json_escape_copy(safe_sum, sizeof(safe_sum), ps2_info.summary);
    json_escape_copy(safe_mod, sizeof(safe_mod), ps2_info.model_code);
    snprintf(resp, sizeof(resp),
             "{\"probed\":%s,\"backwards_compatible_hw\":%s,\"has_ee_hw\":%s,\"has_gs_hw\":%s,"
             "\"works_on_non_phat\":true,\"model\":\"%s\",\"bc_mode\":\"%s\",\"emu_hint\":\"%s\","
             "\"ps2emu_flash_present\":%s,\"ps2_emu_present\":%s,\"ps2_gxemu_present\":%s,\"ps2_netemu_present\":%s,"
             "\"ps2iso_dir_present\":%s,\"ps2_classics_placeholder_present\":%s,"
             "\"summary\":\"%s\",\"mips_ee_live_exec\":\"Not assessed\","
             "\"note\":\"GS sizing and ELF/IRX/BIN.ENC checks work on all PS3s (BC Phat, Slim, Super Slim). Non-phat models run PS2 via ps2_netemu software; physical MIPS R5900 silicon requires a real PS2 (FreeMCBoot mass0:/GARLIC_PS2/)\"}",
             ps2_info.probed ? "true" : "false",
             ps2_info.has_ps2_hw ? "true" : "false",
             ps2_info.has_ee_hw ? "true" : "false",
             ps2_info.has_gs_hw ? "true" : "false",
             safe_mod, ps2_info.bc_mode, ps2_info.emu_hint,
             ps2_info.has_ps2emu_dir ? "true" : "false",
             ps2_info.has_ps2_emu ? "true" : "false",
             ps2_info.has_ps2_gxemu ? "true" : "false",
             ps2_info.has_ps2_netemu ? "true" : "false",
             ps2_info.has_ps2iso_dir ? "true" : "false",
             ps2_info.has_ps2_classics ? "true" : "false", safe_sum);
    send_json(client, 200, resp);
}

/* Read-only PS2 EE .ELF / IOP .IRX header & BC capability check (never executes untrusted bytes). */
static void handle_ps2_check(int client, const char *body) {
    char gs_fmt[24] = {0};
    if (json_get_str(body, "gs_format", gs_fmt, sizeof(gs_fmt))) {
        uint64_t w = 0, h = 0;
        if (!json_get_u64(body, "width", &w) || !json_get_u64(body, "height", &h) ||
            w == 0 || h == 0 || w > 2048 || h > 2048) {
            send_json(client, 400, "{\"error\":\"PS2 GS sizing needs width & height in 1..2048\"}");
            return;
        }
        for (char *p = gs_fmt; *p; p++) *p = (char)toupper((unsigned char)*p);
        uint64_t bpp_num = 0, bpp_den = 1;
        if (strcmp(gs_fmt, "PSMCT32") == 0 || strcmp(gs_fmt, "PSMCT24") == 0 || strcmp(gs_fmt, "PSMZ32") == 0 || strcmp(gs_fmt, "PSMZ24") == 0) { bpp_num = 4; }
        else if (strcmp(gs_fmt, "PSMCT16") == 0 || strcmp(gs_fmt, "PSMCT16S") == 0 || strcmp(gs_fmt, "PSMZ16") == 0 || strcmp(gs_fmt, "PSMZ16S") == 0) { bpp_num = 2; }
        else if (strcmp(gs_fmt, "PSMT8") == 0) { bpp_num = 1; }
        else if (strcmp(gs_fmt, "PSMT4") == 0) { bpp_num = 1; bpp_den = 2; }
        else {
            send_json(client, 400, "{\"error\":\"Unsupported PS2 GS format (PSMCT32|PSMCT24|PSMCT16|PSMCT16S|PSMT8|PSMT4|PSMZ32|PSMZ24|PSMZ16|PSMZ16S)\"}");
            return;
        }
        uint64_t bytes = (w * h * bpp_num + bpp_den - 1u) / bpp_den;
        uint64_t gs_blocks = (bytes + 255u) / 256u; /* 256-byte GS VRAM block */
        uint64_t gs_pages = (bytes + 8191u) / 8192u; /* 8 KiB GS VRAM page */
        uint64_t gs_fbw = (w + 63u) / 64u;           /* GS FBW register (64-pixel units) */
        char resp[512];
        snprintf(resp, sizeof(resp),
                 "{\"gs_format\":\"%s\",\"width\":%" PRIu64 ",\"height\":%" PRIu64 ","
                 "\"bytes\":%" PRIu64 ",\"gs_fbw_64px\":%" PRIu64 ",\"gs_blocks_256b\":%" PRIu64 ",\"gs_pages_8kb\":%" PRIu64 ","
                 "\"fits_4mb_gs_vram\":%s,\"backwards_compatible_hw\":%s,\"has_gs_hw\":%s,"
                 "\"bc_mode\":\"%s\",\"hardware_status\":\"Not assessed\"}",
                 gs_fmt, w, h, bytes, gs_fbw, gs_blocks, gs_pages,
                 bytes <= (4u * 1024u * 1024u) ? "true" : "false",
                 ps2_info.has_ps2_hw ? "true" : "false", ps2_info.has_gs_hw ? "true" : "false", ps2_info.bc_mode);
        send_json(client, 200, resp);
        snprintf(last_status, sizeof(last_status), "/ps2-check %s %" PRIu64 "x%" PRIu64, gs_fmt, w, h);
        return;
    }
    char hex[256] = {0};
    if (!json_get_str(body, "header_hex", hex, sizeof(hex))) {
        handle_ps2_info(client);
        return;
    }
    uint8_t raw[64];
    memset(raw, 0, sizeof(raw));
    int nb = parse_hex_any(hex, raw, sizeof(raw));
    if (nb < 4) {
        send_json(client, 400, "{\"error\":\"Provide at least 4 bytes (8 hex chars) in header_hex\"}");
        return;
    }
    const char *kind = "unknown";
    const char *cpu_hint = "unknown";
    int valid = 0;
    uint16_t e_type = 0;
    uint32_t entry = 0;
    if (nb >= 28 && raw[0] == 0x7F && raw[1] == 'E' && raw[2] == 'L' && raw[3] == 'F') {
        uint8_t cls = raw[4], end = raw[5];
        e_type = (uint16_t)raw[16] | ((uint16_t)raw[17] << 8);
        uint16_t mach = (uint16_t)raw[18] | ((uint16_t)raw[19] << 8);
        entry = (uint32_t)raw[24] | ((uint32_t)raw[25] << 8) | ((uint32_t)raw[26] << 16) | ((uint32_t)raw[27] << 24);
        if (cls == 1 && end == 1 && mach == 8) {
            if (e_type == 0xFF80u || e_type == 0xFF81u) {
                kind = "ps2_iop_irx";
                cpu_hint = "MIPS R3000A (IOP)";
                valid = 1;
            } else if (e_type == 0x0002u) {
                kind = "ps2_ee_elf32_le";
                cpu_hint = "MIPS R5900 (EE)";
                valid = 1;
            } else {
                kind = "ps2_mips_elf32_other";
                cpu_hint = "MIPS ELF32 LE";
                valid = 1;
            }
        } else {
            kind = "non_ps2_elf";
        }
    } else if (raw[0] == 'P' && raw[1] == 'S' && raw[2] == '2' && raw[3] == 0) {
        kind = "ps2_classics_bin_enc";
        cpu_hint = "ps2_netemu (encrypted)";
        valid = 1;
    }
    char resp[512];
    snprintf(resp, sizeof(resp),
             "{\"kind\":\"%s\",\"cpu\":\"%s\",\"valid\":%s,\"e_type\":\"0x%04x\",\"entry\":\"0x%08" PRIx32 "\","
             "\"works_on_non_phat\":true,\"backwards_compatible_hw\":%s,\"bc_mode\":\"%s\","
             "\"hardware_status\":\"Not assessed\"}",
             kind, cpu_hint, valid ? "true" : "false", (unsigned)e_type, entry,
             ps2_info.has_ps2_hw ? "true" : "false", ps2_info.bc_mode);
    send_json(client, 200, resp);
    snprintf(last_status, sizeof(last_status), "/ps2-check %s", kind);
}

static void handle_ppc_op(int client, const char *body) {
    char op[32] = {0}, resp[512];
    if (!json_get_str(body, "op", op, sizeof(op))) {
        send_json(client, 400, "{\"error\":\"Missing op (rlwinm|cntlzw|cntlzd|addc)\"}");
        return;
    }

    if (strcmp(op, "rlwinm") == 0) {
        uint64_t ra64 = 0, sh = 0, mb = 0, me = 0;
        if (!json_get_u64(body, "ra", &ra64) || !json_get_u64(body, "sh", &sh) ||
            !json_get_u64(body, "mb", &mb) || !json_get_u64(body, "me", &me) ||
            sh > 31 || mb > 31 || me > 31) {
            send_json(client, 400, "{\"error\":\"rlwinm requires ra and sh,mb,me in 0..31\"}");
            return;
        }
        uint32_t m_hi = 0xFFFFFFFFu >> (uint32_t)mb;
        uint32_t m_lo = 0xFFFFFFFFu << (uint32_t)(31 - me);
        uint32_t mask = (mb <= me) ? (m_hi & m_lo) : (m_hi | m_lo);
        uint64_t mask64 = (mb <= me) ? (uint64_t)mask : (0xFFFFFFFF00000000ULL | (uint64_t)mask);
        uint64_t a_in = (uint64_t)(uint32_t)ra64, sh_in = sh;
        uint64_t r_rot = 0, res = 0;
        uint32_t cr = 0;
        __asm__ volatile (
            "rlwnm %0, %1, %2, 0, 31\n\t"
            : "=&r"(r_rot)
            : "r"(a_in), "r"(sh_in)
        );
        uint64_t dup64 = ((uint64_t)(uint32_t)r_rot << 32) | (uint64_t)(uint32_t)r_rot;
        __asm__ volatile (
            "and. %0, %2, %3\n\t"
            "mfcr %1\n\t"
            : "=&r"(res), "=r"(cr)
            : "r"(dup64), "r"(mask64)
            : "cr0"
        );
        uint32_t r32 = (uint32_t)res;
        int32_t s32 = (int32_t)r32;
        uint32_t cr0_64 = (cr >> 28) & 0xFu;
        uint32_t cr0_32 = (s32 < 0 ? 8u : (s32 > 0 ? 4u : 2u)) | (cr0_64 & 1u);
        snprintf(resp, sizeof(resp),
                 "{\"op\":\"rlwinm\",\"result_u32\":%" PRIu32 ",\"result_hex\":\"0x%08" PRIx32 "\","
                 "\"result_u64\":%" PRIu64 ",\"result_u64_hex\":\"0x%016" PRIx64 "\","
                 "\"mask_hex\":\"0x%08" PRIx32 "\",\"mask64_hex\":\"0x%016" PRIx64 "\","
                 "\"cr0_64\":%" PRIu32 ",\"cr0_32\":%" PRIu32 "}",
                 r32, r32, res, res, mask, mask64, cr0_64, cr0_32);
        send_json(client, 200, resp);
        snprintf(last_status, sizeof(last_status), "/ppc-op rlwinm -> 0x%08" PRIx32, r32);
    } else if (strcmp(op, "cntlzw") == 0) {
        uint64_t ra64 = 0;
        if (!json_get_u64(body, "ra", &ra64)) { send_json(client, 400, "{\"error\":\"cntlzw requires ra\"}"); return; }
        uint32_t a32 = (uint32_t)ra64, res = 0, cr = 0;
        __asm__ volatile ("cntlzw. %0, %2\n\tmfcr %1\n\t" : "=&r"(res), "=r"(cr) : "r"(a32) : "cr0");
        snprintf(resp, sizeof(resp), "{\"op\":\"cntlzw\",\"result\":%" PRIu32 ",\"cr0\":%" PRIu32 "}", res, (cr >> 28) & 0xFu);
        send_json(client, 200, resp);
        snprintf(last_status, sizeof(last_status), "/ppc-op cntlzw -> %" PRIu32, res);
    } else if (strcmp(op, "cntlzd") == 0) {
        uint64_t ra64 = 0, res = 0;
        if (!json_get_u64(body, "ra", &ra64)) { send_json(client, 400, "{\"error\":\"cntlzd requires ra\"}"); return; }
        uint32_t cr = 0;
        __asm__ volatile ("cntlzd. %0, %2\n\tmfcr %1\n\t" : "=&r"(res), "=r"(cr) : "r"(ra64) : "cr0");
        snprintf(resp, sizeof(resp), "{\"op\":\"cntlzd\",\"result\":%" PRIu64 ",\"cr0\":%" PRIu32 "}", res, (cr >> 28) & 0xFu);
        send_json(client, 200, resp);
        snprintf(last_status, sizeof(last_status), "/ppc-op cntlzd -> %" PRIu64, res);
    } else if (strcmp(op, "addc") == 0) {
        uint64_t ra64 = 0, rb64 = 0;
        if (!json_get_u64(body, "ra", &ra64) || !json_get_u64(body, "rb", &rb64)) {
            send_json(client, 400, "{\"error\":\"addc requires ra and rb\"}");
            return;
        }
        uint64_t res = 0, xer = 0;
        uint32_t cr = 0;
        __asm__ volatile (
            "addc. %0, %3, %4\n\tmfcr %1\n\tmfxer %2\n\t"
            : "=&r"(res), "=&r"(cr), "=r"(xer) : "r"(ra64), "r"(rb64) : "cr0", "xer"
        );
        uint32_t r32 = (uint32_t)res;
        uint32_t carry_64 = (uint32_t)((xer >> 29) & 1u);
        uint32_t carry_32 = (uint32_t)(((uint64_t)(uint32_t)ra64 + (uint64_t)(uint32_t)rb64) >> 32);
        snprintf(resp, sizeof(resp),
                 "{\"op\":\"addc\",\"result_u64\":%" PRIu64 ",\"result_u64_hex\":\"0x%016" PRIx64 "\","
                 "\"result_u32\":%" PRIu32 ",\"result_u32_hex\":\"0x%08" PRIx32 "\","
                 "\"carry_64\":%" PRIu32 ",\"carry_32\":%" PRIu32 ",\"cr0_64\":%" PRIu32 ",\"xer_hex\":\"0x%08" PRIx32 "\"}",
                 res, res, r32, r32, carry_64, carry_32, (cr >> 28) & 0xFu, (uint32_t)xer);
        send_json(client, 200, resp);
        snprintf(last_status, sizeof(last_status), "/ppc-op addc -> ca64=%" PRIu32 " ca32=%" PRIu32, carry_64, carry_32);
    } else {
        send_json(client, 400, "{\"error\":\"Unsupported op (use rlwinm, cntlzw, cntlzd, or addc)\"}");
    }
}

static void handle_ppc_fpu(int client, const char *body) {
    char op[32] = {0}, resp[512];
    if (!json_get_str(body, "op", op, sizeof(op))) {
        send_json(client, 400, "{\"error\":\"Missing op (fmadd|fmadds|fmsub|fres|frsqrte)\"}");
        return;
    }

    double a = 0.0, b = 0.0, c = 0.0, res = 0.0, fpscr_d = 0.0;
    double saved_fpscr_d = 0.0, clean_fpscr_d = 0.0;
    uint64_t saved_u64 = 0, clean_u64 = 0;
    const char *formula = "";

    __asm__ volatile ("mffs %0" : "=f"(saved_fpscr_d));
    memcpy(&saved_u64, &saved_fpscr_d, 8);
    clean_u64 = saved_u64 & 0x07ULL;
    memcpy(&clean_fpscr_d, &clean_u64, 8);

    if (strcmp(op, "fmadd") == 0 || strcmp(op, "fmadds") == 0 || strcmp(op, "fmsub") == 0) {
        if (!json_get_f64(body, "a", &a) || !json_get_f64(body, "b", &b) || !json_get_f64(body, "c", &c)) {
            send_json(client, 400, "{\"error\":\"fmadd/fmadds/fmsub require a, b, and c\"}");
            return;
        }
        if (strcmp(op, "fmadd") == 0) {
            formula = "(a * b) + c";
            __asm__ volatile (
                "mtfsf 0xff, %5\n\tfmadd %0, %2, %3, %4\n\tmffs %1\n\tmtfsf 0xff, %6\n\t"
                : "=&f"(res), "=&f"(fpscr_d) : "f"(a), "f"(b), "f"(c), "f"(clean_fpscr_d), "f"(saved_fpscr_d));
        } else if (strcmp(op, "fmadds") == 0) {
            formula = "f32((a * b) + c)";
            __asm__ volatile (
                "mtfsf 0xff, %5\n\tfmadds %0, %2, %3, %4\n\tmffs %1\n\tmtfsf 0xff, %6\n\t"
                : "=&f"(res), "=&f"(fpscr_d) : "f"(a), "f"(b), "f"(c), "f"(clean_fpscr_d), "f"(saved_fpscr_d));
        } else {
            formula = "(a * b) - c";
            __asm__ volatile (
                "mtfsf 0xff, %5\n\tfmsub %0, %2, %3, %4\n\tmffs %1\n\tmtfsf 0xff, %6\n\t"
                : "=&f"(res), "=&f"(fpscr_d) : "f"(a), "f"(b), "f"(c), "f"(clean_fpscr_d), "f"(saved_fpscr_d));
        }
    } else if (strcmp(op, "fres") == 0) {
        if (!json_get_f64(body, "a", &a)) { send_json(client, 400, "{\"error\":\"fres requires a\"}"); return; }
        formula = "~1.0 / a (f32 est)";
        __asm__ volatile (
            "mtfsf 0xff, %3\n\tfres %0, %2\n\tmffs %1\n\tmtfsf 0xff, %4\n\t"
            : "=&f"(res), "=&f"(fpscr_d) : "f"(a), "f"(clean_fpscr_d), "f"(saved_fpscr_d));
    } else if (strcmp(op, "frsqrte") == 0) {
        if (!json_get_f64(body, "a", &a)) { send_json(client, 400, "{\"error\":\"frsqrte requires a\"}"); return; }
        formula = "~1.0 / sqrt(a) (f64 est)";
        __asm__ volatile (
            "mtfsf 0xff, %3\n\tfrsqrte %0, %2\n\tmffs %1\n\tmtfsf 0xff, %4\n\t"
            : "=&f"(res), "=&f"(fpscr_d) : "f"(a), "f"(clean_fpscr_d), "f"(saved_fpscr_d));
    } else {
        send_json(client, 400, "{\"error\":\"Unsupported FPU op (use fmadd, fmadds, fmsub, fres, or frsqrte)\"}");
        return;
    }

    uint64_t r64_bits = 0, fpscr_u64 = 0;
    float r32 = (float)res;
    uint32_t r32_bits = 0;
    memcpy(&r64_bits, &res, 8);
    memcpy(&r32_bits, &r32, 4);
    memcpy(&fpscr_u64, &fpscr_d, 8);
    uint32_t fpscr = (uint32_t)fpscr_u64;

    snprintf(resp, sizeof(resp),
             "{\"op\":\"%s\",\"formula\":\"%s\",\"result_f64\":\"%.17g\","
             "\"result_f64_hex\":\"0x%016" PRIx64 "\",\"result_f32\":\"%.9g\","
             "\"result_f32_hex\":\"0x%08" PRIx32 "\",\"fpscr_hex\":\"0x%08" PRIx32 "\",\"fprf\":%" PRIu32 "}",
             op, formula, res, r64_bits, r32, r32_bits, fpscr, (fpscr >> 12) & 0x1Fu);
    send_json(client, 200, resp);
    snprintf(last_status, sizeof(last_status), "/ppc-fpu %s -> %.8g", op, res);
}

static void handle_ppc_vmx(int client, const char *body) {
    char op[32] = {0}, va_hex[40] = {0}, vb_hex[40] = {0}, vc_hex[40] = {0};
    if (!json_get_str(body, "op", op, sizeof(op)) ||
        !json_get_str(body, "va", va_hex, sizeof(va_hex)) ||
        !json_get_str(body, "vb", vb_hex, sizeof(vb_hex))) {
        send_json(client, 400, "{\"error\":\"Requires op (vperm|vmaddfp|vnmsubfp|vaddfp), va, and vb (32 hex chars each)\"}");
        return;
    }

    vmx_reg_t va, vb, vc, res;
    memset(&va, 0, sizeof(va));
    memset(&vb, 0, sizeof(vb));
    memset(&vc, 0, sizeof(vc));
    memset(&res, 0, sizeof(res));

    if (parse_hex_any(va_hex, va.u8, 16) != 16 || parse_hex_any(vb_hex, vb.u8, 16) != 16) {
        send_json(client, 400, "{\"error\":\"va and vb must each be 32 hex chars (16 bytes)\"}");
        return;
    }

    int need_vc = (strcmp(op, "vaddfp") != 0);
    if (need_vc) {
        if (!json_get_str(body, "vc", vc_hex, sizeof(vc_hex)) || parse_hex_any(vc_hex, vc.u8, 16) != 16) {
            send_json(client, 400, "{\"error\":\"vc must be 32 hex chars (16 bytes) for this VMX op\"}");
            return;
        }
    }

    const char *formula = "";
    if (strcmp(op, "vperm") == 0) {
        formula = "perm(va, vb, vc)";
        __vector unsigned char r_u8;
        __asm__ volatile ("vperm %0, %1, %2, %3\n\t" : "=v"(r_u8) : "v"(va.vu8), "v"(vb.vu8), "v"(vc.vu8));
        res.vu8 = r_u8;
    } else if (strcmp(op, "vmaddfp") == 0) {
        formula = "(va * vb) + vc";
        __vector float r_f32;
        __asm__ volatile ("vmaddfp %0, %1, %2, %3\n\t" : "=v"(r_f32) : "v"(va.vf32), "v"(vb.vf32), "v"(vc.vf32));
        res.vf32 = r_f32;
    } else if (strcmp(op, "vnmsubfp") == 0) {
        formula = "-((va * vb) - vc)";
        __vector float r_f32;
        __asm__ volatile ("vnmsubfp %0, %1, %2, %3\n\t" : "=v"(r_f32) : "v"(va.vf32), "v"(vb.vf32), "v"(vc.vf32));
        res.vf32 = r_f32;
    } else if (strcmp(op, "vaddfp") == 0) {
        formula = "va + vb";
        __vector float r_f32;
        __asm__ volatile ("vaddfp %0, %1, %2\n\t" : "=v"(r_f32) : "v"(va.vf32), "v"(vb.vf32));
        res.vf32 = r_f32;
    } else {
        send_json(client, 400, "{\"error\":\"Unsupported VMX op (use vperm, vmaddfp, vnmsubfp, or vaddfp)\"}");
        return;
    }

    char hex_out[33];
    for (int i = 0; i < 16; i++) snprintf(hex_out + i * 2, 3, "%02x", res.u8[i]);
    hex_out[32] = '\0';

    char resp[512];
    snprintf(resp, sizeof(resp),
             "{\"op\":\"%s\",\"formula\":\"%s\",\"endian\":\"big\",\"result_hex\":\"%s\","
             "\"lanes_u32\":[%" PRIu32 ",%" PRIu32 ",%" PRIu32 ",%" PRIu32 "],"
             "\"lanes_f32\":[\"%.9g\",\"%.9g\",\"%.9g\",\"%.9g\"]}",
             op, formula, hex_out,
             res.u32[0], res.u32[1], res.u32[2], res.u32[3],
             res.f32[0], res.f32[1], res.f32[2], res.f32[3]);
    send_json(client, 200, resp);
    snprintf(last_status, sizeof(last_status), "/ppc-vmx %s OK", op);
}

static void handle_be_struct(int client, const char *body) {
    char fmt[MAX_STRUCT_FMT + 2] = {0};
    char hex[MAX_STRUCT_BYTES * 2 + 4] = {0};
    if (!json_get_str(body, "fmt", fmt, sizeof(fmt)) || !json_get_str(body, "hex", hex, sizeof(hex))) {
        send_json(client, 400, "{\"error\":\"Missing fmt or hex (max 32 fields / 128 bytes)\"}");
        return;
    }

    const char *fp = (fmt[0] == '>') ? fmt + 1 : fmt;
    if (!fp[0]) { send_json(client, 400, "{\"error\":\"Empty format string\"}"); return; }

    size_t need = 0;
    for (const char *p = fp; *p; p++) {
        switch (*p) {
            case 'b': case 'B': case 'x': need += 1; break;
            case 'h': case 'H': need += 2; break;
            case 'i': case 'I': case 'f': need += 4; break;
            case 'q': case 'Q': case 'd': need += 8; break;
            default:
                send_json(client, 400, "{\"error\":\"Unsupported fmt char (allowed: >bBhHiIqQfdx)\"}");
                return;
        }
    }

    if (need > MAX_STRUCT_BYTES) {
        send_json(client, 400, "{\"error\":\"Struct format exceeds 128-byte limit\"}");
        return;
    }

    uint8_t raw[MAX_STRUCT_BYTES];
    int nbytes = parse_hex_any(hex, raw, sizeof(raw));
    if (nbytes < 0 || (size_t)nbytes != need) {
        char err[128];
        snprintf(err, sizeof(err), "{\"error\":\"Byte length mismatch: fmt needs %lu bytes, got %d\"}", (unsigned long)need, nbytes);
        send_json(client, 400, err);
        return;
    }

    char resp[1536];
    int pos = snprintf(resp, sizeof(resp), "{\"endian\":\"big\",\"bytes\":%lu,\"values\":[", (unsigned long)need);
    if (pos < 0 || (size_t)pos >= sizeof(resp) - 8) { send_json(client, 400, "{\"error\":\"Response buffer exceeded\"}"); return; }
    size_t off = 0;
    int first = 1;

    for (const char *p = fp; *p; p++) {
        if (*p == 'x') { off += 1; continue; }
        if ((size_t)pos >= sizeof(resp) - 48) { send_json(client, 400, "{\"error\":\"Response buffer exceeded\"}"); return; }
        if (!first) resp[pos++] = ',';
        first = 0;

        size_t rem = sizeof(resp) - (size_t)pos;
        int w = 0;
        switch (*p) {
            case 'b': { int8_t v; memcpy(&v, raw + off, 1); off += 1; w = snprintf(resp + pos, rem, "%" PRId8, v); break; }
            case 'B': { uint8_t v; memcpy(&v, raw + off, 1); off += 1; w = snprintf(resp + pos, rem, "%" PRIu8, v); break; }
            case 'h': { int16_t v; memcpy(&v, raw + off, 2); off += 2; w = snprintf(resp + pos, rem, "%" PRId16, v); break; }
            case 'H': { uint16_t v; memcpy(&v, raw + off, 2); off += 2; w = snprintf(resp + pos, rem, "%" PRIu16, v); break; }
            case 'i': { int32_t v; memcpy(&v, raw + off, 4); off += 4; w = snprintf(resp + pos, rem, "%" PRId32, v); break; }
            case 'I': { uint32_t v; memcpy(&v, raw + off, 4); off += 4; w = snprintf(resp + pos, rem, "%" PRIu32, v); break; }
            case 'q': { int64_t v; memcpy(&v, raw + off, 8); off += 8; w = snprintf(resp + pos, rem, "%" PRId64, v); break; }
            case 'Q': { uint64_t v; memcpy(&v, raw + off, 8); off += 8; w = snprintf(resp + pos, rem, "%" PRIu64, v); break; }
            case 'f': { float v; memcpy(&v, raw + off, 4); off += 4; w = snprintf(resp + pos, rem, "\"%.9g\"", v); break; }
            case 'd': { double v; memcpy(&v, raw + off, 8); off += 8; w = snprintf(resp + pos, rem, "\"%.17g\"", v); break; }
            default: break;
        }
        if (w < 0 || (size_t)w >= rem - 4) { send_json(client, 400, "{\"error\":\"Response buffer exceeded\"}"); return; }
        pos += w;
    }
    snprintf(resp + pos, sizeof(resp) - (size_t)pos, "]}");
    send_json(client, 200, resp);
    snprintf(last_status, sizeof(last_status), "/be-struct %luB OK", (unsigned long)need);
}

static int net_served = 0;
static void process_request(int client, char *buf, int n, uint32_t peer_ip);

static void poll_network(void) {
    if (!server_active || server_fd < 0) return;

    struct sockaddr_in peer;
    socklen_t peer_len = sizeof(peer);
    int client = accept(server_fd, (struct sockaddr *)&peer, &peer_len);
    if (client < 0) return;
    net_served = 1;
    last_net_ms = oracle_now_ms();

    int blk = 0;
    setsockopt(client, SOL_SOCKET, SO_NBIO, &blk, sizeof(blk));
#ifdef TCP_NODELAY
    int nd = 1;
    setsockopt(client, IPPROTO_TCP, TCP_NODELAY, &nd, sizeof(nd));
#endif
    struct timeval tv = { .tv_sec = 0, .tv_usec = CHUNK_TIMEOUT_MS * 1000 };
    setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    if (!oracle_peer_allowed(ntohl(peer.sin_addr.s_addr), my_ip, my_mask)) {
        blocked_count++; log_push(TVUI_YELLOW, "Blocked non-LAN peer"); dirty = 1; client_close(client); return;
    }

    static char buf[BUF_SIZE];
    loop_stage = "network: reading";
    int n = recv_http_request(client, buf, sizeof(buf));
    if (n == -2) { send_json(client, 413, "{\"error\":\"Request too large\"}"); client_close(client); return; }
    if (n == -3) { send_json(client, 400, "{\"error\":\"Invalid Content-Length or chunked unsupported\"}"); client_close(client); return; }
    if (n == -4) { send_json(client, 411, "{\"error\":\"Content-Length header required\"}"); client_close(client); return; }
    if (n == -5) { send_json(client, 400, "{\"error\":\"Incomplete HTTP request body or timeout\"}"); client_close(client); return; }
    if (n <= 0) { client_close(client); return; }
    loop_stage = "network: answering";
    process_request(client, buf, n, ntohl(peer.sin_addr.s_addr));
}

static void process_request(int client, char *buf, int n, uint32_t peer_ip) {
    char *hdr_end = strstr(buf, "\r\n\r\n");
    if (!hdr_end) { send_json(client, 400, "{\"error\":\"Malformed HTTP\"}"); client_close(client); return; }
    *hdr_end = '\0';
    char *body = hdr_end + 4;

    if (!oracle_check_request(buf)) {
        blocked_count++; log_push(TVUI_YELLOW, "Blocked bad Host/Origin (403)"); dirty = 1;
        send_json(client, 403, "{\"error\":\"Open the console by its IP address; requests from other sites are refused\"}");
        client_close(client);
        return;
    }

    {
        oracle_reply_t page;
        if (oracle_page(buf, &page)) {
            send_html(client, page.body, page.len);
            client_close(client);
            return;
        }
    }
    if (strncmp(buf, "HEAD / ", 7) == 0) {
        send_html(client, NULL, 0);
        client_close(client);
        return;
    }
    if (strncmp(buf, "GET /favicon.ico ", 17) == 0) {
        static const char nc[] = "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n";
        send_all(client, nc, sizeof(nc) - 1);
        client_close(client);
        return;
    }

    char got_key[72] = {0};
    uint32_t now_ms = oracle_now_ms();
    get_header_value(buf, "X-API-Key", got_key, sizeof(got_key));
    int auth = oracle_auth(peer_ip, got_key, api_key, now_ms);
    secure_wipe(got_key, sizeof(got_key));
    if (auth != ORACLE_AUTH_OK) {
        blocked_count++; log_push(TVUI_YELLOW, auth == ORACLE_AUTH_LOCKED ? "Auth lockout (429)" : "Rejected bad API key (401)"); dirty = 1;
        if (auth == ORACLE_AUTH_LOCKED)
            send_json(client, 429, "{\"error\":\"Too many wrong keys from this address; try again later\"}");
        else
            send_json(client, 401, "{\"error\":\"Invalid or missing X-API-Key\"}");
        client_close(client);
        return;
    }

    last_net_ms = now_ms;

    if (strncmp(buf, "GET /api/status ", 16) == 0) {
        char st_resp[1536], safe_model[112], safe_status[128];
        json_escape_copy(safe_model, sizeof(safe_model), oracle_model());
        json_escape_copy(safe_status, sizeof(safe_status), last_status);
        snprintf(st_resp, sizeof(st_resp),
                 "{\"build\":\"" BUILD_STAMP "\",\"ip\":\"%s\",\"port\":%d,\"running\":%s,\"requests\":%d,\"blocked\":%d,"
                 "\"endian\":\"big\",\"arch\":\"Cell PPU64 + VMX + RSX\",\"mode_bits\":64,\"cache_line_bytes\":128,\"model\":\"%s\",\"last_status\":\"%s\","
                 "\"rsx\":{\"ready\":%s,\"hw_selftest_ok\":%s,\"fence_ping_us\":%u,\"vram_mb\":%u,\"core_mhz\":%u,\"mem_mhz\":%u,\"width\":%d,\"height\":%d},"
                 "\"ps2\":{\"backwards_compatible_hw\":%s,\"has_ee_hw\":%s,\"has_gs_hw\":%s,\"bc_mode\":\"%s\",\"emu_hint\":\"%s\",\"ps2emu_flash_present\":%s,\"ps2_netemu_present\":%s},"
                 "\"oracle\":{\"target\":\"%s\",\"hash\":\"%s\",\"ops\":%u,\"sweep_masks\":true}}",
                 ps3_ip, current_port, server_active ? "true" : "false",
                 req_count, blocked_count, safe_model, safe_status,
                 rsx_info.ready ? "true" : "false", rsx_info.hw_ok ? "true" : "false", (unsigned)rsx_info.ping_us,
                 (unsigned)rsx_info.vram_mb, (unsigned)rsx_info.core_mhz, (unsigned)rsx_info.mem_mhz, rsx_info.width, rsx_info.height,
                 ps2_info.has_ps2_hw ? "true" : "false", ps2_info.has_ee_hw ? "true" : "false",
                 ps2_info.has_gs_hw ? "true" : "false", ps2_info.bc_mode, ps2_info.emu_hint,
                 ps2_info.has_ps2emu_dir ? "true" : "false", ps2_info.has_ps2_netemu ? "true" : "false",
                 oracle_target, oracle_table_hash, oracle_num_ops);
        send_json(client, 200, st_resp);
        client_close(client);
        return;
    }
    if (strncmp(buf, "GET /api/rsx ", 13) == 0) {
        handle_rsx_info(client);
        client_close(client);
        return;
    }
    if (strncmp(buf, "GET /api/ps2 ", 13) == 0) {
        handle_ps2_info(client);
        client_close(client);
        return;
    }
    if (strncmp(buf, "GET /api/logs ", 14) == 0) {
        static char lresp[4096];
        int lp = snprintf(lresp, sizeof(lresp), "{\"total\":%u,\"capacity\":%u,\"entries\":[", log_total, (unsigned)LOG_CAP);
        unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
        int first_e = 1;
        for (unsigned k = 0; k < avail && lp > 0 && (size_t)lp < sizeof(lresp) - 128; k++) {
            unsigned idx = (log_head + LOG_CAP - 1u - k) % LOG_CAP;
            const log_entry_t *e = &app_logs[idx];
            char esc[LOG_TEXT_LEN * 2];
            json_escape_copy(esc, sizeof(esc), e->text);
            size_t rem = sizeof(lresp) - (size_t)lp;
            int w = snprintf(lresp + lp, rem, "%s{\"ms\":%u,\"msg\":\"%s\"}", first_e ? "" : ",", (unsigned)e->ms, esc);
            if (w < 0 || (size_t)w >= rem - 4) break;
            lp += w;
            first_e = 0;
        }
        if (lp < 0 || (size_t)lp >= sizeof(lresp) - 3) lp = (int)sizeof(lresp) - 3;
        memcpy(lresp + lp, "]}", 3);
        send_json(client, 200, lresp);
        client_close(client);
        return;
    }

    req_count++;
    dirty = 1;
    last_http_status = 200;
    oracle_last_call[0] = '\0';
    {
        oracle_reply_t orr;
        size_t body_len = (size_t)n - (size_t)(body - buf);
        if (oracle_route(buf, (const uint8_t *)body, body_len, &orr)) {
            send_reply(client, &orr);
            const char *pth = strchr(buf, ' ');
            char pathtxt[25] = {0};
            int plen = 0;
            if (pth) {
                pth++;
                while (pth[plen] && pth[plen] != ' ' && plen < 24) {
                    char ch = pth[plen];
                    pathtxt[plen++] = (isalnum((unsigned char)ch) || ch == '/' || ch == '-' || ch == '_') ? ch : '?';
                }
            }
            snprintf(last_status, sizeof(last_status), "oracle %s -> %d", pathtxt, orr.status);
            if (strncmp(buf, "GET ", 4) != 0) recent_push(oracle_last_call[0] ? oracle_last_call : pathtxt, orr.status);
            client_close(client);
            return;
        }
    }

    char expr[MAX_EXPR] = {0}, expected[MAX_EXPR] = {0}, hex[32] = {0}, resp[512];
    if (strncmp(buf, "POST /rsx-test ", 15) == 0) {
        handle_rsx_test(client);
    } else if (strncmp(buf, "POST /rsx-surface ", 18) == 0) {
        handle_rsx_surface(client, body);
    } else if (strncmp(buf, "POST /ps2-check ", 16) == 0) {
        handle_ps2_check(client, body);
    } else if (strncmp(buf, "POST /solve ", 12) == 0 && json_get_str(body, "expression", expr, sizeof(expr))) {
        if (!valid_math_expr(expr)) {
            send_json(client, 400, "{\"error\":\"Invalid expression or nesting > 16\"}");
        } else {
            normalize_expr(expr);
            int err = 0;
            double val = te_interp(expr, &err);
            if (err || isnan(val) || isinf(val)) {
                send_json(client, 400, "{\"error\":\"Parse error or non-finite result\"}");
            } else {
                snprintf(resp, sizeof(resp), "{\"numeric\":\"%.15g\"}", val);
                send_json(client, 200, resp);
                snprintf(last_status, sizeof(last_status), "/solve -> %.10g", val);
            }
        }
    } else if (strncmp(buf, "POST /verify ", 13) == 0 &&
               json_get_str(body, "expression", expr, sizeof(expr)) &&
               json_get_str(body, "expected", expected, sizeof(expected))) {
        if (!valid_math_expr(expr) || !valid_math_expr(expected)) {
            send_json(client, 400, "{\"error\":\"Invalid expression or nesting > 16\"}");
        } else {
            normalize_expr(expr);
            normalize_expr(expected);
            int e1 = 0, e2 = 0;
            double lhs = te_interp(expr, &e1), rhs = te_interp(expected, &e2);
            if (e1 || e2 || isnan(lhs) || isinf(lhs) || isnan(rhs) || isinf(rhs)) {
                send_json(client, 400, "{\"error\":\"Parse error or non-finite result\"}");
            } else {
                double diff = fabs(lhs - rhs);
                double scale = fmax(fabs(lhs), fabs(rhs));
                int ok = (diff <= 1e-9 * scale) || (diff <= 1e-12);
                snprintf(resp, sizeof(resp),
                         "{\"is_correct\":%s,\"computed_numeric\":\"%.15g\",\"difference\":\"%.15g\"}",
                         ok ? "true" : "false", lhs, lhs - rhs);
                send_json(client, 200, resp);
                snprintf(last_status, sizeof(last_status), "/verify -> %s", ok ? "TRUE" : "FALSE");
            }
        }
    } else if (strncmp(buf, "POST /be-decode ", 16) == 0 && json_get_str(body, "hex", hex, sizeof(hex))) {
        uint8_t raw[8] = {0};
        int nbytes = parse_hex_any(hex, raw, sizeof(raw));
        if (nbytes == 4) {
            uint32_t u32; int32_t i32; float f32;
            memcpy(&u32, raw, 4); memcpy(&i32, raw, 4); memcpy(&f32, raw, 4);
            snprintf(resp, sizeof(resp),
                     "{\"bytes\":4,\"endian\":\"big\",\"uint32\":%" PRIu32 ",\"int32\":%" PRId32 ",\"float32\":\"%.9g\"}",
                     u32, i32, f32);
            send_json(client, 200, resp);
            snprintf(last_status, sizeof(last_status), "/be-decode 4B -> %" PRIu32, u32);
        } else if (nbytes == 8) {
            uint64_t u64; int64_t i64; double f64;
            memcpy(&u64, raw, 8); memcpy(&i64, raw, 8); memcpy(&f64, raw, 8);
            snprintf(resp, sizeof(resp),
                     "{\"bytes\":8,\"endian\":\"big\",\"uint64\":%" PRIu64 ",\"int64\":%" PRId64 ",\"float64\":\"%.17g\"}",
                     u64, i64, f64);
            send_json(client, 200, resp);
            snprintf(last_status, sizeof(last_status), "/be-decode 8B OK");
        } else {
            send_json(client, 400, "{\"error\":\"Provide 8 or 16 hex chars (4 or 8 bytes)\"}");
        }
    } else if (strncmp(buf, "POST /be-struct ", 16) == 0) {
        handle_be_struct(client, body);
    } else if (strncmp(buf, "POST /ppc-op ", 13) == 0) {
        handle_ppc_op(client, body);
    } else if (strncmp(buf, "POST /ppc-fpu ", 14) == 0) {
        handle_ppc_fpu(client, body);
    } else if (strncmp(buf, "POST /ppc-vmx ", 14) == 0) {
        handle_ppc_vmx(client, body);
    } else {
        send_json(client, 404, "{\"error\":\"Unknown endpoint or oversized field\"}");
    }

    if (last_http_status == 200) {
        recent_push(last_status, 200);
    } else {
        char what[25] = {0};
        const char *pth = strchr(buf, ' ');
        for (int k = 0; pth && pth[k + 1] && pth[k + 1] != ' ' && k < 24; k++)
            what[k] = isalnum((unsigned char)pth[k + 1]) || strchr("/-_", pth[k + 1]) ? pth[k + 1] : '?';
        recent_push(what[0] ? what : "req", last_http_status);
    }
    client_close(client);
}

/* ---------------------------------------------------------------- USB link */

static uint8_t link_req[BUF_SIZE];
static uint8_t link_reply_buf[BUF_SIZE + 2048];
static uint8_t bt_req[BUF_SIZE];
static uint8_t bt_reply_buf[BUF_SIZE + 2048];
static int link_on, bt_on;

static int link_write(const uint8_t *p, size_t n) {
    return pl2303_write(p, n);
}

static void serve_link(link_t *l, size_t (*rd)(uint8_t *, size_t)) {
    uint8_t buf[512];
    size_t n;
    while ((n = rd(buf, sizeof(buf))) > 0) {
        if (!server_active) continue;
        size_t off = 0;
        while (off < n) {
            size_t used = 0;
            int ready = link_feed(l, buf + off, n - off, &used);
            if (used == 0 && !ready) break;
            off += used;
            if (!ready) continue;
            link_out_len = 0;
            if (l->req_len >= BUF_SIZE) {
                send_json(LINK_CLIENT, 413, "{\"error\":\"Request too large\"}");
                link_reply(l, link_out, link_out_len, NULL, 0);
                continue;
            }
            l->req[l->req_len] = '\0';
            call_via = (l == &lk) ? "USB" : "BT";
            process_request(LINK_CLIENT, (char *)l->req, (int)l->req_len, 0);
            link_reply(l, link_out, link_out_len, NULL, 0);
            call_via = "network";
        }
    }
}

static void link_poll(void) {
    if (link_on) {
        pl2303_poll();
        if (pl2303_ready()) serve_link(&lk, pl2303_read);
    }
    if (bt_on) {
        btusb_poll();
        if (bta_ready()) serve_link(&bk, bta_read);
    }
}

/* ------------------------------------------------------------------ input */

#define PAD_PORTS 7
#define KB_PORTS 4
#define MICE 2

static void do_action(int id) {
    switch (id) {
        case B_SERVER:
            help_mode = 0; log_mode = 0;
            if (server_active) {
                stop_server();
                snprintf(test_msg, sizeof(test_msg), "Server paused. Select 'Start server' to resume.");
                test_color = TVUI_YELLOW;
                log_push(TVUI_YELLOW, "Server paused by user");
            } else {
                start_server();
                snprintf(test_msg, sizeof(test_msg), server_active ? "Server running and ready." : "Could not bind port.");
                test_color = server_active ? TVUI_GREEN : TVUI_RED;
                log_push(test_color, server_active ? "Server resumed on :%d" : "Bind failed on :%d", current_port);
            }
            break;
        case B_PORT_DOWN:
            help_mode = 0; log_mode = 0;
            if (current_port > 1024) {
                current_port--;
                if (server_active) start_server();
                log_push(TVUI_CYAN, "Port changed to %d", current_port);
            }
            break;
        case B_PORT_UP:
            help_mode = 0; log_mode = 0;
            if (current_port < 65535) {
                current_port++;
                if (server_active) start_server();
                log_push(TVUI_CYAN, "Port changed to %d", current_port);
            }
            break;
        case B_SAVE:
            help_mode = 0; log_mode = 0;
            save_config();
            log_push(test_color, "%.60s", test_msg);
            break;
        case B_SELFTEST: {
            help_mode = 0; log_mode = 0;
            snprintf(test_msg, sizeof(test_msg), "Running Cell PPU + RSX self-test...");
            test_color = TVUI_YELLOW;
            draw_now();
            int cpu_ok = oracle_selftest(test_msg, sizeof(test_msg));
            int gpu_ok = rsx_selftest();
            if (cpu_ok && gpu_ok) {
                snprintf(test_msg, sizeof(test_msg), "PPU + RSX passed (%uMB VRAM, %uus fence).",
                         (unsigned)rsx_info.vram_mb, (unsigned)rsx_info.ping_us);
                test_color = TVUI_GREEN;
            } else if (!gpu_ok && cpu_ok) {
                snprintf(test_msg, sizeof(test_msg), "PPU passed; RSX scratch VRAM check failed.");
                test_color = TVUI_YELLOW;
            } else {
                test_color = TVUI_RED;
            }
            log_push(test_color, "%.60s", test_msg);
            break;
        }
        case B_SPEED:
            help_mode = 0; log_mode = 0;
            snprintf(test_msg, sizeof(test_msg), "Running Cell PPU speed test (please wait)...");
            test_color = TVUI_YELLOW;
            draw_now();
            oracle_speedtest(test_msg, sizeof(test_msg));
            test_color = TVUI_CYAN;
            log_push(TVUI_CYAN, "%.60s", test_msg);
            break;
        case B_LOGS:
            help_mode = 0;
            log_mode = !log_mode;
            log_scroll = 0;
            break;
        case B_HELP:
            log_mode = 0;
            help_mode = !help_mode;
            break;
        case B_EXIT:
            help_mode = 0; log_mode = 0;
            stop_server();
            snprintf(test_msg, sizeof(test_msg), "Returning to XMB...");
            test_color = TVUI_YELLOW;
            draw_now();
            app_running = 0;
            break;
        default:
            break;
    }
    dirty = 1;
}

static int got_input;

static void key_event(int key) {
    if (!key) return;
    got_input = 1;
    if (log_mode && (key == '-' || key == '+')) {
        log_scroll += (key == '-') ? 4 : -4;
        ui.dirty = 1;
        dirty = 1;
        return;
    }
    if (key == TVUI_KEY_ESC && ui.armed < 0) {
        if (log_mode || help_mode) {
            log_mode = 0;
            help_mode = 0;
            ui.dirty = 1;
            dirty = 1;
            return;
        }
        if (test_msg[0]) {
            test_msg[0] = '\0';
            ui.dirty = 1;
            dirty = 1;
            return;
        }
    }
    do_action(tvui_key(&ui, key));
}

/* Gamepads: D-pad/Stick moves, Cross selects, Circle backs, Sq=Test, Tri=Help, L1/R1=Focus (Scroll in Logs). */
static void poll_pads(void) {
    static u32 old_btn[PAD_PORTS];
    static int pad_ready[PAD_PORTS];
    padInfo info;
    padData d;
    if (menu_closed) {
        menu_closed = 0;
        memset(old_btn, 0, sizeof(old_btn));
        memset(pad_ready, 0, sizeof(pad_ready));
        for (int p = 0; p < PAD_PORTS; p++) ioPadClearBuf((u32)p);
        dirty = 1;
    }
    memset(&info, 0, sizeof(info));
    if (ioPadGetInfo(&info) != 0) return;
    int max_p = (info.max < PAD_PORTS) ? (int)info.max : PAD_PORTS;
    for (int p = 0; p < max_p; p++) {
        if (!info.status[p]) {
            old_btn[p] = 0;
            pad_ready[p] = 0;
            continue;
        }
        memset(&d, 0, sizeof(d));
        if (ioPadGetData(p, &d) != 0 || d.len <= 0) continue;
        int has_ana = (d.len >= 8) && ((d.ANA_L_H | d.ANA_L_V | d.ANA_R_H | d.ANA_R_V) != 0);
        int left  = d.BTN_LEFT  || (has_ana && d.ANA_L_H < 64);
        int right = d.BTN_RIGHT || (has_ana && d.ANA_L_H > 192);
        int up    = d.BTN_UP    || (has_ana && d.ANA_L_V < 64);
        int down  = d.BTN_DOWN  || (has_ana && d.ANA_L_V > 192);
        u32 btn = (u32)!!left |
                  ((u32)!!right << 1) |
                  ((u32)!!up << 2) |
                  ((u32)!!down << 3) |
                  ((u32)!!d.BTN_CROSS << 4) |
                  ((u32)!!d.BTN_CIRCLE << 5) |
                  ((u32)!!d.BTN_SQUARE << 6) |
                  ((u32)!!d.BTN_TRIANGLE << 7) |
                  ((u32)!!d.BTN_L1 << 8) |
                  ((u32)!!d.BTN_R1 << 9);
        if (!pad_ready[p]) {
            old_btn[p] = btn;
            pad_ready[p] = 1;
            continue;
        }
        u32 pressed = btn & ~old_btn[p];
        old_btn[p] = btn;
        if (!pressed) continue;
        tvui_seen(&ui, TVUI_DEV_PAD);
        const int map[] = {
            TVUI_KEY_LEFT, TVUI_KEY_RIGHT, TVUI_KEY_UP, TVUI_KEY_DOWN,
            TVUI_KEY_ENTER, TVUI_KEY_ESC, 't', 'h',
            log_mode ? '-' : TVUI_KEY_LEFT, log_mode ? '+' : TVUI_KEY_RIGHT
        };
        for (int k = 0; k < 10; k++) {
            if (pressed & (1u << k)) key_event(map[k]);
        }
    }
}

static void init_keyboards(void) {
    ioKbInit(KB_PORTS);
    for (int i = 0; i < KB_PORTS; i++) {
        ioKbSetCodeType(i, KB_CODETYPE_RAW);
        ioKbSetReadMode(i, KB_RMODE_INPUTCHAR);
    }
}

/* ---------------------------------------------------- Bluetooth link (btlink.h) */

static void bt_set_leds(void *ctx, uint8_t leds) {
    (void)ctx;
    if (bt_port < 0) return;
    KbLed l;
    memset(&l, 0, sizeof(l));
    l._KbLedU.leds = leds & 0x1F;
    ioKbSetLEDStatus((u32)bt_port, l);
}

static size_t bt_error(uint8_t *out, size_t cap, uint8_t status, const char *text) {
    size_t n = strlen(text);
    if (n > cap - 1) n = cap - 1;
    out[0] = status;
    memcpy(out + 1, text, n);
    return n + 1;
}

static size_t bt_handle(void *ctx, const uint8_t *req, size_t len, uint8_t *out, size_t cap) {
    (void)ctx;
    static char text[BT_MAX_MSG + 1];
    if (!server_active) return bt_error(out, cap, BT_ERR_OFF, "server stopped on the PS3");
    if (len == 0) return bt_error(out, cap, BT_ERR_REQ, "empty request");
    size_t tl = (len - 1) < BT_MAX_MSG ? (len - 1) : BT_MAX_MSG;
    memcpy(text, req + 1, tl);
    text[tl] = '\0';
    if (req[0] == BT_CMD_HELLO) {
        int a = oracle_auth(0xFE000000u | (uint32_t)bt_port, text, api_key, oracle_now_ms());
        secure_wipe(text, tl);
        bt_session = a == ORACLE_AUTH_OK;
        if (a == ORACLE_AUTH_LOCKED) { blocked_count++; return bt_error(out, cap, BT_ERR_LOCKED, "too many wrong keys"); }
        if (!bt_session) { blocked_count++; return bt_error(out, cap, BT_ERR_AUTH, "wrong key"); }
        out[0] = BT_OK;
        return 1 + oracle_hello_compact(out + 1, cap - 1);
    }
    if (!bt_session) return bt_error(out, cap, BT_ERR_AUTH, "send the key first");
    req_count++;
    bt_requests++;
    dirty = 1;
    switch (req[0]) {
        case BT_CMD_EXEC:
        case BT_CMD_SWEEP:
        case BT_CMD_BATCH: {
            oracle_last_call[0] = '\0';
            size_t got = req[0] == BT_CMD_EXEC ? oracle_exec_compact(text, out, cap)
                       : req[0] == BT_CMD_SWEEP ? oracle_sweep_compact(text, out, cap)
                       : oracle_batch_compact(req + 1, len - 1, out, cap);
            snprintf(last_status, sizeof(last_status), "BT %s",
                     req[0] == BT_CMD_EXEC ? "exec" : req[0] == BT_CMD_SWEEP ? "sweep" : "batch");
            call_via = "BT";
            recent_push(oracle_last_call[0] ? oracle_last_call : last_status, got && out[0] == 0 ? 200 : 400);
            call_via = "network";
            return got;
        }
        case BT_CMD_SOLVE: {
            if (tl >= MAX_EXPR || !valid_math_expr(text)) return bt_error(out, cap, BT_ERR_REQ, "invalid expression");
            normalize_expr(text);
            int err = 0;
            double val = te_interp(text, &err);
            if (err || isnan(val) || isinf(val)) return bt_error(out, cap, BT_ERR_REQ, "parse error or non-finite result");
            uint64_t bits;
            memcpy(&bits, &val, 8);
            out[0] = BT_OK;
            for (int i = 0; i < 8; i++) out[1 + i] = (uint8_t)(bits >> (56 - 8 * i));
            snprintf(last_status, sizeof(last_status), "BT solve -> %.10g", val);
            call_via = "BT";
            recent_push(last_status, 200);
            call_via = "network";
            return 9;
        }
        default:
            return bt_error(out, cap, BT_ERR_REQ, "unknown command");
    }
}

static void bt_drop(void) {
    bt_port = -1;
    bt_session = 0;
    btlink_init(&bt, bt_set_leds, NULL, bt_handle);
    dirty = 1;
}

static void poll_keyboards(void) {
    static u8 configured[KB_PORTS];
    KbInfo info;
    KbData d;
    memset(&info, 0, sizeof(info));
    if (ioKbGetInfo(&info) != 0) return;
    for (int i = 0; i < KB_PORTS; i++) {
        if (!info.status[i]) {
            configured[i] = 0;
            if (i == bt_port) bt_drop();
            continue;
        }
        if (!configured[i]) {
            ioKbSetCodeType(i, KB_CODETYPE_RAW);
            ioKbSetReadMode(i, KB_RMODE_INPUTCHAR);
            configured[i] = 1;
        }
        memset(&d, 0, sizeof(d));
        if (ioKbRead(i, &d) != 0) continue;
        u8 mods = (u8)(d.mkey._KbMkeyU.mkeys & 0xFF);
        int n = d.nb_keycode < MAX_KEYCODES ? d.nb_keycode : MAX_KEYCODES;
        if (i == bt_port) {
            u8 keys[MAX_KEYCODES];
            int nk = 0;
            for (int k = 0; k < n; k++)
                if (d.keycode[k] & KB_RAWDAT) keys[nk++] = (u8)(d.keycode[k] & 0xFF);
            btlink_report(&bt, mods, keys, nk);
            continue;
        }
        int shift = (mods & 0x22u) != 0;
        for (int k = 0; k < n; k++) {
            u16 code = d.keycode[k];
            if (code == 0) continue;
            if ((code & KB_RAWDAT) && (code & 0xFF) == BT_MAGIC_KEY && mods == 0xFF && bt_port < 0) {
                bt_drop();
                bt_port = i;
                ioKbSetReadMode(i, KB_RMODE_PACKET);
                snprintf(last_status, sizeof(last_status), "BT link on KB %d", i + 1);
                break;
            }
            tvui_seen(&ui, TVUI_DEV_KB);
            int key;
            if (code & KB_RAWDAT) key = tvui_from_hid((u8)(code & 0xFF), shift);
            else {
                int ch = code & 0xFF;
                key = (ch == '\r' || ch == '\n') ? TVUI_KEY_ENTER : ch == 27 ? TVUI_KEY_ESC : ch == '\t' ? TVUI_KEY_TAB : ch;
            }
            key_event(key);
        }
    }
}

static void poll_mice(void) {
    mouseInfo info;
    memset(&info, 0, sizeof(info));
    if (ioMouseGetInfo(&info) != 0) return;
    for (int i = 0; i < MICE; i++) {
        if (!info.status[i]) continue;
        mouseDataList list;
        memset(&list, 0, sizeof(list));
        if (ioMouseGetDataList(i, &list) != 0) continue;
        for (u32 k = 0; k < list.count && k < MOUSE_MAX_DATA_LIST; k++) {
            const mouseData *m = &list.list[k];
            if (!m->update) continue;
            tvui_seen(&ui, TVUI_DEV_MOUSE);
            got_input = 1;
            do_action(tvui_mouse(&ui, m->x_axis, m->y_axis, m->buttons & 1));
        }
    }
}

/* Lightweight diagnostic trace: writes startup milestones + actual stalls only (no 5s fsync spam). */
#define BOOTLOG_PATH "/dev_hdd0/game/" APP_ID_STR "/USRDIR/boot.log"
#define TRACE_LINES 120
static volatile int trace_left = TRACE_LINES;
static void trace(const char *fmt, ...) {
    if (trace_left <= 0) return;
    s32 flags = SYS_O_WRONLY | SYS_O_CREAT | (trace_left == TRACE_LINES ? SYS_O_TRUNC : SYS_O_APPEND);
    trace_left--;
    char line[160];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(line, sizeof(line) - 1, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(line) - 2) n = (int)sizeof(line) - 2;
    line[n++] = '\n';
    s32 fd = -1;
    if (sysLv2FsOpen(BOOTLOG_PATH, flags, &fd, 0666, NULL, 0) != 0 || fd < 0) return;
    u64 written = 0;
    sysLv2FsWrite(fd, line, (u64)n, &written);
    sysLv2FsFsync(fd);
    sysLv2FsClose(fd);
}

static volatile int watchdog_run = 1;
static void watchdog(void *arg) {
    (void)arg;
    u32 last = loop_turns;
    int still = 0;
    while (watchdog_run) {
        usleep(500000);
        u32 now = loop_turns;
        if (now == last) {
            if (++still == 6) trace("STUCK 3s in: %s (turn %u, %u redraws)", loop_stage, now, renders);
            else if (still == 20) trace("STUCK 10s in: %s", loop_stage);
        } else {
            if (still >= 6) trace("resumed after %d.%ds", still / 2, (still % 2) * 5);
            still = 0;
        }
        last = now;
    }
    sysThreadExit(0);
}

int main(int argc, char *argv[]) {
    (void)argc; (void)argv;
    boot_ms = oracle_now_ms();
    trace("start v2.23.0");

    sys_ppu_thread_t watchdog_id;
    int watchdog_on = sysThreadCreate(&watchdog_id, watchdog, NULL, 1500, 0x4000, THREAD_JOINABLE,
                                      (char *)"oracle watchdog") == 0;
    sysUtilRegisterCallback(0, sysutil_cb, NULL);
    sysModuleLoad(SYSMODULE_NET);
    sysModuleLoad(SYSMODULE_NETCTL);

    if (init_video() != 0) {
        trace("init_video failed");
        watchdog_run = 0;
        if (watchdog_on) { u64 ret; sysThreadJoin(watchdog_id, &ret); }
        return 1;
    }
    rsx_selftest();
    detect_ps2_bc_hardware();
    trace("rsx %dx%d %uMB ok=%d %uus | %s", rsx_info.width, rsx_info.height,
          (unsigned)rsx_info.vram_mb, rsx_info.hw_ok, (unsigned)rsx_info.ping_us, ps2_info.bc_mode);

    ioPadInit(PAD_PORTS);
    init_keyboards();
    ioMouseInit(MICE);
    bt_drop();
    link_init(&lk, link_write, link_req, sizeof(link_req) - 1, link_reply_buf, sizeof(link_reply_buf));
    link_init(&bk, bta_write, bt_req, sizeof(bt_req) - 1, bt_reply_buf, sizeof(bt_reply_buf));
    int usb_up = sysModuleLoad(SYSMODULE_USB) == 0 && usbInit() == 0;
    link_on = usb_up && pl2303_start(LINK_BAUD) == 0;
    bt_on = usb_up && btusb_start() == 0;

    netInitialize();
    netCtlInit();
    refresh_ip();
    load_config();

    log_push(TVUI_CYAN, "RSX %dx%d %uMB %u/%uMHz fence=%uus (%s)",
             rsx_info.width, rsx_info.height, (unsigned)rsx_info.vram_mb,
             (unsigned)rsx_info.core_mhz, (unsigned)rsx_info.mem_mhz,
             (unsigned)rsx_info.ping_us, rsx_info.hw_ok ? "OK" : "CHK");
    log_push(ps2_info.has_ps2_hw ? TVUI_GREEN : (ps2_info.has_ps2_netemu ? TVUI_CYAN : TVUI_MUTED), "%s", ps2_info.summary);

    tvui_init(&ui, "PS3 Instruction Oracle (Cell + RSX)");
    ui.help = "D-pad/Stick: Move | X: Select | O: Back | Sq: Test | Tri: Help";
    tvui_add_button(&ui, "Stop server", 's', 0);
    tvui_add_button(&ui, "Port -", '-', 0);
    tvui_add_button(&ui, "Port +", '+', 0);
    tvui_add_button(&ui, "Save port", 'p', 0);
    tvui_add_button(&ui, "Self-test", 't', 0);
    tvui_add_button(&ui, "Speed test", 'm', 0);
    tvui_add_button(&ui, "Logs", 'l', 0);
    tvui_add_button(&ui, "Quick help", 'h', 0);
    tvui_add_button(&ui, "Exit", 'q', 1);
    start_server();

    int ip_tick = 0;
    uint32_t last_render = 0, last_input = 0, last_present = 0;
    while (app_running) {
        loop_turns++;
        loop_stage = "sysutil";
        sysUtilCheckCallback();

        int served = 0;
        uint32_t net_t0 = oracle_now_ms();
        for (int k = 0; k < 24; k++) {
            net_served = 0;
            loop_stage = "network";
            poll_network();
            if (!net_served) break;
            served++;
            if ((uint32_t)(oracle_now_ms() - net_t0) >= 100u) break;
        }

        loop_stage = "links";
        link_poll();
        btlink_tick(&bt, oracle_now_ms());

        got_input = 0;
        loop_stage = "input";
        poll_pads();
        poll_keyboards();
        poll_mice();
        uint32_t now = oracle_now_ms();
        if (got_input) last_input = now;

        if (++ip_tick >= 250) { ip_tick = 0; refresh_ip(); }
        loop_stage = "panel";
        update_panel();

        /* 30 Hz during controller use, 1 Hz during active PC bursts, 4 Hz idle. */
        uint32_t gap = (uint32_t)(now - last_input) < 1000u ? 33u :
                       (last_net_ms && (uint32_t)(now - last_net_ms) < 2000u) ? 1000u : 250u;
        if (dirty && (uint32_t)(now - last_render) >= gap && !btlink_busy(&bt)) {
            render_ui();
            last_render = last_present = now;
        } else if ((uint32_t)(now - last_present) >= 33u && !btlink_busy(&bt)) {
            loop_stage = "present";
            if (present_again()) last_present = now;
        }
        loop_stage = "sleep";
        if (!served) usleep(pl2303_ready() || bta_ready() || btlink_busy(&bt) ? 300 : dirty ? 1000 : 4000);
    }

    trace("exit (turn %u)", loop_turns);
    watchdog_run = 0;
    if (watchdog_on) { u64 ret; sysThreadJoin(watchdog_id, &ret); }
    stop_server();
    secure_wipe(api_key, sizeof(api_key));
    sysUtilUnregisterCallback(0);
    if (gcm_ctx) rsxFinish(gcm_ctx, 1);
    free(shadow_fb);
    free(shown_fb[0]);
    free(shown_fb[1]);
    free(rsx_host_mem);
    netCtlTerm();
    netDeinitialize();
    if (link_on) pl2303_stop();
    if (bt_on) btusb_stop();
    if (usb_up) usbEnd();
    ioMouseEnd();
    ioKbEnd();
    ioPadEnd();
    sysModuleUnload(SYSMODULE_NETCTL);
    sysModuleUnload(SYSMODULE_NET);
    return 0;
}
"""

MCP_BRIDGE_TEMPLATE = """\
import base64
import html
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from mcp.server.fastmcp import FastMCP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect would carry the key to another host
        return None


# Requests to a console or webMAN: never through a proxy (it could be outside your network),
# never following a redirect (urllib would resend X-API-Key / Authorization to the new host).
_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({{}}), _NoRedirect)


def lan_urlopen(req, timeout: float):
    return _LAN_OPENER.open(req, timeout=timeout)


PS3_URL = os.environ.get("PS3_MATH_URL", "http://{ps3_ip}:{port}")
PS3_KEY = os.environ.get("PS3_API_KEY", "{api_key}")
WEBMAN_URL = os.environ.get("WEBMAN_URL", "").strip()
WEBMAN_USER = os.environ.get("WEBMAN_USER", "anonymous").strip() or "anonymous"
WEBMAN_PASS = os.environ.get("WEBMAN_PASS", "")
X360_URL = os.environ.get("X360_ORACLE_URL", "{x360_url}")
X360_KEY = os.environ.get("X360_API_KEY", "{x360_key}")

RFC1918_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

mcp = FastMCP("ps3-math-verifier")

def _is_lan_ipv4(host: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return addr.is_loopback or any(addr in net for net in RFC1918_NETS)  # loopback: the USB link bridge

def _get(path: str, base: str | None = None, key: str | None = None) -> dict:
    host = urllib.parse.urlsplit(base or PS3_URL).hostname or ""
    if not _is_lan_ipv4(host):
        return {{"error": f"Refused: {{host!r}} is not a private LAN IPv4 address; the key is only sent there."}}
    req = urllib.request.Request(
        f"{{base or PS3_URL}}{{path}}",
        headers={{"X-API-Key": key or PS3_KEY}},
        method="GET",
    )
    try:
        with lan_urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw)
        except Exception:
            err = {{"error": raw or str(e)}}
        err["http_status"] = e.code
        return err
    except OSError as e:
        return {{"error": f"unreachable: {{e}}"}}

def _post(path: str, payload: dict, base: str | None = None, key: str | None = None) -> dict:
    host = urllib.parse.urlsplit(base or PS3_URL).hostname or ""
    if not _is_lan_ipv4(host):
        return {{"error": f"Refused: {{host!r}} is not a private LAN IPv4 address; the key is only sent there."}}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{{base or PS3_URL}}{{path}}",
        data=data,
        headers={{"Content-Type": "application/json", "X-API-Key": key or PS3_KEY}},
        method="POST",
    )
    try:
        with lan_urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw)
        except Exception:
            err = {{"error": raw or str(e)}}
        err["http_status"] = e.code
        return err
    except OSError as e:
        return {{"error": f"unreachable: {{e}}"}}


_CONSOLES = {{"ps3": lambda: (PS3_URL, PS3_KEY), "x360": lambda: (X360_URL, X360_KEY)}}
_OPERAND_KEYS = ("vd", "va", "vb", "vc", "fd", "fa", "fb", "fc", "rd", "ra", "rb", "rc", "fpscr", "vscr", "xer", "cr")


def _exec_payload(op: str, imm: list[int] | None, operands: dict | None) -> dict:
    payload: dict = {{"op": op}}
    if imm:
        payload["imm"] = [int(i) for i in imm]
    for k, v in (operands or {{}}).items():
        if k in _OPERAND_KEYS and v is not None and str(v) != "":
            payload[k] = str(v)
    return payload

def _parse_cpursx_html(raw_html: str) -> dict:
    cleaned = re.sub(r"(?is)<(script|style).*?>.*?</\\1>", " ", raw_html)
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    text = re.sub(r"\\s+", " ", cleaned).strip()

    cpu_c = rsx_c = cpu_f = rsx_f = fan_pct = None
    fan_mode = None
    mem_free = hdd_free = None

    m = re.search(r"\\bCPU\\s*:\\s*(\\d{{1,3}})\\s*°?\\s*C\\b", text, re.I)
    if m:
        cpu_c = int(m.group(1))
    else:
        mf = re.search(r"\\bCPU\\s*:\\s*(\\d{{2,3}})\\s*°?\\s*F\\b", text, re.I)
        if mf:
            cpu_f = int(mf.group(1))
            cpu_c = round((cpu_f - 32) * 5 / 9)

    m = re.search(r"\\bRSX\\s*:\\s*(\\d{{1,3}})\\s*°?\\s*C\\b", text, re.I)
    if m:
        rsx_c = int(m.group(1))
    else:
        mf = re.search(r"\\bRSX\\s*:\\s*(\\d{{2,3}})\\s*°?\\s*F\\b", text, re.I)
        if mf:
            rsx_f = int(mf.group(1))
            rsx_c = round((rsx_f - 32) * 5 / 9)

    if cpu_c is not None and cpu_f is None:
        cpu_f = round(cpu_c * 9 / 5 + 32)
    if rsx_c is not None and rsx_f is None:
        rsx_f = round(rsx_c * 9 / 5 + 32)

    fm = re.search(r"\\bFAN(?:\\s+SPEED)?\\s*[:=]?\\s*(\\d{{1,3}})\\s*%(?:\\s*\\(([^)]{{1,24}})\\))?", text, re.I)
    if fm:
        fan_pct = int(fm.group(1))
        if fm.group(2):
            cand = fm.group(2).strip()
            if not re.fullmatch(r"0x[0-9a-fA-F]+", cand):
                fan_mode = cand
    else:
        fm2 = re.search(r"\\b(\\d{{1,3}})\\s*%\\s*\\(\\s*0x[0-9a-fA-F]{{2}}\\s*\\)", text)
        if fm2:
            fan_pct = int(fm2.group(1))

    if not fan_mode:
        mm = re.search(r"\\b(SYSCON|AUTO\\s*#?2?|DYNAMIC|DYN|MANUAL|MAN)\\b", text, re.I)
        if mm:
            fan_mode = mm.group(1).upper()

    mem_m = re.search(r"\\bMEM\\s*:\\s*([0-9][0-9.,]*\\s*[KMGT]?B)\\b", text, re.I)
    if mem_m:
        mem_free = mem_m.group(1).strip()

    hdd_m = re.search(r"\\bHDD\\s*:\\s*([0-9][0-9.,]*\\s*[KMGT]?B)\\b", text, re.I)
    if hdd_m:
        hdd_free = hdd_m.group(1).strip()

    temps = [t for t in (cpu_c, rsx_c) if t is not None]
    if not temps:
        thermal_status = "unknown"
    elif max(temps) >= 75:
        thermal_status = "hot"
    elif max(temps) >= 68:
        thermal_status = "warm"
    else:
        thermal_status = "cool"

    return {{
        "cpu_c": cpu_c,
        "cpu_f": cpu_f,
        "rsx_c": rsx_c,
        "rsx_f": rsx_f,
        "fan_pct": fan_pct,
        "fan_mode": fan_mode,
        "mem_free": mem_free,
        "hdd_free": hdd_free,
        "thermal_status": thermal_status,
    }}

@mcp.tool()
def verify_math(expression: str, expected: str) -> dict:
    \"\"\"Verify whether a mathematical expression equals an expected value on the PS3 node.\"\"\"
    return _post("/verify", {{"expression": expression, "expected": expected}})

@mcp.tool()
def solve_math(expression: str) -> dict:
    \"\"\"Evaluate a numeric math expression on the PS3 node.\"\"\"
    return _post("/solve", {{"expression": expression}})

@mcp.tool()
def be_decode(hex_bytes: str) -> dict:
    \"\"\"Decode 4 or 8 raw hex bytes natively on PS3 big-endian PowerPC hardware.\"\"\"
    return _post("/be-decode", {{"hex": hex_bytes}})

@mcp.tool()
def be_struct(fmt: str, hex_bytes: str) -> dict:
    \"\"\"Unpack a big-endian binary struct (fmt chars: bBhHiIqQfdx) natively on PS3 hardware.\"\"\"
    return _post("/be-struct", {{"fmt": fmt, "hex": hex_bytes}})

@mcp.tool()
def ppc_op(op: str, ra: str, rb: str | None = None, sh: int | None = None, mb: int | None = None, me: int | None = None) -> dict:
    \"\"\"Execute a native PowerPC integer instruction (rlwinm, cntlzw, cntlzd, addc) on Cell PPU hardware.\"\"\"
    payload: dict = {{"op": op, "ra": str(ra)}}
    if rb is not None:
        payload["rb"] = str(rb)
    if sh is not None:
        payload["sh"] = int(sh)
    if mb is not None:
        payload["mb"] = int(mb)
    if me is not None:
        payload["me"] = int(me)
    return _post("/ppc-op", payload)

@mcp.tool()
def ppc_fpu(op: str, a: str, b: str | None = None, c: str | None = None) -> dict:
    \"\"\"Execute a native PowerPC FPU instruction (fmadd, fmadds, fmsub, fres, frsqrte) on Cell PPU hardware. Accepts decimal or IEEE-754 big-endian hex (0x...).\"\"\"
    payload: dict = {{"op": op, "a": str(a)}}
    if b is not None:
        payload["b"] = str(b)
    if c is not None:
        payload["c"] = str(c)
    return _post("/ppc-fpu", payload)

@mcp.tool()
def ppc_vmx(op: str, va: str, vb: str, vc: str | None = None) -> dict:
    \"\"\"Execute a native 128-bit AltiVec/VMX instruction (vperm, vmaddfp, vnmsubfp, vaddfp) on Cell PPU hardware using 32-char big-endian hex vectors.\"\"\"
    payload: dict = {{"op": op, "va": va, "vb": vb}}
    if vc is not None:
        payload["vc"] = vc
    return _post("/ppc-vmx", payload)

@mcp.tool()
def oracle_exec(console: str, op: str, imm: list[int] | None = None, operands: dict | None = None) -> dict:
    \"\"\"Run one instruction on real hardware and return every register it can touch.

    console: "ps3" (Cell PPU: PowerPC, FPU, AltiVec) or "x360" (Xenon: the same plus VMX128).
    op: a name from oracle/ops_table.py (e.g. fmadds, vrsqrtefp, vmaddfp128, vpkd3d128).
    imm: the op's immediates, when it has any (e.g. [4] for vctsxs, [5, 2] for vrlimi128).
    operands: any of vd va vb vc (32 hex digits), fd fa fb fc (number, or 0x + 8/16 hex digits of IEEE bits),
      rd ra rb rc (unsigned or 0x hex), fpscr, vscr (default 0x00010000), xer, cr.
    Registers: vD=v1 vA=v2 vB=v3 vC=v4, fD=f1 ..., rD=r5 ...; operand order is the PowerPC's
    (fmadd: fD = fA*fC + fB; vmaddfp128: vD = vA*vB + vD).\"\"\"
    if console not in _CONSOLES:
        return {{"error": "console must be ps3 or x360"}}
    base, key = _CONSOLES[console]()
    return _post("/exec", _exec_payload(op, imm, operands), base, key)


@mcp.tool()
def oracle_compare(op: str, imm: list[int] | None = None, operands: dict | None = None) -> dict:
    \"\"\"Run the same instruction on the PS3 and the Xbox 360 and list every output that differs.
    Only for ops both consoles have (PowerPC, FPU, AltiVec; not VMX128).\"\"\"
    payload = _exec_payload(op, imm, operands)
    a = _post("/exec", payload, PS3_URL, PS3_KEY)
    b = _post("/exec", payload, X360_URL, X360_KEY)
    if "error" in a or "error" in b:
        return {{"ps3": a, "x360": b}}
    skip = {{"target", "index", "fd_value", "vd_f32"}}
    diff = {{k: {{"ps3": a.get(k), "x360": b.get(k)}} for k in a if k not in skip and a.get(k) != b.get(k)}}
    return {{"op": op, "imm": imm or [], "same": not diff, "differences": diff, "ps3": a, "x360": b}}


@mcp.tool()
def oracle_sweep(console: str, op: str, count: int = 1000000, imm: list[int] | None = None, mode: str = "random",
                 field: str | None = None, seed: int = 1, start: int = 0, operands: dict | None = None) -> dict:
    \"\"\"Run `count` console-generated cases of one instruction (up to 67 million per call) and return one
    64-bit hash plus the time taken. Equal hashes from both consoles (or from your own emulator, see
    oracle/sweep.py) mean every case agreed. mode "random": seeded random and edge-case inputs; mode
    "counter": operand `field` (vb, fb, ra, ...) counts up from `start` (vector lanes cover 4 values per case).
    To find the differing inputs, use tools/oracle_client.py sweep with both consoles.\"\"\"
    if console not in _CONSOLES:
        return {{"error": "console must be ps3 or x360"}}
    base, key = _CONSOLES[console]()
    payload = _exec_payload(op, imm, operands)
    payload.update({{"mode": mode, "seed": hex(int(seed)), "start": int(start), "count": int(count)}})
    if field:
        payload["field"] = field
    return _post("/sweep", payload, base, key)


@mcp.tool()
def ps3_rsx_info() -> dict:
    \"\"\"Query read-only PS3 RSX GPU VRAM, clocks, resolution, and self-test status (/api/rsx).\"\"\"
    return _get("/api/rsx")

@mcp.tool()
def ps3_rsx_selftest() -> dict:
    \"\"\"Run the non-destructive offscreen PS3 RSX VRAM and fence self-test (/rsx-test).\"\"\"
    return _post("/rsx-test", {{}})

@mcp.tool()
def ps3_rsx_surface(format: str, width: int, height: int, swizzled: int = 0, align: int = 128) -> dict:
    \"\"\"Compute PS3 RSX surface pitch, alignment, POT validity, and byte size (/rsx-surface).\"\"\"
    return _post("/rsx-surface", {{"format": format, "width": int(width), "height": int(height), "swizzled": int(swizzled), "align": int(align)}})

@mcp.tool()
def ps3_ps2_info() -> dict:
    \"\"\"Query PS3 PS2 backwards-compatibility tier (EE/GS HW vs ps2_netemu; never leaks IDPS) (/api/ps2).\"\"\"
    return _get("/api/ps2")

@mcp.tool()
def ps3_ps2_check(gs_format: str = "", width: int = 0, height: int = 0, header_hex: str = "") -> dict:
    \"\"\"Inspect PS2 GS VRAM surface sizing or read-only EE ELF/IOP IRX/BIN.ENC headers on PS3 (/ps2-check).\"\"\"
    if gs_format:
        return _post("/ps2-check", {{"gs_format": gs_format, "width": int(width), "height": int(height)}})
    if header_hex:
        return _post("/ps2-check", {{"header_hex": header_hex}})
    return _get("/api/ps2")

@mcp.tool()
def ps3_logs() -> dict:
    \"\"\"Read the PS3 oracle RAM-only activity log ring buffer (/api/logs).\"\"\"
    return _get("/api/logs")

@mcp.tool()
def ps3_telemetry() -> dict:
    \"\"\"Read-only PS3 CPU/RSX temperatures, fan speed, and free memory/HDD from webMAN MOD /cpursx.ps3 over private LAN.\"\"\"
    base = WEBMAN_URL or PS3_URL
    parsed = urllib.parse.urlsplit(base if "://" in base else f"http://{{base}}")
    host = parsed.hostname or ""
    if not _is_lan_ipv4(host):
        return {{"ok": False, "error": f"Refused non-RFC1918 host '{{host}}'."}}

    url = f"http://{{host}}/cpursx.ps3"
    headers = {{"User-Agent": "ps3-math-mcp/1.1"}}
    if WEBMAN_PASS:
        tok = base64.b64encode(f"{{WEBMAN_USER}}:{{WEBMAN_PASS}}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {{tok}}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with lan_urlopen(req, timeout=4) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
        parsed_data = _parse_cpursx_html(raw)
        return {{"ok": True, "ip": host, "source": url, "read_only": True, **parsed_data}}
    except Exception as exc:
        return {{"ok": False, "ip": host, "source": url, "read_only": True, "error": str(exc)}}

if __name__ == "__main__":
    mcp.run()
"""

# The 360 program's Makefile, written into x360/ at build time (like the PS3 Makefile).
LINK_PORT_BASE = 8095  # USB link bridges listen on 127.0.0.1 from here (tools/usb_bridge.py)
FIND_ANSWER_SECONDS = 6  # Find my consoles: how long an oracle may take to answer (it may be busy with another program)
FIND_TRIES = 2  # ... and how often it is asked before it counts as not answering
# Interfaces that are not the home network: containers, virtual machines, VPNs and other tunnels.
NOT_HOME_IFACE = re.compile(r"(lo|docker|br-|virbr|veth|vnet|vmnet|vboxnet|cni|flannel|podman|lxc|lxd|tun|tap|wg|ppp|tailscale|zt|nordlynx|proton|ipsec|utun)", re.I)
BT_LINK = "bluetooth"  # ps3_link value: use tools/bt_bridge.py, which serves on 127.0.0.1:BT_PORT
BT_PORT = 8097
BT_ADDR_RE = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")  # a *_link value: the console's Bluetooth adapter


def link_arg(link: str) -> str:
    """tools/usb_bridge.py's argument for a *_link value: a cable's serial port or a Bluetooth adapter address."""
    return f"--bluetooth {link}" if BT_ADDR_RE.fullmatch(link) else f"--serial {link}"


HID_HOOK_MARK = "LIBXENON_HID_HOOKS"


def patch_libxenon_hid(src: Path) -> bool:
    """Give libxenon's USB HID driver two hooks so the 360 program can read a USB keyboard and mouse.

    Upstream libxenon prints key presses to the screen and ignores mice. This adds
    usbhid_key_hook / usbhid_mouse_hook (function pointers, unset by default, so
    other programs behave as before) and caps the report buffer at 64 bytes
    (upstream allocates 8 but reads up to the endpoint's packet size). Returns
    True if the files changed; running it again does nothing.
    """
    hid = src / "libxenon" / "drivers" / "usb" / "usbhid.c"
    inp = src / "libxenon" / "drivers" / "input" / "input.h"
    h, i = hid.read_text(encoding="latin-1"), inp.read_text(encoding="latin-1")
    if "usbhid_key_hook" in h and HID_HOOK_MARK in i:
        return False
    edits = [
        ("static char *usbhid_devtypes[3] = {",
         "/* Added by the oracle builder: raw keyboard and mouse reports for programs that want them. */\n"
         "void (*usbhid_key_hook)(uint8_t usage, uint8_t mods, int pressed) = 0;\n"
         "void (*usbhid_mouse_hook)(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) = 0;\n\n"
         "static char *usbhid_devtypes[3] = {"),
        ("    if (scan >= usbhid_scantablesize) return;",
         "    if (usbhid_key_hook) { usbhid_key_hook(scan, uhid->uhid_imsg[UBR_KBD_MODS], !breakflg); return; }\n"
         "    if (scan >= usbhid_scantablesize) return;"),
        ("\tcase HID_DEVTYPE_MOUSE:\n#if 0",
         "\tcase HID_DEVTYPE_MOUSE:\n"
         "\t    if (usbhid_mouse_hook && ur->ur_xferred >= 3)\n"
         "\t\tusbhid_mouse_hook(ur->ur_buffer[0], (int8_t)ur->ur_buffer[1], (int8_t)ur->ur_buffer[2],\n"
         "\t\t\t\t  ur->ur_xferred >= 4 ? (int8_t)ur->ur_buffer[3] : 0);\n#if 0"),
        ("softc->uhid_imsg = usb_dma_alloc(UBR_KBD_MAX);", "softc->uhid_imsg = usb_dma_alloc(64);"),
        ("    softc->uhid_ipipemps = GETUSBFIELD(epdscr,wMaxPacketSize);",
         "    softc->uhid_ipipemps = GETUSBFIELD(epdscr,wMaxPacketSize);\n"
         "    if (softc->uhid_ipipemps > 64) softc->uhid_ipipemps = 64;"),
    ]
    for old, new in edits:
        if h.count(old) != 1:
            raise RuntimeError(f"libxenon usbhid.c is not the expected version (looking for {old.strip()[:40]!r}).")
        h = h.replace(old, new)
    old = "#ifdef __cplusplus\n   }\n#endif /* __cplusplus */"
    if i.count(old) != 1:
        raise RuntimeError("libxenon input/input.h is not the expected version.")
    i = i.replace(old, f"/* Added by the oracle builder: USB keyboard and mouse reports (drivers/usb/usbhid.c). */\n"
                       f"#define {HID_HOOK_MARK} 1\n"
                       "extern void (*usbhid_key_hook)(uint8_t usage, uint8_t mods, int pressed);\n"
                       "extern void (*usbhid_mouse_hook)(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel);\n\n" + old)
    hid.write_text(h, encoding="latin-1")
    inp.write_text(i, encoding="latin-1")
    return True


SERIAL_HOOK_MARK = "LIBXENON_SERIAL_HOOKS"


def patch_libxenon_serial(src: Path) -> bool:
    """Turn on libxenon's PL2303 USB-serial driver and give programs a byte interface to it (USB link).

    Upstream ships the driver (drivers/usb/usbserial.c, from Broadcom's CFE) but
    doesn't build it or list the PL2303 in the driver table. This builds it, lists
    the PL2303 (067b:2303), and adds usbserial_rx_hook / usbserial_hook_write /
    usbserial_hook_baud. Returns True if files changed; running it again does nothing.
    """
    root = src / "libxenon"
    mk = root / "ports" / "xenon" / "Makefile"
    devs = root / "drivers" / "usb" / "usbdevs.c"
    ser = root / "drivers" / "usb" / "usbserial.c"
    hdr = root / "drivers" / "usb" / "usbmain.h"
    texts = {f: f.read_text(encoding="latin-1") for f in (mk, devs, ser, hdr)}
    if SERIAL_HOOK_MARK in texts[hdr]:
        return False
    edits = {
        mk: [("\t../../drivers/usb/usbmass.o \\\n",
              "\t../../drivers/usb/usbmass.o \\\n\t../../drivers/usb/usbserial.o \\\n")],
        devs: [("#ifdef USB11_MASS_STORAGE\n    {USB_DEVICE_CLASS_STORAGE",
                "    /* Added by the oracle builder: PL2303 USB-serial (the USB link). */\n"
                "    {USB_DEVICE_CLASS_VENDOR_SPECIFIC,0x67B,0x2303,&usbserial_driver},\n\n"
                "#ifdef USB11_MASS_STORAGE\n    {USB_DEVICE_CLASS_STORAGE")],
        ser: [
            ("usb_driver_t usbserial_driver = {",
             "/* Added by the oracle builder: a byte interface for one PL2303 (the USB link). */\n"
             "uint32_t usbserial_hook_baud = 115200;\n"
             "void (*usbserial_rx_hook)(const uint8_t *data, int len) = 0;\n"
             "static usbdev_t *usbserial_hook_dev;\n\n"
             "usb_driver_t usbserial_driver = {"),
            ("    /* Add characters to the receive fifo */\n",
             "    if (usbserial_rx_hook) {\n"
             "\tif (ur->ur_xferred > 0) usbserial_rx_hook(ur->ur_buffer, ur->ur_xferred);\n"
             "\tusb_queue_request(ur);\n"
             "\treturn 0;\n"
             "\t}\n\n"
             "    /* Add characters to the receive fifo */\n"),
            ("\tPUTDWFIELD(ldata,dLineDataBaud,115200);", "\tPUTDWFIELD(ldata,dLineDataBaud,usbserial_hook_baud);"),
            ("\tur->ur_callback = usbserial_int_callback;\t\n\tusb_queue_request(ur);\n\t}\n\n    return 0;\n}",
             "\tur->ur_callback = usbserial_int_callback;\t\n\tusb_queue_request(ur);\n\t}\n\n"
             "    if (softc->dev_type != DEV_MCT) usbserial_hook_dev = dev;\n\n    return 0;\n}"),
            ("    softc = dev->ud_private;\n\n#ifdef _CFE_\n    console_log(\"USBSERIAL: USB unit %d disconnected\"",
             "    softc = dev->ud_private;\n    if (usbserial_hook_dev == dev) usbserial_hook_dev = NULL;\n\n"
             "#ifdef _CFE_\n    console_log(\"USBSERIAL: USB unit %d disconnected\""),
            ("    bptr = usb_dma_alloc(len);\n    hs_memcpy_from_hs(bptr,buffer,len);",
             "    bptr = usb_dma_alloc(len);\n    if (bptr == NULL) return 0;\n    memcpy(bptr,buffer,len);"),
            # Upstream trusts the device's descriptors: guard a missing endpoint and odd packet sizes.
            ("\t    epdscr = usb_find_cfg_descr(dev,USB_ENDPOINT_DESCRIPTOR_TYPE,idx);\n",
             "\t    epdscr = usb_find_cfg_descr(dev,USB_ENDPOINT_DESCRIPTOR_TYPE,idx);\n\t    if (epdscr == NULL) break;\n"),
            ("    softc->user_devinbufsize = GETUSBFIELD(indscr,wMaxPacketSize);\n",
             "    softc->user_devinbufsize = GETUSBFIELD(indscr,wMaxPacketSize);\n"
             "    if (softc->user_devinbufsize <= 0 || softc->user_devinbufsize > 512) softc->user_devinbufsize = 64;\n"),
            ("    softc->user_devinbuf = usb_dma_alloc(softc->user_devinbufsize);\n",
             "    softc->user_devinbuf = usb_dma_alloc(softc->user_devinbufsize);\n"
             "    if (softc->user_devinbuf == NULL) return -1;\n"),
        ],
        hdr: [("void usb_do_poll(void);\n",
               "void usb_do_poll(void);\n\n"
               "/* Added by the oracle builder: the PL2303 USB-serial adapter as a byte stream (USB link). */\n"
               f"#define {SERIAL_HOOK_MARK} 1\n"
               "#include <stdint.h>\n"
               "extern uint32_t usbserial_hook_baud;            /* set before usb_init() */\n"
               "extern void (*usbserial_rx_hook)(const uint8_t *data, int len);\n"
               "int usbserial_hook_ready(void);\n"
               "int usbserial_hook_write(const void *data, int len); /* returns bytes sent, <0 when no adapter */\n")],
    }
    for f, pairs in edits.items():
        t = texts[f]
        for old, new in pairs:
            if t.count(old) != 1:
                raise RuntimeError(f"libxenon {f.name} is not the expected version (looking for {old.strip()[:40]!r}).")
            t = t.replace(old, new)
        texts[f] = t
    # libxenon builds with _CFE_ defined, but has none of CFE's device-table glue this file uses there.
    if texts[ser].count("#ifdef _CFE_") != 4:
        raise RuntimeError("libxenon usbserial.c is not the expected version (_CFE_ blocks).")
    texts[ser] = texts[ser].replace("#ifdef _CFE_", "#if 0 /* CFE device glue: not part of libxenon (oracle builder) */")
    texts[ser] += (
        "\n/* Added by the oracle builder (USB link). */\n"
        "int usbserial_hook_ready(void)\n{\n    return usbserial_hook_dev != NULL && usbserial_hook_dev->ud_private != NULL;\n}\n\n"
        "int usbserial_hook_write(const void *data, int len)\n{\n"
        "    const uint8_t *p = data;\n    int sent = 0;\n"
        "    while (sent < len) {\n"
        "\tint n = len - sent > 512 ? 512 : len - sent;\n"
        "\tif (!usbserial_hook_ready()) return sent ? sent : -1;\n"
        "\tint r = usbserial_tx_data(usbserial_hook_dev, (hsaddr_t)(p + sent), n);\n"
        "\tif (r <= 0) return sent ? sent : -1;\n"
        "\tsent += r;\n"
        "\t}\n    return sent;\n}\n")
    for f, t in texts.items():
        f.write_text(t, encoding="latin-1")
    return True


BT_HOOK_MARK = "LIBXENON_BT_HOOKS"


def patch_libxenon_bt(src: Path) -> bool:
    """Add a USB Bluetooth adapter driver to libxenon (the Bluetooth adapter link).

    Copies oracle/x360_usbbt.c (our own driver: raw HCI to hooks the program sets)
    into libxenon as drivers/usb/usbbt.c, builds it, lists Bluetooth adapters in the
    driver table and declares the hooks in usbmain.h. Returns True if files changed;
    running it again does nothing.
    """
    root = src / "libxenon"
    mk = root / "ports" / "xenon" / "Makefile"
    devs = root / "drivers" / "usb" / "usbdevs.c"
    hdr = root / "drivers" / "usb" / "usbmain.h"
    texts = {f: f.read_text(encoding="latin-1") for f in (mk, devs, hdr)}
    if BT_HOOK_MARK in texts[hdr]:
        return False
    edits = {
        mk: [("\t../../drivers/usb/usbmass.o \\\n",
              "\t../../drivers/usb/usbmass.o \\\n\t../../drivers/usb/usbbt.o \\\n")],
        devs: [("usb_drvlist_t usb_drivers[] = {",
                "extern usb_driver_t usbbt_driver; /* added by the oracle builder (Bluetooth adapter link) */\n\n"
                "usb_drvlist_t usb_drivers[] = {"),
               ("#ifdef USB11_MASS_STORAGE\n    {USB_DEVICE_CLASS_STORAGE",
                "    /* Added by the oracle builder: USB Bluetooth adapters (the Bluetooth adapter link). */\n"
                "    {CLASS_ANY,0x0a5c,0x21e8,&usbbt_driver},  /* Broadcom BCM20702 */\n"
                "    {CLASS_ANY,0x0b05,0x17cb,&usbbt_driver},  /* ASUS USB-BT400 (BCM20702) */\n"
                "    {0xE0,VENDOR_ANY,PRODUCT_ANY,&usbbt_driver}, /* wireless controller class: CSR8510 and others */\n\n"
                "#ifdef USB11_MASS_STORAGE\n    {USB_DEVICE_CLASS_STORAGE")],
        hdr: [("void usb_do_poll(void);\n",
               "void usb_do_poll(void);\n\n"
               "/* Added by the oracle builder: a USB Bluetooth adapter as raw HCI (Bluetooth adapter link). */\n"
               f"#define {BT_HOOK_MARK} 1\n"
               "#include <stdint.h>\n"
               "extern void (*usbbt_event_hook)(const uint8_t *data, int len); /* interrupt IN: HCI events */\n"
               "extern void (*usbbt_acl_hook)(const uint8_t *data, int len);   /* bulk IN: ACL data */\n"
               "int usbbt_hook_ready(void);\n"
               "int usbbt_hook_cmd(const void *pkt, int len);  /* one HCI command; 0 when sent */\n"
               "int usbbt_hook_acl(const void *pkt, int len);  /* one ACL packet; 0 when sent */\n")],
    }
    for f, pairs in edits.items():
        t = texts[f]
        for old, new in pairs:
            if t.count(old) != 1:
                raise RuntimeError(f"libxenon {f.name} is not the expected version (looking for {old.strip()[:40]!r}).")
            t = t.replace(old, new)
        texts[f] = t
    shutil.copy2(ORACLE_DIR / "x360_usbbt.c", root / "drivers" / "usb" / "usbbt.c")
    for f, t in texts.items():
        f.write_text(t, encoding="latin-1")
    return True


def devkit_has_bt_hooks(devkit: Path) -> bool:
    try:
        return BT_HOOK_MARK in (devkit / "usr" / "include" / "usb" / "usbmain.h").read_text(encoding="latin-1")
    except OSError:
        return False


def devkit_has_serial_hooks(devkit: Path) -> bool:
    try:
        return SERIAL_HOOK_MARK in (devkit / "usr" / "include" / "usb" / "usbmain.h").read_text(encoding="latin-1")
    except OSError:
        return False


def devkit_has_hid_hooks(devkit: Path) -> bool:
    try:
        return HID_HOOK_MARK in (devkit / "usr" / "include" / "input" / "input.h").read_text(encoding="latin-1")
    except OSError:
        return False


X360_MAKEFILE = r"""# Based on the devkitxenon example Makefile (Free60Project/libxenon; its makefile parts are GPL, from devkitPro).
#---------------------------------------------------------------------------------
# Clear the implicit built in rules
#---------------------------------------------------------------------------------
.SUFFIXES:
#---------------------------------------------------------------------------------
ifeq ($(strip $(DEVKITXENON)),)
$(error "Please set DEVKITXENON in your environment. export DEVKITXENON=<path to>devkitPPC")
endif

include $(DEVKITXENON)/rules

#---------------------------------------------------------------------------------
# TARGET is the name of the output
# BUILD is the directory where object files & intermediate files will be placed
# SOURCES is a list of directories containing source code
# INCLUDES is a list of directories containing extra header files
#---------------------------------------------------------------------------------
TARGET		:=	xenon_oracle
BUILD		:=	build
SOURCES		:=	source
DATA		:=
INCLUDES	:=

#---------------------------------------------------------------------------------
# options for code generation
#---------------------------------------------------------------------------------

CFLAGS	= -g -O2 -Wall $(MACHDEP) $(INCLUDE)
CXXFLAGS	=	$(CFLAGS)

LDFLAGS	=	-g $(MACHDEP) -Wl,--gc-sections -Wl,-Map,$(notdir $@).map

#---------------------------------------------------------------------------------
# any extra libraries we wish to link with the project
#---------------------------------------------------------------------------------
LIBS	:=	-lxenon -lm

#---------------------------------------------------------------------------------
# list of directories containing libraries, this must be the top level containing
# include and lib
#---------------------------------------------------------------------------------
LIBDIRS	:=

#---------------------------------------------------------------------------------
# no real need to edit anything past this point unless you need to add additional
# rules for different file extensions
#---------------------------------------------------------------------------------
ifneq ($(BUILD),$(notdir $(CURDIR)))
#---------------------------------------------------------------------------------

export OUTPUT	:=	$(CURDIR)/$(TARGET)

export VPATH	:=	$(foreach dir,$(SOURCES),$(CURDIR)/$(dir)) \
					$(foreach dir,$(DATA),$(CURDIR)/$(dir))

export DEPSDIR	:=	$(CURDIR)/$(BUILD)

#---------------------------------------------------------------------------------
# automatically build a list of object files for our project
#---------------------------------------------------------------------------------
CFILES		:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.c)))
CPPFILES	:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.cpp)))
sFILES		:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.s)))
SFILES		:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.S)))
BINFILES	:=	$(foreach dir,$(DATA),$(notdir $(wildcard $(dir)/*.*)))

#---------------------------------------------------------------------------------
# use CXX for linking C++ projects, CC for standard C
#---------------------------------------------------------------------------------
ifeq ($(strip $(CPPFILES)),)
	export LD	:=	$(CC)
else
	export LD	:=	$(CXX)
endif

export OFILES	:=	$(addsuffix .o,$(BINFILES)) \
					$(CPPFILES:.cpp=.o) $(CFILES:.c=.o) \
					$(sFILES:.s=.o) $(SFILES:.S=.o)

#---------------------------------------------------------------------------------
# build a list of include paths
#---------------------------------------------------------------------------------
export INCLUDE	:=	$(foreach dir,$(INCLUDES),-I$(CURDIR)/$(dir)) \
					$(foreach dir,$(LIBDIRS),-I$(dir)/include) \
					-I$(CURDIR)/$(BUILD) \
					-I$(LIBXENON_INC)

#---------------------------------------------------------------------------------
# build a list of library paths
#---------------------------------------------------------------------------------
export LIBPATHS	:=	$(foreach dir,$(LIBDIRS),-L$(dir)/lib) \
					-L$(LIBXENON_LIB)

export OUTPUT	:=	$(CURDIR)/$(TARGET)
.PHONY: $(BUILD) clean

#---------------------------------------------------------------------------------
$(BUILD):
	@[ -d $@ ] || mkdir -p $@
	@$(MAKE) --no-print-directory -C $(BUILD) -f $(CURDIR)/Makefile

#---------------------------------------------------------------------------------
clean:
	@echo clean ...
	@rm -fr $(BUILD) $(OUTPUT).elf $(OUTPUT).elf32

#---------------------------------------------------------------------------------
else

DEPENDS	:=	$(OFILES:.o=.d)

#---------------------------------------------------------------------------------
# main targets
#---------------------------------------------------------------------------------
$(OUTPUT).elf32: $(OUTPUT).elf
$(OUTPUT).elf: $(OFILES)

-include $(DEPENDS)

#---------------------------------------------------------------------------------
endif
#---------------------------------------------------------------------------------

"""

RUN_MCP_SH = """\
#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
ENV_DIR="$DIR/.runtime/env"
mkdir -p "$DIR/.local_state/home" "$DIR/.local_state/tmp" "$DIR/.local_state/cache"

export HOME="$DIR/.local_state/home"
export TMPDIR="$DIR/.local_state/tmp"
export XDG_CACHE_HOME="$DIR/.local_state/cache"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export PATH="$ENV_DIR/bin"
[ -f "$ENV_DIR/ssl/cacert.pem" ] && export SSL_CERT_FILE="$ENV_DIR/ssl/cacert.pem"

exec "$ENV_DIR/bin/python" "$DIR/ps3_math_mcp.py"
"""


def write_fallback_icon(path: Path) -> None:
    w, h = 320, 176
    rows = []
    for y in range(h):
        border = (y < 6 or y >= h - 6)
        row = bytearray([0])
        for x in range(w):
            if border or x < 6 or x >= w - 6:
                row.extend((34, 197, 94))
            else:
                row.extend((13, 17, 23))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def ensure_local_state_dirs() -> None:
    for sub in ("home", "tmp", "cache", "config", "share"):
        (LOCAL_STATE / sub).mkdir(parents=True, exist_ok=True)


def ensure_portable_shims() -> None:
    SHIM_DIR.mkdir(parents=True, exist_ok=True)
    py_exe = ENV_BIN / "python"
    if not py_exe.is_file():
        return
    for name in ("python", "python3"):
        link = SHIM_DIR / name
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(py_exe)


def isolated_env(
    extra_paths: list[Path] | None = None,
    include_env_lib: bool = False,
    temp_dir: str | Path | None = None,
) -> dict[str, str]:
    ensure_local_state_dirs()
    ensure_portable_shims()
    chosen_tmp_raw = temp_dir or os.environ.get("GARLIC_ORACLE_TMPDIR", "").strip()
    if chosen_tmp_raw:
        tmp_path = Path(str(chosen_tmp_raw)).expanduser().resolve()
        tmp_path.mkdir(parents=True, exist_ok=True)
    else:
        tmp_path = LOCAL_STATE / "tmp"
    path_list = [str(p) for p in (extra_paths or [])] + [str(ENV_BIN), str(SHIM_DIR)]
    env = {
        "PATH": ":".join(path_list),
        "HOME": str(LOCAL_STATE / "home"),
        "TMPDIR": str(tmp_path),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "XDG_CACHE_HOME": str(LOCAL_STATE / "cache"),
        "XDG_CONFIG_HOME": str(LOCAL_STATE / "config"),
        "XDG_DATA_HOME": str(LOCAL_STATE / "share"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    cacert = ENV_DIR / "ssl" / "cacert.pem"
    if cacert.is_file():
        env["SSL_CERT_FILE"] = str(cacert)
    # Downloads (micromamba, pip, wget in the 360 toolchain script) honour the user's proxy
    # settings, like the builder's own downloads do. Console traffic never uses a proxy.
    for k in ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    if include_env_lib and ENV_LIB.is_dir():
        env["LD_LIBRARY_PATH"] = str(ENV_LIB)
    return env


KEY_RE = r"[A-Za-z0-9_-]{16,60}"


def key_problem(key: str, label: str) -> str | None:
    """Why a console key isn't acceptable, or None. Keys made with Random/New always pass."""
    if not re.fullmatch(KEY_RE, key):
        return f"{label} must be 16-60 characters (letters, numbers, _ or -). Press Random for a strong one."
    if len(set(key)) < 8:
        return f"{label} is too easy to guess (fewer than 8 different characters). Press Random for a strong one."
    return None


def new_api_key(n: int = 24) -> str:
    """A random key of letters and digits (about 140 bits for 24 characters)."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(n))


def write_private(path: Path, text: str, mode: int = 0o600) -> None:
    """Write a file that holds keys or passwords: readable by its owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect would carry the key to another host
        return None


# Requests to a console or webMAN: never through a proxy (it could be outside your network),
# never following a redirect (urllib would resend X-API-Key / Authorization to the new host).
_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def lan_urlopen(req, timeout: float):
    return _LAN_OPENER.open(req, timeout=timeout)


def is_lan_ipv4(host: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(addr in net for net in RFC1918_NETS)


def webman_http_request(url: str, user: str, password: str, timeout: int = 10):
    headers = {"User-Agent": "ps3-math-node-builder/3.2"}
    if password:
        token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, headers=headers)
    return lan_urlopen(req, timeout=timeout)


def parse_cpursx_html(raw_html: str) -> dict:
    cleaned = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html)
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    text = re.sub(r"\s+", " ", cleaned).strip()

    cpu_c = rsx_c = cpu_f = rsx_f = fan_pct = None
    fan_mode = None
    mem_free = hdd_free = None

    m = re.search(r"\bCPU\s*:\s*(\d{1,3})\s*°?\s*C\b", text, re.I)
    if m:
        cpu_c = int(m.group(1))
    else:
        mf = re.search(r"\bCPU\s*:\s*(\d{2,3})\s*°?\s*F\b", text, re.I)
        if mf:
            cpu_f = int(mf.group(1))
            cpu_c = round((cpu_f - 32) * 5 / 9)

    m = re.search(r"\bRSX\s*:\s*(\d{1,3})\s*°?\s*C\b", text, re.I)
    if m:
        rsx_c = int(m.group(1))
    else:
        mf = re.search(r"\bRSX\s*:\s*(\d{2,3})\s*°?\s*F\b", text, re.I)
        if mf:
            rsx_f = int(mf.group(1))
            rsx_c = round((rsx_f - 32) * 5 / 9)

    if cpu_c is not None and cpu_f is None:
        cpu_f = round(cpu_c * 9 / 5 + 32)
    if rsx_c is not None and rsx_f is None:
        rsx_f = round(rsx_c * 9 / 5 + 32)

    fm = re.search(r"\bFAN(?:\s+SPEED)?\s*[:=]?\s*(\d{1,3})\s*%(?:\s*\(([^)]{1,24})\))?", text, re.I)
    if fm:
        fan_pct = int(fm.group(1))
        if fm.group(2):
            cand = fm.group(2).strip()
            if not re.fullmatch(r"0x[0-9a-fA-F]+", cand):
                fan_mode = cand
    else:
        fm2 = re.search(r"\b(\d{1,3})\s*%\s*\(\s*0x[0-9a-fA-F]{2}\s*\)", text)
        if fm2:
            fan_pct = int(fm2.group(1))

    if not fan_mode:
        mm = re.search(r"\b(SYSCON|AUTO\s*#?2?|DYNAMIC|DYN|MANUAL|MAN)\b", text, re.I)
        if mm:
            fan_mode = mm.group(1).upper()

    mem_m = re.search(r"\bMEM\s*:\s*([0-9][0-9.,]*\s*[KMGT]?B)\b", text, re.I)
    if mem_m:
        mem_free = mem_m.group(1).strip()

    hdd_m = re.search(r"\bHDD\s*:\s*([0-9][0-9.,]*\s*[KMGT]?B)\b", text, re.I)
    if hdd_m:
        hdd_free = hdd_m.group(1).strip()

    temps = [t for t in (cpu_c, rsx_c) if t is not None]
    if not temps:
        thermal_status = "unknown"
    elif max(temps) >= 75:
        thermal_status = "hot"
    elif max(temps) >= 68:
        thermal_status = "warm"
    else:
        thermal_status = "cool"

    return {
        "cpu_c": cpu_c,
        "cpu_f": cpu_f,
        "rsx_c": rsx_c,
        "rsx_f": rsx_f,
        "fan_pct": fan_pct,
        "fan_mode": fan_mode,
        "mem_free": mem_free,
        "hdd_free": hdd_free,
        "thermal_status": thermal_status,
    }


def fetch_webman_telemetry(ip: str, user: str, password: str, timeout: int = 3) -> dict:
    if not is_lan_ipv4(ip):
        return {"ok": False, "ip": ip, "error": "Private RFC1918 IPv4 required"}
    url = f"http://{ip}/cpursx.ps3"
    try:
        with webman_http_request(url, user, password, timeout=timeout) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
        return {"ok": True, "ip": ip, "source": url, "read_only": True, **parse_cpursx_html(raw)}
    except Exception as exc:
        return {"ok": False, "ip": ip, "source": url, "read_only": True, "error": str(exc)}


def find_toolchain_paths() -> tuple[Path, Path] | None:
    if not TOOLCHAIN_DIR.exists():
        return None
    ps3dev_root, psl1ght_root = None, None
    for gcc in TOOLCHAIN_DIR.rglob("ppu-gcc"):
        if gcc.is_file() and gcc.parent.name == "bin" and gcc.parent.parent.name == "ppu":
            ps3dev_root = gcc.parent.parent.parent
            break
    for rules in TOOLCHAIN_DIR.rglob("ppu_rules"):
        if rules.is_file():
            psl1ght_root = rules.parent
            break
    if ps3dev_root and psl1ght_root:
        return ps3dev_root, psl1ght_root
    return None


def find_sdk_tool(ps3dev_root: Path, psl1ght_root: Path, names: tuple[str, ...]) -> Path | None:
    for d in (psl1ght_root / "bin", ps3dev_root / "bin"):
        for n in names:
            p = d / n
            if p.is_file():
                return p
    return None


def rewrite_sdk_python_shebangs(ps3dev_root: Path, psl1ght_root: Path) -> None:
    for bdir in {ps3dev_root / "bin", psl1ght_root / "bin"}:
        if not bdir.is_dir():
            continue
        for item in bdir.iterdir():
            if not item.is_file():
                continue
            try:
                raw = item.read_bytes()
            except Exception:
                continue
            if raw.startswith(b"#!") and b"\n" in raw[:128]:
                first, rest = raw.split(b"\n", 1)
                low = first.lower()
                if b"python" in low and first.strip() != b"#!/usr/bin/env python3":
                    item.write_bytes(b"#!/usr/bin/env python3\n" + rest)
                    item.chmod(item.stat().st_mode | 0o111)


def safe_extract_zip(archive: Path, dest: Path, max_bytes: int = 1024 * 1024 * 1024) -> None:
    import stat as _stat
    dest_resolved = dest.resolve()
    total_size = 0
    with zipfile.ZipFile(archive, "r") as zf:
        safe_members = []
        for member in zf.infolist():
            mode = (member.external_attr >> 16) & 0xFFFF
            if _stat.S_ISLNK(mode):
                raise RuntimeError(f"Blocked symlink in zip: {member.filename}")
            if member.filename.startswith("/") or ".." in Path(member.filename).parts \
                    or not _within(dest_resolved, dest / member.filename):
                raise RuntimeError(f"Blocked unsafe zip path: {member.filename}")
            total_size += max(0, int(member.file_size))
            if total_size > max_bytes:
                raise RuntimeError(f"Zip archive uncompressed size exceeds limit: {archive.name}")
            safe_members.append(member)
        for member in safe_members:
            zf.extract(member, dest)


def _within(base: Path, target: Path) -> bool:
    base, target = base.resolve(), target.resolve()
    return target == base or base in target.parents


def safe_extract_tar(archive: Path, dest: Path) -> None:
    """Extract a tar (gz, xz, bz2 or zst) without letting any entry or link leave dest."""
    dest.mkdir(parents=True, exist_ok=True)
    lname = archive.name.lower()
    plain_tar = None
    if lname.endswith((".tar.zst", ".zst", ".tzst")):
        zstd_bin = ENV_BIN / "zstd"
        if not zstd_bin.is_file():
            raise RuntimeError("Portable zstd missing in .runtime/env/bin.")
        plain_tar = LOCAL_STATE / "tmp" / (archive.name + ".tar")
        subprocess.run([str(zstd_bin), "-d", "-q", "-f", str(archive), "-o", str(plain_tar)],
                       check=True, env=isolated_env())
        archive = plain_tar
    try:
        with tarfile.open(archive, "r:*") as tf:
            for m in tf.getmembers():
                if m.name.startswith("/") or ".." in Path(m.name).parts or not _within(dest, dest / m.name):
                    raise RuntimeError(f"Blocked unsafe path in archive: {m.name}")
                if m.issym() or m.islnk():
                    base = (dest / m.name).parent if m.issym() else dest
                    if m.linkname.startswith("/") or not _within(dest, base / m.linkname):
                        raise RuntimeError(f"Blocked unsafe link in archive: {m.name} -> {m.linkname}")
                if m.isdev():
                    raise RuntimeError(f"Blocked device file in archive: {m.name}")
            if hasattr(tarfile, "data_filter"):
                tf.extractall(dest, filter="data")  # Python's own checks too (3.12+)
            else:
                tf.extractall(dest)
    finally:
        if plain_tar is not None:
            plain_tar.unlink(missing_ok=True)


def validate_pkg(pkg_path: Path, expected_content_id: str) -> tuple[bool, str, bool]:
    if not pkg_path.is_file():
        return False, f"{pkg_path.name} not found.", False
    data = pkg_path.read_bytes()
    if len(data) < 0x80:
        return False, f"{pkg_path.name} is too small ({len(data)} bytes).", False
    if data[0:4] != b"\x7fPKG":
        return False, f"{pkg_path.name} missing \\x7fPKG magic.", False
    rev = struct.unpack(">H", data[4:6])[0]
    pkg_type = struct.unpack(">H", data[6:8])[0]
    declared_size = struct.unpack(">Q", data[0x18:0x20])[0]
    cid = data[0x30:0x54].decode("ascii", errors="replace").rstrip("\x00")
    if pkg_type != 0x0001:
        return False, f"Unexpected PKG type 0x{pkg_type:04x} (expected PS3 0x0001).", False
    if declared_size != len(data):
        return False, f"Size mismatch: header={declared_size}, file={len(data)}.", False
    if cid != expected_content_id:
        return False, f"ContentID mismatch: got '{cid}', expected '{expected_content_id}'.", False
    is_final = (rev == 0x8000)
    kind = "Finalized Retail/NPDRM (0x8000)" if is_final else f"Debug (0x{rev:04x})"
    return True, f"Valid {kind} | CID={cid} | {len(data):,} bytes", is_final


def check_xenon_elf(path: Path) -> tuple[bool, str]:
    """A 32-bit big-endian PowerPC ELF executable, as XeLL loads."""
    if not path.is_file():
        return False, f"{path.name} not found"
    head = path.read_bytes()[:52]
    if len(head) < 52 or head[:4] != b"\x7fELF":
        return False, "not an ELF file"
    if head[4] != 1 or head[5] != 2:
        return False, "not 32-bit big-endian"
    if struct.unpack(">H", head[18:20])[0] != 20:
        return False, "not PowerPC (e_machine != 20)"
    return True, f"ELF32 PowerPC, entry 0x{struct.unpack('>I', head[24:28])[0]:08x}, {path.stat().st_size:,} bytes"


class BuilderBackend:
    def __init__(self):
        self.lock = threading.Lock()
        self.bridges: dict = {}  # USB link bridges started for the consoles, by console
        self.bridge_lock = threading.Lock()
        self.logs: list[str] = ["PS3 + Xbox 360 oracle builder ready."]
        self.log_base = 0  # lines trimmed off the front; log indexes stay absolute
        self.busy = False
        self._tele_cache: dict | None = None
        self.cfg = self._load_cfg()

    def _load_cfg(self) -> dict:
        default = {
            "port": "8080",
            "api_key": new_api_key(),
            "ps3_ip": "192.168.1.50",
            "ftp_user": "anonymous",
            "ftp_pass": "",
            "title": "PS3 Math Oracle",
            "appid": "MATHV0001",
            "x360_ip": "192.168.1.60",
            "x360_port": "8080",
            "x360_key": new_api_key(),
            "x360_usb": "",
            "x360_devkit": "",
            "use_ps3": "1",
            "use_360": "1",
            "ps3_link": "",     # USB link: the PC end of the cable, e.g. /dev/ttyUSB0 (blank: network)
            "x360_link": "",
            "x360_is_e": "",    # "1": an Xbox 360 E (Winchester); Bad Update's stick keeps XeLL Launch's own xell.bin
        }
        if CONFIG_FILE.is_file():
            try:
                saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                default.update({k: str(v) for k, v in saved.items() if k in default})
            except Exception:
                pass
        return default

    def save_cfg(self, data: dict) -> None:
        with self.lock:
            for k in ("port", "api_key", "ps3_ip", "ftp_user", "ftp_pass", "title", "appid",
                      "x360_ip", "x360_port", "x360_key", "x360_usb", "x360_devkit", "use_ps3", "use_360",
                      "ps3_link", "x360_link", "x360_is_e"):
                if k in data:
                    self.cfg[k] = str(data[k])
            self.cfg["appid"] = self.cfg["appid"].strip().upper()
            if not self.cfg["ftp_user"].strip():
                self.cfg["ftp_user"] = "anonymous"
            self._tele_cache = None
            write_private(CONFIG_FILE, json.dumps(self.cfg, indent=2))

    def log(self, msg: str) -> None:
        with self.lock:
            self.logs.append(msg)
            if len(self.logs) > 2000:
                self.log_base += len(self.logs) - 1500
                self.logs = self.logs[-1500:]

    def get_best_pkg(self) -> Path | None:
        found = [p for p in (WORK_DIR / n for n in ("ps3-math-node.gnpdrm.pkg", "ps3-math-node.pkg")) if p.is_file()]
        return max(found, key=lambda p: p.stat().st_mtime_ns) if found else None

    def get_state(self, since: int = 0) -> dict:
        rt_ok = (ENV_BIN / "make").is_file() and (ENV_BIN / "bash").is_file()
        tc = find_toolchain_paths()
        deps_ok = all((SOURCE_DIR / f).is_file() for f in ("tinyexpr.c", "tinyexpr.h", "font8x8_basic.h"))
        pkg = self.get_best_pkg()
        archives = [
            p.name for p in sorted(WORK_DIR.iterdir())
            if p.is_file() and p.name.lower().endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.zst", ".zip"))
        ]
        with self.lock:
            # since is an absolute line number, so trimming never repeats or skips lines.
            start = since - self.log_base
            new_logs = self.logs[start:] if 0 <= start <= len(self.logs) else self.logs[:]
            return {
                "work_dir": str(WORK_DIR),
                "runtime": "Isolated" if rt_ok else "Missing (.runtime)",
                "toolchain": f"Ready ({tc[0].relative_to(WORK_DIR)})" if tc else "Not installed",
                "deps": "Ready" if deps_ok else "Missing",
                "pkg": pkg.name if pkg else "Not built",
                "x360_toolchain": "Ready" if self.x360_devkit() else "Not installed",
                "x360_elf": X360_ELF.name if X360_ELF.is_file() else "Not built",
                "busy": self.busy,
                "config": dict(self.cfg),
                "archives": archives,
                "logs": new_logs,
                "next_index": self.log_base + len(self.logs),
            }

    def get_telemetry(
        self,
        ip_override: str | None = None,
        user_override: str | None = None,
        pass_override: str | None = None,
        force: bool = False,
    ) -> dict:
        with self.lock:
            ip = (ip_override if ip_override is not None else self.cfg.get("ps3_ip", "")).strip()
            user = (user_override if user_override is not None else self.cfg.get("ftp_user", "anonymous")).strip() or "anonymous"
            password = pass_override if pass_override is not None else self.cfg.get("ftp_pass", "")
            cache = self._tele_cache
            now = time.monotonic()
            if not force and cache and cache.get("key") == (ip, user, password) and (now - cache.get("ts", 0)) < 2.0:
                return dict(cache["data"])
        result = fetch_webman_telemetry(ip, user, password, timeout=3)
        with self.lock:
            self._tele_cache = {"key": (ip, user, password), "ts": time.monotonic(), "data": result}
        return result

    def validate(self, data: dict, require_ip: bool = False, network: bool = False) -> tuple[int, str, str, str, str]:
        """network=True: the action needs the PS3's network address even when a USB link is set (FTP install)."""
        self.save_cfg(data)
        with self.lock:
            c = dict(self.cfg)
        try:
            port = int(c["port"].strip())
            if not (1024 <= port <= 65535):
                raise ValueError
        except ValueError:
            raise ValueError("Port must be an integer between 1024 and 65535.")
        key = c["api_key"].strip()
        problem = key_problem(key, "API Key")
        if problem:
            raise ValueError(problem)
        appid = c["appid"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{9}", appid):
            raise ValueError("PS3 App ID must be exactly 9 uppercase alphanumeric characters (e.g. MATHV0001).")
        title = c["title"].strip()
        if not re.fullmatch(r"[A-Za-z0-9 _+.-]{1,48}", title):
            raise ValueError("XMB App Title must be 1-48 chars using only letters, numbers, spaces, and _ + . -")
        ip = c["ps3_ip"].strip()
        if require_ip and not is_lan_ipv4(ip) and (network or not c.get("ps3_link", "").strip()):
            raise ValueError("PS3 IP must be a private LAN IPv4 address (e.g. 192.168.1.50); "
                             "keys and passwords are only sent to your own network.")
        return port, key, title, appid, ip

    def run_bg(self, fn) -> None:
        with self.lock:
            if self.busy:
                raise RuntimeError("A task is already running.")
            self.busy = True

        def worker():
            try:
                fn()
            except Exception as exc:
                self.log(f"[ERROR] {exc}")
            finally:
                with self.lock:
                    self.busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _download_file(self, url: str, dest: Path, backup_urls: tuple[str, ...] = ()):
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.part.{os.getpid()}")
        candidates = [url] + [u for u in backup_urls if u and u != url]
        last_err: Exception | None = None
        for idx, candidate in enumerate(candidates):
            self.log(f"Downloading {'backup ' if idx else ''}{candidate} ...")
            req = urllib.request.Request(candidate, headers={"User-Agent": "ps3-math-node-builder/3.2"})
            try:
                with urllib.request.urlopen(req, timeout=90) as resp, open(tmp, "wb") as out:
                    shutil.copyfileobj(resp, out)
                os.replace(str(tmp), str(dest))
                return
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                last_err = exc
        raise RuntimeError(f"Download failed for {dest.name}: {last_err}") from last_err

    def _ensure_c_deps(self, dest: Path = SOURCE_DIR, only: tuple[str, ...] = ()):
        dest.mkdir(parents=True, exist_ok=True)
        where = dest.relative_to(WORK_DIR) if _within(WORK_DIR, dest) else dest
        for name, url, sha in C_DEPS:
            if only and name not in only:
                continue
            p = dest / name
            if p.is_file() and sha256_file(p) == sha:
                self.log(f"Found {where}/{name} (SHA-256 OK)")
                continue
            if p.is_file():
                self.log(f"[WARN] {where}/{name} doesn't match the pinned SHA-256; downloading the pinned copy.")
            tmp = p.with_suffix(p.suffix + ".part")
            try:
                self._download_file(url, tmp)
                got = sha256_file(tmp)
                if got != sha:
                    raise RuntimeError(f"{name}: SHA-256 mismatch (got {got}). Not using it.")
                tmp.replace(p)
                self.log(f"Downloaded {where}/{name} (SHA-256 OK)")
            finally:
                tmp.unlink(missing_ok=True)

    def _probe_binary_loads(self, binary: Path, env: dict[str, str]) -> tuple[bool, str]:
        res = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
        err = (res.stderr or "") + (res.stdout or "")
        if res.returncode == 127 or "error while loading shared libraries" in err or "GLIBCXX_" in err:
            return False, err.strip()
        return True, ""

    def _build_sdk_env(self, ps3dev_root: Path, psl1ght_root: Path) -> dict[str, str]:
        extra = [ps3dev_root / "bin", ps3dev_root / "ppu" / "bin", ps3dev_root / "spu" / "bin"]
        if psl1ght_root != ps3dev_root:
            extra.insert(0, psl1ght_root / "bin")
        gcc = ps3dev_root / "ppu" / "bin" / "ppu-gcc"
        self_tool = find_sdk_tool(ps3dev_root, psl1ght_root, ("make_self_npdrm",))
        fin_tool = find_sdk_tool(ps3dev_root, psl1ght_root, ("package_finalize",))
        probe_obj = LOCAL_STATE / "tmp" / "cc1_probe.o"

        for use_env_lib in (False, True):
            env = isolated_env(extra, include_env_lib=use_env_lib)
            env["PS3DEV"] = str(ps3dev_root)
            env["PSL1GHT"] = str(psl1ght_root)
            try:
                cc_res = subprocess.run(
                    [str(gcc), "-x", "c", "-c", "-", "-o", str(probe_obj)],
                    input="int ps3_probe = 1;\n",
                    capture_output=True, text=True, env=env,
                )
                if cc_res.returncode != 0:
                    continue
                if all(self._probe_binary_loads(t, env)[0] for t in (self_tool, fin_tool) if t):
                    return env
            finally:
                if probe_obj.exists():
                    probe_obj.unlink()

        fallback = isolated_env(extra, include_env_lib=False)
        fallback["PS3DEV"] = str(ps3dev_root)
        fallback["PSL1GHT"] = str(psl1ght_root)
        return fallback

    def _extract_toolchain(self, archive: Path):
        if not archive.is_file():
            raise RuntimeError(f"Archive not found: {archive}")
        if TOOLCHAIN_DIR.exists():
            shutil.rmtree(TOOLCHAIN_DIR)
        TOOLCHAIN_DIR.mkdir(parents=True, exist_ok=True)
        self.log(f"Extracting {archive.name} into .ps3dev/ ...")
        if archive.name.lower().endswith(".zip"):
            safe_extract_zip(archive, TOOLCHAIN_DIR)
        else:
            safe_extract_tar(archive, TOOLCHAIN_DIR)

        tc = find_toolchain_paths()
        if not tc:
            raise RuntimeError("Extracted archive does not contain ppu_rules and ppu/bin/ppu-gcc.")
        ps3dev_root, psl1ght_root = tc
        for bdir in {ps3dev_root / "bin", ps3dev_root / "ppu" / "bin", ps3dev_root / "spu" / "bin", psl1ght_root / "bin"}:
            if bdir.is_dir():
                for item in bdir.iterdir():
                    if item.is_file():
                        item.chmod(item.stat().st_mode | 0o111)
        rewrite_sdk_python_shebangs(ps3dev_root, psl1ght_root)
        self.log(f"PS3DEV={ps3dev_root.relative_to(WORK_DIR)} | PSL1GHT={psl1ght_root.relative_to(WORK_DIR)}")

        env = self._build_sdk_env(ps3dev_root, psl1ght_root)
        ver = subprocess.run([str(ps3dev_root / "ppu" / "bin" / "ppu-gcc"), "--version"], capture_output=True, text=True, env=env)
        self.log(f"Verified compiler: {ver.stdout.splitlines()[0] if ver.stdout else 'OK'}")
        for tool_name in ("make_self_npdrm", "package_finalize"):
            t = find_sdk_tool(ps3dev_root, psl1ght_root, (tool_name,))
            if t:
                ok, err = self._probe_binary_loads(t, env)
                self.log(f"Verified {tool_name}: {'OK' if ok else 'LOAD ERROR -> ' + err}")

    def action_setup(self, data: dict):
        self.save_cfg(data)

        def task():
            ensure_local_state_dirs()
            self._ensure_c_deps()
            if find_toolchain_paths():
                self.log("Local toolchain already present in .ps3dev/ — skipping download.")
                return
            self.log("Querying GitHub API for latest ps3dev/ps3dev Linux release...")
            req = urllib.request.Request(PS3DEV_RELEASES_API, headers={"User-Agent": "ps3-math-node-builder/3.2"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                releases = json.loads(resp.read().decode("utf-8"))

            host_arch = platform.machine().lower()
            is_x64 = ("x86_64" in host_arch or "amd64" in host_arch)
            bad_arches = ("arm64", "aarch64") if is_x64 else ("x86_64", "amd64", "x64")
            asset_url, asset_name, asset_digest = None, None, ""
            for rel in releases:
                candidates = []
                for asset in rel.get("assets", []):
                    name = asset.get("name", "")
                    low = name.lower()
                    if any(b in low for b in ("macos", "darwin", "win", *bad_arches)):
                        continue
                    if ("linux" in low or "ubuntu" in low) and any(low.endswith(ext) for ext in (".tar.gz", ".tgz", ".tar.xz", ".tar.zst", ".zip")):
                        score = (2 if "24" in low else 0) + (1 if low.endswith((".tar.gz", ".tar.xz")) else 0)
                        candidates.append((score, asset["browser_download_url"], name, asset.get("digest") or ""))
                if candidates:
                    candidates.sort(key=lambda x: x[0], reverse=True)
                    _, asset_url, asset_name, asset_digest = candidates[0]
                    break
            if not asset_url:
                raise RuntimeError("Could not auto-detect a matching Linux archive. Place it in the workspace folder and click Load.")
            if not str(asset_url).startswith("https://github.com/"):
                raise RuntimeError(f"Unexpected download location: {asset_url}")
            dl_path = LOCAL_STATE / "tmp" / Path(asset_name).name
            try:
                self._download_file(asset_url, dl_path)
                got = sha256_file(dl_path)
                if asset_digest.startswith("sha256:"):
                    if got != asset_digest.split(":", 1)[1].lower():
                        raise RuntimeError(f"{asset_name}: SHA-256 doesn't match GitHub's digest. Not using it.")
                    self.log(f"{asset_name}: SHA-256 matches GitHub's digest.")
                else:
                    self.log(f"[WARN] GitHub gave no digest for {asset_name}; SHA-256 {got}")
                self._extract_toolchain(dl_path)
            finally:
                if dl_path.exists():
                    dl_path.unlink()

        self.run_bg(task)

    def action_load_archive(self, archive_str: str):
        p = Path(archive_str)
        if not p.is_absolute():
            p = WORK_DIR / p

        def task():
            ensure_local_state_dirs()
            self._ensure_c_deps()
            self._extract_toolchain(p)

        self.run_bg(task)

    def action_build(self, data: dict):
        port, key, title, appid, _ = self.validate(data)
        expected_cid = f"UP0001-{appid}_00-0000111122223333"

        def task():
            make_bin = ENV_BIN / "make"
            bash_bin = ENV_BIN / "bash"
            if not make_bin.is_file() or not bash_bin.is_file():
                raise RuntimeError("Portable make/bash missing in .runtime/env/bin. Launch via ./launch_webui.sh.")
            tc = find_toolchain_paths()
            if not tc:
                raise RuntimeError("No PS3 tools yet. Get them first (desktop: Build > Get PS3 tools; web: button 1).")
            ps3dev_root, psl1ght_root = tc
            self._ensure_c_deps()
            rewrite_sdk_python_shebangs(ps3dev_root, psl1ght_root)

            local_icon = WORK_DIR / "ICON0.PNG"
            if not local_icon.is_file() and (CODE_DIR / "ICON0.PNG").is_file():
                shutil.copy2(CODE_DIR / "ICON0.PNG", local_icon)
            if not local_icon.is_file():
                write_fallback_icon(local_icon)
                self.log("Generated local ICON0.PNG.")

            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            write_private(SOURCE_DIR / "build_config.h",
                          BUILD_CONFIG_H_TEMPLATE.format(port=port, api_key=key, appid=appid, stamp=stamp))
            (SOURCE_DIR / "main.c").write_text(MAIN_C_TEMPLATE, encoding="utf-8")
            (WORK_DIR / "Makefile").write_text(
                MAKEFILE_TEMPLATE.format(title=title, appid=appid),
                encoding="utf-8",
            )
            th = install_oracle_sources(SOURCE_DIR, "ps3")
            self.log(f"Wrote source/build_config.h, source/main.c, Makefile and the oracle table (ps3, hash {th}).")

            env = self._build_sdk_env(ps3dev_root, psl1ght_root)
            for target in ("clean", "all", "pkg"):
                cmd = [str(make_bin), f"SHELL={bash_bin}", target]
                self.log(f"$ make {target}  (isolated PATH, zero host tools)")
                proc = subprocess.Popen(
                    cmd, cwd=str(WORK_DIR), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    self.log(line.rstrip())
                if proc.wait() != 0:
                    # PSL1GHT's pkg rule builds the .pkg, copies it to .gnpdrm.pkg and only then runs
                    # package_finalize. If just that last step failed, the plain .pkg is fine; the copy
                    # isn't finalized, so it goes (it would be taken for the finalized one).
                    plain = WORK_DIR / "ps3-math-node.pkg"
                    if target == "pkg" and validate_pkg(plain, expected_cid)[0]:
                        copy = WORK_DIR / "ps3-math-node.gnpdrm.pkg"
                        if copy.is_file() and not validate_pkg(copy, expected_cid)[2]:
                            copy.unlink()
                        self.log("[WARN] package_finalize failed; using the plain .pkg (installs the same way "
                                 "with webMAN MOD or Package Manager on CFW/HEN).")
                        continue
                    raise RuntimeError(f"make {target} failed.")

            dbg_pkg = WORK_DIR / "ps3-math-node.pkg"
            ret_pkg = WORK_DIR / "ps3-math-node.gnpdrm.pkg"
            if dbg_pkg.is_file() and not ret_pkg.is_file():
                ok, _, is_final = validate_pkg(dbg_pkg, expected_cid)
                fin_tool = find_sdk_tool(ps3dev_root, psl1ght_root, ("package_finalize",))
                if ok and not is_final and fin_tool:
                    shutil.copy2(dbg_pkg, ret_pkg)
                    self.log(f"$ {fin_tool.name} {ret_pkg.name}")
                    res = subprocess.run([str(fin_tool), str(ret_pkg)], capture_output=True, text=True, env=env)
                    if res.returncode != 0:
                        self.log(f"[WARN] package_finalize failed: {res.stderr.strip()}")
                        ret_pkg.unlink(missing_ok=True)

            if ret_pkg.is_file() and not validate_pkg(ret_pkg, expected_cid)[2]:
                ret_pkg.unlink()  # not finalized after all: only the plain .pkg is kept
            verified = 0
            for fname in ("ps3-math-node.gnpdrm.pkg", "ps3-math-node.pkg"):
                p = WORK_DIR / fname
                if p.is_file():
                    ok, msg, _ = validate_pkg(p, expected_cid)
                    self.log(f"[{'PASS' if ok else 'FAIL'}] {p.name}: {msg}")
                    if not ok:
                        raise RuntimeError(f"PKG verification failed: {msg}")
                    verified += 1
            if verified == 0:
                raise RuntimeError("No .pkg was produced. Inspect make output above.")
            self.log("Build complete! Click '3. Deploy via webMAN MOD' or install via FAT32 USB.")

        self.run_bg(task)

    def action_deploy(self, data: dict):
        port, _, _, appid, ip = self.validate(data, require_ip=True, network=True)
        pkg = self.get_best_pkg()
        if not pkg:
            raise ValueError("Build the .pkg first (Step 2).")
        expected_cid = f"UP0001-{appid}_00-0000111122223333"
        ok, msg, _ = validate_pkg(pkg, expected_cid)
        if not ok:
            raise ValueError(msg)

        with self.lock:
            ftp_user = self.cfg["ftp_user"].strip() or "anonymous"
            ftp_pass = self.cfg["ftp_pass"]

        def task():
            # Installing over the app while it runs would replace its program under it: the PS3 refuses
            # or the install half-fails. Its start page needs no key, so this only asks "are you there?".
            try:
                with lan_urlopen(urllib.request.Request(f"http://{ip}:{port}/"), timeout=3):
                    running = True
            except urllib.error.HTTPError:
                running = True
            except Exception:
                running = False
            if running:
                raise RuntimeError("The oracle app is running on the PS3. Quit it first (Exit on the TV, pressed "
                                   "twice), then press Send to PS3 again.")
            try:
                with webman_http_request(f"http://{ip}/cpursx.ps3", ftp_user, ftp_pass, timeout=5) as resp:
                    self.log(f"[webMAN OK] Reachable on {ip} (HTTP {resp.status})")
            except Exception as exc:
                self.log(f"[WARN] webMAN HTTP pre-flight did not respond ({exc}). Trying FTP upload...")

            remote_path = "/dev_hdd0/packages/ps3-math-node.pkg"
            built = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(pkg.stat().st_mtime))
            self.log(f"[SEND] {pkg.name}: {pkg.stat().st_size:,} bytes, built {built}, from {WORK_DIR}")
            self.log(f"Uploading {pkg.name} to ftp://{ftp_user}@{ip}{remote_path} ...")
            with ftplib.FTP() as ftp:
                ftp.connect(ip, 21, timeout=15)
                ftp.login(ftp_user, ftp_pass)
                ftp.set_pasv(True)
                try:
                    ftp.cwd("/dev_hdd0/packages")
                except ftplib.error_perm:
                    ftp.mkd("/dev_hdd0/packages")
                    ftp.cwd("/dev_hdd0/packages")
                # Upload under a temporary name and rename it only when it's whole: a cut-off upload must never
                # sit at the name webMAN installs from (Package Manager would offer a broken package).
                part = "ps3-math-node.pkg.part"
                local_size = pkg.stat().st_size
                try:
                    with open(pkg, "rb") as f:
                        ftp.storbinary(f"STOR {part}", f, blocksize=65536)
                    # Compare sizes when the server can say (webMAN's FTP answers SIZE in binary mode).
                    try:
                        ftp.voidcmd("TYPE I")
                        remote_size = ftp.size(part)
                    except ftplib.all_errors:
                        remote_size = None
                    if remote_size is not None and remote_size != local_size:
                        raise RuntimeError(f"The upload was cut off ({remote_size:,} of {local_size:,} bytes on the "
                                           "PS3). Check the network and press Send to PS3 again.")
                    try:
                        ftp.delete("ps3-math-node.pkg")  # RNTO onto an existing file fails on some servers
                    except ftplib.error_perm:
                        pass  # no older copy there
                    ftp.rename(part, "ps3-math-node.pkg")
                except BaseException:
                    try:
                        ftp.delete(part)  # our own temporary file only
                    except ftplib.all_errors:
                        pass
                    raise
            self.log(f"[FTP OK] Uploaded {pkg.name} -> {remote_path}"
                     + (f" ({local_size:,} bytes, size checked)" if remote_size is not None else ""))

            install_url = f"http://{ip}/install_ps3{urllib.parse.quote(remote_path)}"
            self.log(f"Triggering webMAN MOD installer: GET {install_url}")
            try:
                with webman_http_request(install_url, ftp_user, ftp_pass, timeout=15) as resp:
                    self.log(f"[webMAN HTTP {resp.status}] Install triggered! Check your PS3 TV/XMB.")
            except Exception as exc:
                if not isinstance(exc, TimeoutError) and not isinstance(getattr(exc, "reason", None), TimeoutError):
                    self.log(f"[WARN] webMAN HTTP trigger failed ({exc}). Install via Package Manager > Install "
                             "Package Files > PS3 System Storage.")
                    return
                self.log("[INFO] webMAN didn't answer within 15 s; it may still be installing. Watch the TV. If "
                         "nothing happens, install it from Package Manager > Install Package Files > PS3 System "
                         "Storage.")

        self.run_bg(task)

    def action_export_mcp(self, data: dict):
        port, key, _, _, ip = self.validate(data, require_ip=True)
        with self.lock:
            ftp_user = self.cfg.get("ftp_user", "anonymous").strip() or "anonymous"
            ftp_pass = self.cfg.get("ftp_pass", "")
        bridge_path = WORK_DIR / "ps3_math_mcp.py"
        with self.lock:
            x360_url = f"http://{self.cfg.get('x360_ip', '').strip()}:{self.cfg.get('x360_port', '8080').strip()}"
            x360_key = self.cfg.get("x360_key", "").strip()
            links = {w: self.cfg.get(f"{w}_link", "").strip() for w in ("ps3", "x360")}
        ps3_url = f"http://{ip}:{port}"
        # Over the USB link the MCP tools talk to a bridge on this PC, which must be running.
        if links["ps3"] == BT_LINK:
            ps3_url = f"http://127.0.0.1:{BT_PORT}"
            self.log(f"MCP: PS3 over Bluetooth. Keep this running: {self.bt_command()}")
        elif links["ps3"]:
            ps3_url = f"http://127.0.0.1:{LINK_PORT_BASE}"
            self.log(f"MCP: PS3 over the USB link. Keep this running: python3 tools/usb_bridge.py "
                     f"{link_arg(links['ps3'])} --port {LINK_PORT_BASE}")
        if links["x360"]:
            x360_url = f"http://127.0.0.1:{LINK_PORT_BASE + 1}"
            self.log(f"MCP: 360 over the USB link. Keep this running: python3 tools/usb_bridge.py "
                     f"{link_arg(links['x360'])} --port {LINK_PORT_BASE + 1}")
        write_private(bridge_path, MCP_BRIDGE_TEMPLATE.format(ps3_ip=ip, port=port, api_key=key,
                                                              x360_url=x360_url, x360_key=x360_key))
        run_mcp = WORK_DIR / "run_mcp.sh"
        run_mcp.write_text(RUN_MCP_SH, encoding="utf-8")
        run_mcp.chmod(0o755)
        env_map = {
            "PS3_MATH_URL": ps3_url,
            "PS3_API_KEY": key,
            "WEBMAN_URL": f"http://{ip}",
            "X360_ORACLE_URL": x360_url,
            "X360_API_KEY": x360_key,
        }
        if ftp_pass:
            env_map["WEBMAN_USER"] = ftp_user
            env_map["WEBMAN_PASS"] = ftp_pass
        mcp_cfg = {
            "mcpServers": {
                "ps3-math": {
                    "command": str(run_mcp),
                    "args": [],
                    "env": env_map,
                }
            }
        }
        write_private(WORK_DIR / "mcp_config.json", json.dumps(mcp_cfg, indent=2))
        self.log("[EXPORTED] ps3_math_mcp.py, run_mcp.sh, and mcp_config.json (verify_math, solve_math, be_decode, be_struct, ppc_op, ppc_fpu, ppc_vmx, oracle_exec, oracle_compare, oracle_sweep, ps3_rsx_*, ps3_ps2_*, ps3_logs, ps3_telemetry). These files hold your keys: keep them out of git.")

    def action_test(self, data: dict):
        port, key, _, _, ip = self.validate(data, require_ip=True)
        base = self.oracle_base("ps3", ip, str(port))
        tests = [
            ("GET", "/api/status", None),
            ("GET", "/api/rsx", None),
            ("POST", "/rsx-surface", {"format": "A8R8G8B8", "width": 1280, "height": 720, "swizzled": 0}),
            ("GET", "/api/ps2", None),
            ("POST", "/ps2-check", {"gs_format": "PSMCT32", "width": 640, "height": 448}),
            ("GET", "/api/logs", None),
            ("POST", "/verify", {"expression": "(3**4 + 19) / 5", "expected": "20"}),
            ("POST", "/be-decode", {"hex": "3F800000"}),
            ("POST", "/be-struct", {"fmt": ">IfH", "hex": "0000002A3F8000000102"}),
            ("POST", "/ppc-op", {"op": "rlwinm", "ra": "0x80000001", "sh": 4, "mb": 0, "me": 31}),
            ("POST", "/ppc-op", {"op": "rlwinm", "ra": "0x80000001", "sh": 4, "mb": 28, "me": 3}),
            ("POST", "/ppc-op", {"op": "cntlzw", "ra": "0x00100000"}),
            ("POST", "/ppc-op", {"op": "addc", "ra": "0xFFFFFFFFFFFFFFFF", "rb": "1"}),
            ("POST", "/ppc-fpu", {"op": "fmadd", "a": "1.5", "b": "2.0", "c": "0.25"}),
            ("POST", "/ppc-fpu", {"op": "fres", "a": "2.0"}),
            ("POST", "/ppc-fpu", {"op": "frsqrte", "a": "4.0"}),
            ("POST", "/ppc-vmx", {"op": "vperm", "va": "000102030405060708090A0B0C0D0E0F", "vb": "101112131415161718191A1B1C1D1E1F", "vc": "1F1E1D1C00010203101112130F0E0D0C"}),
            ("POST", "/ppc-vmx", {"op": "vmaddfp", "va": "40000000404000004080000040A00000", "vb": "41200000412000004120000041200000", "vc": "3F0000003FC000004020000040600000"}),
        ]

        def task():
            for method, path, payload in tests:
                url = f"{base}{path}"
                self.log(f"{method} {url}" + (f" -> {payload}" if payload else ""))
                headers = {"X-API-Key": key}
                body = None
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                    body = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                try:
                    with lan_urlopen(req, timeout=5) as resp:
                        self.log(f"  [{resp.status}] {resp.read().decode('utf-8')}")
                except urllib.error.HTTPError as e:
                    self.log(f"  [HTTP {e.code}] {e.read().decode('utf-8', errors='replace')}")

        self.run_bg(task)

    # ------------------------------------------------------------ Xbox 360

    def x360_devkit(self) -> Path | None:
        """The libxenon toolchain: the one built here, or a folder set in x360_devkit."""
        cands = []
        if self.cfg.get("x360_devkit", "").strip():
            cands.append(Path(self.cfg["x360_devkit"].strip()).expanduser())
        cands.append(XENON_PREFIX)
        for d in cands:
            if (d / "bin" / "xenon-gcc").is_file() and (d / "usr" / "lib" / "libxenon.a").is_file() and (d / "rules").is_file():
                return d
        return None

    def validate_x360(self, data: dict, need_ip: bool = True) -> tuple[int, str, str]:
        """need_ip=False for the build: the program gets its address from the router (DHCP) and only the port and
        key are built in, so it can be built before the 360's address is known. [console-oracles 2026-12-08]"""
        self.save_cfg(data)
        with self.lock:
            c = dict(self.cfg)
        try:
            port = int(c["x360_port"].strip())
            if not (1024 <= port <= 65535):
                raise ValueError
        except ValueError:
            raise ValueError("360 port must be an integer between 1024 and 65535.")
        key = c["x360_key"].strip()
        problem = key_problem(key, "360 API key")
        if problem:
            raise ValueError(problem)
        ip = c["x360_ip"].strip()
        if need_ip and not is_lan_ipv4(ip) and not c.get("x360_link", "").strip():
            raise ValueError("360 IP must be a private LAN IPv4 address (e.g. 192.168.1.60), "
                             "or set a USB link cable under Advanced settings.")
        return port, key, ip

    def _run_logged(self, cmd: list[str], cwd: Path, env: dict[str, str], label: str) -> None:
        self.log(f"$ {label}")
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                self.log(line)
        if proc.wait() != 0:
            raise RuntimeError(f"{label} failed.")

    def _x360_host_env(self) -> dict[str, str]:
        """Isolated env with the portable host compilers (for building the cross toolchain)."""
        mm = RUNTIME_DIR / "bin" / "micromamba"
        have = lambda t: (ENV_BIN / t).exists() or (SHIM_DIR / t).exists() or (  # noqa: E731
            t in ("gcc", "g++") and any(ENV_BIN.glob(f"*-conda-linux-gnu-{t}")))
        missing = [t for t in ("gcc", "g++", "bison", "flex", "makeinfo", "wget", "patch") if not have(t)]
        if missing:
            if not mm.is_file():
                raise RuntimeError("Portable micromamba missing. Start the builder with ./launch_webui.sh.")
            self.log(f"Installing build tools into .runtime/env (missing: {', '.join(missing)}) ...")
            menv = isolated_env()
            menv["MAMBA_ROOT_PREFIX"] = str(RUNTIME_DIR)
            menv["CONDA_PKGS_DIRS"] = str(LOCAL_STATE / "pkgs")
            self._run_logged([str(mm), "install", "-y", "-p", str(ENV_DIR), "--root-prefix", str(RUNTIME_DIR),
                              "-c", "conda-forge", "--override-channels", *X360_TOOLCHAIN_PKGS],
                             WORK_DIR, menv, "micromamba install (360 build tools)")
        # conda-forge names its compilers and binutils <triplet>-gcc, <triplet>-ar, ...; configure
        # scripts look for the plain names, so give them those too.
        SHIM_DIR.mkdir(parents=True, exist_ok=True)
        for plain in ("gcc", "g++", "cpp", "cc", "c++", "ar", "ranlib", "nm", "strip", "as", "ld", "objdump",
                      "objcopy", "readelf"):
            if (ENV_BIN / plain).exists():
                continue
            base = {"cc": "gcc", "c++": "g++"}.get(plain, plain)
            found = sorted(ENV_BIN.glob(f"*-conda-linux-gnu-{base}"))
            link = SHIM_DIR / plain
            if found and not link.exists():
                link.symlink_to(found[0])
        # Make rules sometimes run `sh` by name; the isolated PATH has no /bin.
        sh = SHIM_DIR / "sh"
        if not sh.exists():
            sh.symlink_to("/bin/sh" if Path("/bin/sh").exists() else ENV_BIN / "bash")
        env = isolated_env([XENON_PREFIX / "bin"], include_env_lib=True)
        env["CPPFLAGS"] = f"-I{ENV_DIR / 'include'}"
        env["LDFLAGS"] = f"-L{ENV_DIR / 'lib'} -Wl,-rpath,{ENV_DIR / 'lib'}"
        # The portable host GCC is much newer than binutils 2.32 and the other sources the script
        # builds: compile them as C17 and keep newer GCCs' stricter errors as warnings, as on the
        # older compilers libxenon's own builds use (only for the host; the 360 compiler is separate).
        env["CC"] = "gcc -std=gnu17 -fpermissive"
        env["CXX"] = "g++"
        env["FREE60_DOCKER_BUILD"] = "true"  # the script must not try `sudo apt/dnf install`: tools are in .runtime
        env["PREFIX"] = str(XENON_PREFIX)
        env["DEVKITXENON"] = str(XENON_PREFIX)
        env["PARALLEL"] = f"-j{max(1, os.cpu_count() or 1)}"
        return env

    def action_x360_toolchain(self, data: dict):
        self.save_cfg(data)

        def task():
            ensure_local_state_dirs()
            src = XENON_DIR / "libxenon"
            have = self.x360_devkit()
            if have:
                if devkit_has_hid_hooks(have) and devkit_has_serial_hooks(have) and devkit_has_bt_hooks(have):
                    self.log(f"libxenon toolchain already present ({have}); delete .xenondev/ to rebuild.")
                    return
                if have != XENON_PREFIX or not (src / "toolchain" / "build-xenon-toolchain").is_file():
                    self.log(f"libxenon toolchain present ({have}). Its libxenon lacks the USB keyboard/mouse and "
                             "USB-link additions, so the 360 program will use gamepads and the network only. To add "
                             "them, build the tools here (clear the Advanced setting and press Get 360 tools).")
                    return
                patch_libxenon_hid(src)
                patch_libxenon_serial(src)
                patch_libxenon_bt(src)
                self.log("Rebuilding only libxenon, with USB keyboard, mouse, USB-link and Bluetooth adapter "
                         "support (a few minutes).")
                env = {k: v for k, v in self._x360_host_env().items() if k not in HOST_ONLY_VARS}
                script = src / "toolchain" / "build-xenon-toolchain"
                self._run_logged([str(ENV_BIN / "bash"), str(script), "libxenon"], script.parent, env,
                                 "build-xenon-toolchain libxenon")
                self.log("[OK] libxenon rebuilt with keyboard, mouse and USB-link support.")
                return
            XENON_DIR.mkdir(parents=True, exist_ok=True)
            if not (src / "toolchain" / "build-xenon-toolchain").is_file():
                arc = LOCAL_STATE / "tmp" / f"libxenon-{LIBXENON_COMMIT[:12]}.tar.gz"
                unpack = XENON_DIR / "unpack"
                try:
                    self._download_file(
                        LIBXENON_TARBALL,
                        arc,
                        backup_urls=(f"https://codeload.github.com/Free60Project/libxenon/tar.gz/{LIBXENON_COMMIT}",),
                    )
                    if unpack.exists():
                        shutil.rmtree(unpack)
                    unpack.mkdir()
                    safe_extract_tar(arc, unpack)
                    tops = [d for d in unpack.iterdir() if d.is_dir()]
                    if len(tops) != 1:
                        raise RuntimeError("Unexpected libxenon archive layout.")
                    if src.exists():
                        shutil.rmtree(src)
                    tops[0].rename(src)
                    self.log(f"libxenon {LIBXENON_COMMIT[:12]} unpacked into .xenondev/libxenon")
                finally:
                    arc.unlink(missing_ok=True)
                    if unpack.exists():
                        shutil.rmtree(unpack, ignore_errors=True)
            if patch_libxenon_hid(src):
                self.log("Patched libxenon's USB HID driver so the 360 program can read a USB keyboard and mouse.")
            if patch_libxenon_serial(src):
                self.log("Turned on libxenon's PL2303 USB-serial driver for the USB link.")
            if patch_libxenon_bt(src):
                self.log("Added a USB Bluetooth adapter driver to libxenon for the Bluetooth adapter link.")
            env = self._x360_host_env()
            script = src / "toolchain" / "build-xenon-toolchain"
            script.chmod(script.stat().st_mode | 0o111)
            self.log("Building binutils, GCC and newlib for the 360. This takes 30-90 minutes; "
                     "details go to .xenondev/libxenon/toolchain/build.log.")
            self._run_logged([str(ENV_BIN / "bash"), str(script), "toolchain"], script.parent, env, "build-xenon-toolchain toolchain")
            lib_env = {k: v for k, v in env.items() if k not in HOST_ONLY_VARS}
            self._run_logged([str(ENV_BIN / "bash"), str(script), "libxenon"], script.parent, lib_env,
                             "build-xenon-toolchain libxenon")
            if not self.x360_devkit():
                raise RuntimeError("Toolchain build finished but xenon-gcc or libxenon.a is missing. See build.log.")
            self.log("[OK] libxenon toolchain ready in .xenondev/xenon")

        self.run_bg(task)

    def action_x360_build(self, data: dict):
        port, key, _ = self.validate_x360(data, need_ip=False)

        def task():
            devkit = self.x360_devkit()
            if not devkit:
                raise RuntimeError("No 360 tools yet. Get them first (desktop: Build > Get 360 tools; web: button A), "
                                   "or set an existing libxenon toolchain under Advanced settings.")
            make_bin = ENV_BIN / "make"
            if not make_bin.is_file():
                raise RuntimeError("Portable make missing. Launch via ./launch_webui.sh.")
            srcdir = X360_DIR / "source"
            if X360_DIR != X360_CODE_DIR:  # building outside the suite's folder: bring the 360 program's sources along
                srcdir.mkdir(parents=True, exist_ok=True)
                for src in sorted((X360_CODE_DIR / "source").glob("*.[ch]")):
                    shutil.copy2(src, srcdir / src.name)
            build_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            write_private(srcdir / "build_config.h",
                          f'#pragma once\n#define DEFAULT_PORT {port}\n#define DEFAULT_API_KEY "{key}"\n'
                          f'#define BUILD_ID "{build_id}"\n')
            (X360_DIR / "build_id.txt").write_text(build_id + "\n", encoding="utf-8")
            th = install_oracle_sources(srcdir, "x360")
            self._ensure_c_deps(srcdir, only=("font8x8_basic.h",))
            (X360_DIR / "Makefile").write_text(X360_MAKEFILE, encoding="utf-8")
            if devkit_has_hid_hooks(devkit):
                self.log("Input on the 360: gamepads, USB keyboards and USB mice.")
            else:
                self.log("[WARN] This libxenon has no keyboard/mouse hooks: the 360 program will take gamepad input only. "
                         "Press 'Get 360 tools' again to add them (rebuilds libxenon only).")
            if devkit_has_serial_hooks(devkit):
                self.log("USB link on the 360: on (PL2303 cable, tools/usb_bridge.py on the PC).")
            else:
                self.log("[WARN] This libxenon has no USB-link support: the 360 program will use the network only. "
                         "Press 'Get 360 tools' again to add it (rebuilds libxenon only).")
            if devkit_has_bt_hooks(devkit):
                self.log("Bluetooth adapter link on the 360: on (a USB Bluetooth adapter in the 360, "
                         "tools/usb_bridge.py --bluetooth on the PC).")
            else:
                self.log("[INFO] This libxenon has no Bluetooth adapter driver. Press 'Get 360 tools' again to add it "
                         "(rebuilds libxenon only).")
            self.log(f"Wrote x360/Makefile, x360/source/build_config.h and the oracle table (x360, hash {th}).")
            env = isolated_env([devkit / "bin", devkit / "usr" / "bin"])
            env["DEVKITXENON"] = str(devkit)
            self._run_logged([str(make_bin), "clean"], X360_DIR, env, "make clean (x360)")
            self._run_logged([str(make_bin)], X360_DIR, env, "make (x360)")
            ok, msg = check_xenon_elf(X360_ELF)
            self.log(f"[{'PASS' if ok else 'FAIL'}] {X360_ELF.name}: {msg}")
            if not ok:
                raise RuntimeError(msg)
            self.log("Built. Next: copy it to the USB stick (Install step / web button C), then start XeLL on the 360.")

        self.run_bg(task)

    def action_x360_deploy(self, data: dict):
        self.save_cfg(data)
        ok, msg = check_xenon_elf(X360_ELF)
        if not ok:
            raise ValueError(f"Build the 360 program first ({msg}).")
        files = self.x360_stick_files()
        usb = self.x360_usb_root(require_fat32=True, confirmed=str(data.get("usb_confirmed") or ""))
        try:
            for rel, content in files.items():
                usb_safety.safe_write_bytes(usb, rel, content)
                self.log(f"[OK] On the stick: {rel} ({len(content):,} bytes)")
        finally:
            usb_safety.end_writes(usb)
        self.log("On the 360, with the stick plugged in, start XeLL: Peer Pressure: power on with the eject button; "
                 "Bad Update: start it, then open XeLL Launch; RGH/JTAG: boot XeLL. XeLL loads xenon.elf; the oracle shows its address "
                 "and the board model on the TV. 360 E (Winchester): use a Winchester-compatible XeLL Reloaded build.")

    def x360_stick_files(self) -> dict[str, bytes]:
        is_e = str(self.cfg.get("x360_is_e", "")).strip() in ("1", "true", "yes")
        folders = [d for d in (X360_DIR / "badupdate", X360_CODE_DIR / "badupdate") if d.is_dir()]
        return usb_safety.oracle_stick_files(X360_ELF, list(dict.fromkeys(folders)), is_e)

    def x360_stick_folder(self, data: dict | None = None) -> Path:
        """A folder on this PC holding exactly what goes on the stick, for the person to copy. Touches no drive."""
        if data:
            self.save_cfg(data)
        ok, msg = check_xenon_elf(X360_ELF)
        if not ok:
            raise ValueError(f"Build the 360 program first ({msg}).")
        folder = X360_DIR / "for-the-stick"
        for rel, content in self.x360_stick_files().items():
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        return folder

    def x360_usb_root(self, require_fat32: bool = True, confirmed: str | None = None) -> Path:
        """The checked stick. For a write, `confirmed` must be the exact identity line the person said yes to
        (x360_usb_identity); None only checks (nothing can be written without a confirmation)."""
        if not (USB_WRITES_CLEARED and usb_safety.USB_WRITES_CLEARED):
            raise RuntimeError(USB_OFF_MESSAGE)
        usb, _ = usb_safety.validate_usb_stick(
            self.cfg.get("x360_usb", ""),
            require_fat32=require_fat32,
            check_xell=True,
            work_dir=WORK_DIR,
        )
        if confirmed is not None:
            usb_safety.confirm_writes(usb, confirmed)
        return usb

    def x360_usb_identity(self, data: dict | None = None, require_fat32: bool = True) -> str:
        """One line naming the exact drive behind the chosen stick folder (model, size, serial, bus, device), for the
        front end to show in its "write to this drive?" question. Checks only: writes nothing."""
        if data:
            self.save_cfg(data)
        return usb_safety.stick_identity(self.x360_usb_root(require_fat32=require_fat32))

    def peer_pressure_zip(self, name: str) -> Path:
        """The user's own copy of a Peer Pressure release zip, checked to look like the real thing."""
        z = PEER_PRESSURE_DIR / name
        if not z.is_file():
            raise ValueError(f"Peer Pressure's {name} isn't in x360/peer-pressure/ yet. Download it from "
                             f"{PEER_PRESSURE_RELEASES} (the newest release) and put the .zip file in that folder "
                             "(don't unzip it).")
        try:
            with zipfile.ZipFile(z) as zf:
                names = {n.replace("\\", "/") for n in zf.namelist()}
                notice = zf.read("license.txt").decode("utf-8", "replace") if "license.txt" in names else ""
        except (zipfile.BadZipFile, OSError) as e:
            raise ValueError(f"{name} can't be opened ({e}). Download it again from {PEER_PRESSURE_RELEASES}.")
        if "BadUpdatePayload/default.xex" not in names or "Peer Pressure" not in notice:
            raise ValueError(f"{name} doesn't look like Peer Pressure's installer. Download it again from "
                             f"{PEER_PRESSURE_RELEASES}.")
        self.log(f"Using {name}, SHA-256 {hashlib.sha256(z.read_bytes()).hexdigest()} (compare it with the "
                 "releases page if you like).")
        return z

    def action_x360_softmod_usb(self, data: dict):
        """First time only: put the Peer Pressure installer on the 360's USB stick (BadUpdatePayload/ and Content/
        at the top of the stick, as its install guide says). Nothing on the stick is deleted."""
        self.save_cfg(data)
        usb = self.x360_usb_root(confirmed=str(data.get("usb_confirmed") or ""))
        try:
            self._softmod_write(usb)
        finally:
            usb_safety.end_writes(usb)

    def _softmod_write(self, usb: Path) -> None:
        z = self.peer_pressure_zip("SoftmodInstaller.zip")
        root = usb.resolve()
        count = 0
        with zipfile.ZipFile(z) as zf:
            for info in zf.infolist():
                parts = Path(info.filename.replace("\\", "/")).parts
                if not parts or parts[0] not in ("BadUpdatePayload", "Content") or ".." in parts \
                        or Path(info.filename).is_absolute():
                    continue
                dest = (usb.joinpath(*parts)).resolve()
                if root not in dest.parents:
                    continue
                if info.is_dir():
                    usb_safety.safe_mkdir(usb, "/".join(parts))
                    continue
                usb_safety.safe_write_bytes(usb, "/".join(parts), zf.read(info))
                count += 1
        self.log(f"[OK] Put the Peer Pressure installer on the USB stick ({count} files in BadUpdatePayload and "
                 "Content).")
        demo = usb.joinpath(*RBB_TITLE_DIR)
        others = [d for d in demo.iterdir() if d.is_dir() and d.name != "00000001"] if demo.is_dir() else []
        if not others:
            self.log("[WARN] The Rock Band Blitz demo isn't on the stick yet. Copy the 'Content' folder from the "
                     "demo onto the top of the stick too (merge the folders), as the README's 360 guide shows.")
        self.log("Next: follow 'Xbox 360: first time only' in the README, from step D.6 (the demo) or step E.")

    # ------------------------------------------------------------------ Bad Update stick (Linux and Windows)
    # [console-oracles] 2026-12-08, owner: "make a linux builder too" (BadBuilder's releases are Windows programs).
    # Does the README's "Bad Update, step 2" from the user's own downloads in x360/badupdate/, on any system. It never
    # formats or erases anything: the stick is formatted on the 360 (step 2.1), and files are only added or replaced.

    def _bu_sources(self) -> list[tuple[str, list[tuple[str, object]]]]:
        """Every download in x360/badupdate/ as (name, [(path inside, reader)]): .zip, .tar(.gz) or an unzipped folder.
        A reader is a function returning the file's bytes. Paths use '/', never absolute, never '..'."""
        out = []
        if not BADUPDATE_DIR.is_dir():
            return out
        for item in sorted(BADUPDATE_DIR.iterdir()):
            files: list[tuple[str, object]] = []
            low = item.name.lower()
            try:
                if item.is_dir():
                    for f in sorted(item.rglob("*")):
                        if f.is_file() and not f.is_symlink():
                            files.append((f.relative_to(item).as_posix(), (lambda p=f: p.read_bytes())))
                elif low.endswith(".zip"):
                    zf = zipfile.ZipFile(item)
                    for info in zf.infolist():
                        if not info.is_dir():
                            files.append((info.filename.replace("\\", "/"), (lambda z=zf, i=info: z.read(i))))
                elif low.endswith((".tar", ".tar.gz", ".tgz")):
                    tf = tarfile.open(item)
                    for m in tf.getmembers():
                        if m.isfile():
                            files.append((m.name, (lambda t=tf, mm=m: t.extractfile(mm).read())))
                else:
                    continue
            except (zipfile.BadZipFile, tarfile.TarError, OSError) as e:
                raise ValueError(f"x360/badupdate/{item.name} can't be opened ({e}). Download it again.")
            safe = [(p.lstrip("./"), r) for p, r in files
                    if p and not p.startswith("/") and ".." not in Path(p).parts and ":" not in p]
            out.append((item.name, safe))
        return out

    def action_x360_badupdate_usb(self, data: dict):
        """Make the Bad Update stick from the user's own downloads (README "Bad Update", step 2), on any system."""
        self.save_cfg(data)
        confirmed = str(data.get("usb_confirmed") or "")
        usb = self.x360_usb_root(require_fat32=True, confirmed=confirmed)
        is_e = str(self.cfg.get("x360_is_e", "")).strip() in ("1", "true", "yes")

        def work():
            try:
                usb_safety.build_badupdate_stick(usb, BADUPDATE_DIR, is_360_e=is_e, work_dir=WORK_DIR, log=self.log,
                                                 confirmed_identity=confirmed)
            finally:
                usb_safety.end_writes(usb)

        self.run_bg(work)

    def action_x360_test(self, data: dict):
        port, key, ip = self.validate_x360(data)
        base = self.oracle_base("x360", ip, str(port))
        tests = [
            ("GET", "/api/status", None),
            ("GET", "/ops", None),
            ("POST", "/exec", {"op": "fadd", "fa": "1.5", "fb": "2.25"}),
            ("POST", "/exec", {"op": "vaddfp", "va": "3F8000003F8000003F8000003F800000", "vb": "40000000400000004000000040000000"}),
            ("POST", "/exec", {"op": "vmaddfp128", "vd": "3F8000003F8000003F8000003F800000",
                               "va": "40000000404000004080000040A00000", "vb": "41200000412000004120000041200000"}),
            ("POST", "/exec", {"op": "vmsum4fp128", "va": "3F800000400000004040000040800000",
                               "vb": "3F8000003F8000003F8000003F800000"}),
            ("POST", "/exec", {"op": "vrlimi128", "imm": [8, 0], "vd": "00000000000000000000000000000000",
                               "vb": "11111111222222223333333344444444"}),
        ]

        def task():
            for method, path, payload in tests:
                url = f"{base}{path}"
                self.log(f"{method} {url}" + (f" -> {payload}" if payload else ""))
                headers = {"X-API-Key": key}
                body = None
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                    body = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                try:
                    with lan_urlopen(req, timeout=5) as resp:
                        self.log(f"  [{resp.status}] {resp.read().decode('utf-8')}")
                except urllib.error.HTTPError as e:
                    self.log(f"  [HTTP {e.code}] {e.read().decode('utf-8', errors='replace')}")
                except OSError as e:
                    self.log(f"  [unreachable] {e}")
                    return

        self.run_bg(task)

    def console_ident(self, which: str) -> tuple[str, str, str]:
        """The address, port and key the builder would use for a console."""
        with self.lock:
            c = dict(self.cfg)
        if which == "ps3":
            return c.get("ps3_ip", ""), c.get("port", ""), c.get("api_key", "")
        return c.get("x360_ip", ""), c.get("x360_port", ""), c.get("x360_key", "")

    def oracle_base(self, which: str, ip: str, port: str) -> str:
        """Where the builder reaches a console's oracle: its address, or the USB link bridge on this PC."""
        with self.lock:
            link = self.cfg.get(f"{which}_link", "").strip()
        if not link:
            return f"http://{ip.strip()}:{port.strip()}"
        if link == BT_LINK and which == "ps3":
            return f"http://127.0.0.1:{BT_PORT}"
        if not (BT_ADDR_RE.fullmatch(link) or
                re.fullmatch(r"/dev/(tty[A-Za-z0-9_.-]+|serial/by-(id|path)/[A-Za-z0-9_.:+-]+)", link)):
            raise ValueError(f"USB link must be a serial port like /dev/ttyUSB0, or the Bluetooth adapter address "
                             f"shown on the TV like 00:1A:7D:DA:71:13 (got {link!r}).")
        with self.bridge_lock:
            return self._bridge_url(which, link)

    def _bridge_url(self, which: str, link: str) -> str:
        b = self.bridges.get(which)
        if b is not None and b.serial == link and not b.link.dead:
            return f"http://127.0.0.1:{b.port}"
        if b is not None:
            b.close()
            self.bridges.pop(which, None)
        for other, ob in self.bridges.items():
            if other != which and ob.serial == link:
                raise ValueError(f"{link} is already the USB link for {other}; each console needs its own cable.")
        tools = str(CODE_DIR / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import usb_bridge  # noqa: E402  (tools/usb_bridge.py)
        last = None
        for p in range(LINK_PORT_BASE, LINK_PORT_BASE + 20):
            try:
                self.bridges[which] = usb_bridge.Bridge(link, p)
                kind = "Bluetooth adapter link" if BT_ADDR_RE.fullmatch(link) else "USB link"
                self.log(f"{kind} for {which}: {link} <-> http://127.0.0.1:{p} (this PC only)")
                return f"http://127.0.0.1:{p}"
            except PermissionError:
                raise ValueError(f"{link}: permission denied. Add yourself to the 'dialout' group "
                                 "(sudo usermod -aG dialout $USER) and log in again.")
            except FileNotFoundError:
                raise ValueError(f"{link} doesn't exist. Plug in the PC end of the USB link cable "
                                 "(ls /dev/ttyUSB* shows it).")
            except usb_bridge.PortInUse as e:
                last = e  # try the next port
            except OSError as e:
                raise ValueError(f"USB link: {e}")
        raise ValueError(f"Could not start the USB link bridge (no free port near {LINK_PORT_BASE}): {last}")

    @staticmethod
    def bt_command() -> str:
        """How to start the Bluetooth link (it needs root for the keyboard ports, so the user runs it)."""
        return f"sudo -E PS3_API_KEY=<key> {ENV_BIN / 'python'} {CODE_DIR / 'tools' / 'bt_bridge.py'}"

    def ensure_bt_deps(self):
        """Install dbus-next (the Bluetooth link's only extra library) into the portable runtime."""
        def task():
            env = isolated_env()
            if subprocess.run([str(ENV_BIN / "python"), "-c", "import dbus_next"], env=env,
                              capture_output=True).returncode == 0:
                return
            self.log("Installing dbus-next into .runtime for the Bluetooth link ...")
            self._run_logged([str(ENV_BIN / "python"), "-m", "pip", "install", "--no-user", "-q", "dbus-next==0.2.3"],
                             WORK_DIR, env, "pip install dbus-next")
            self.log("[OK] Bluetooth link library ready.")

        self.run_bg(task)

    @staticmethod
    def serial_ports() -> list[str]:
        """USB serial adapters plugged into this PC (stable names first), for the cable choice."""
        by_id = Path("/dev/serial/by-id")
        found = sorted(str(p) for p in by_id.iterdir()) if by_id.is_dir() else []
        found += sorted(str(p) for p in Path("/dev").glob("ttyUSB*")) + sorted(str(p) for p in Path("/dev").glob("ttyACM*"))
        return [p for p in found if re.fullmatch(r"/dev/(tty[A-Za-z0-9_.-]+|serial/by-id/[A-Za-z0-9_.:+-]+)", p)]

    @staticmethod
    def local_subnets() -> list[ipaddress.IPv4Network]:
        """This PC's own private networks, at most a /24 around each address (never the internet).

        Container and virtual-machine bridges and VPN tunnels are left out: no console sits there, and a VPN's
        private addresses can belong to someone else's network."""
        addrs: set[str] = set()
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=3).stdout
            for iface, addr in re.findall(r"^\d+:\s+(\S+)\s+inet (\d+\.\d+\.\d+\.\d+)/\d+", out, re.M):
                if not NOT_HOME_IFACE.match(iface):
                    addrs.add(addr)
        except (OSError, subprocess.SubprocessError):
            pass
        if not addrs:  # no `ip` tool: ask the routing table which address a LAN packet would use (sends nothing)
            for net in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"):
                probe = str(next(ipaddress.IPv4Network(net).hosts()))
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                        s.connect((probe, 9))
                        addrs.add(s.getsockname()[0])
                except OSError:
                    pass
        nets = []
        for a in addrs:
            if is_lan_ipv4(a) and not ipaddress.IPv4Address(a).is_loopback:
                n = ipaddress.IPv4Network(f"{a}/24", strict=False)
                if n not in nets:
                    nets.append(n)
        return nets

    def find_consoles(self) -> dict:
        """Look for running oracles on this PC's own networks and fill in their addresses.

        Every address is first asked for the oracle's start page, which needs no key; the
        key is sent only to machines that answered as an oracle, so it never goes to other
        devices on the network."""
        with self.lock:
            c = dict(self.cfg)
        ports = sorted({p for p in (c.get("port", ""), c.get("x360_port", ""), "8080", "8081") if p.isdigit()}, key=int)
        nets = self.local_subnets()
        if not nets:
            raise ValueError("This PC isn't on a home network (no private 192.168.x / 10.x / 172.16-31.x address).")
        self.log(f"Looking for consoles on {', '.join(map(str, nets))} (ports {', '.join(ports)})…")
        hits: list[tuple[str, str]] = []
        hits_lock = threading.Lock()

        def fetch(req, limit: int) -> bytes:
            """GET, patiently and twice: an oracle answers one request at a time, so it can be busy with another
            program's request (a math feed, a sweep) for a few seconds. HTTP errors go to the caller at once."""
            last: Exception = OSError("no answer")
            for _ in range(FIND_TRIES):
                try:
                    with lan_urlopen(req, timeout=FIND_ANSWER_SECONDS) as r:
                        return r.read(limit)
                except urllib.error.HTTPError:
                    raise
                except (OSError, ValueError) as e:  # timed out, reset or refused: ask once more
                    last = e
            raise last

        def probe(ip: str):
            for port in ports:
                try:
                    with socket.create_connection((ip, int(port)), timeout=0.5):
                        pass
                except OSError:
                    continue  # nothing listening there (the usual case): checked in half a second
                try:
                    page = fetch(urllib.request.Request(f"http://{ip}:{port}/"), 65536)
                except (OSError, ValueError):
                    continue
                if b"<title>Instruction oracle</title>" in page:
                    with hits_lock:
                        hits.append((ip, port))
                    return

        hosts = [str(h) for n in nets for h in n.hosts()]
        todo = iter(hosts)
        todo_lock = threading.Lock()

        def worker():
            while True:
                with todo_lock:
                    ip = next(todo, None)
                if ip is None:
                    return
                probe(ip)

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(64, len(hosts)))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # "busy": answered as an oracle but then not in time to say which console it is (not a key problem).
        found: dict = {"ps3": None, "x360": None, "unknown": [], "busy": []}
        for ip, port in sorted(hits):
            target, busy = None, False
            for key in (c.get("api_key", ""), c.get("x360_key", "")):
                if not key:
                    continue
                req = urllib.request.Request(f"http://{ip}:{port}/api/status", headers={"X-API-Key": key})
                try:
                    target = (json.loads(fetch(req, 4096).decode("utf-8", "replace")).get("oracle") or {}).get("target")
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 429:
                        break  # locked out: don't try more keys
                except (OSError, ValueError):
                    busy = True
                    break
            which = "ps3" if target == "ps3" else "x360" if target == "x360" else None
            name = {"ps3": "PS3", "x360": "Xbox 360"}.get(which or "", "")
            if which and not found[which]:
                found[which] = (ip, port)
                self.log(f"[OK] Found the {name} oracle at {ip}:{port}")
            elif which:
                self.log(f"[NOTE] Another {name} oracle answers at {ip}:{port}; Settings keep the first one found.")
            elif busy:
                found["busy"].append((ip, port))
            else:
                found["unknown"].append((ip, port))
        if found["unknown"]:
            where = ", ".join(f"{ip}:{port}" for ip, port in found["unknown"][:4])
            self.log(f"[WARN] Oracle(s) at {where} didn't accept the keys in Settings (the key is built into "
                     "the console program and never shown: build it and install it again).")
        if found["busy"]:
            where = ", ".join(f"{ip}:{port}" for ip, port in found["busy"][:4])
            self.log(f"[WARN] Oracle(s) at {where} answered but were too busy to say which console they are "
                     "(another program is using them). Press Find again in a moment.")
        update = {}
        for which, ip_key, port_key in (("ps3", "ps3_ip", "port"), ("x360", "x360_ip", "x360_port")):
            if found[which]:
                update[ip_key], update[port_key] = found[which]
                update[f"{which}_link"] = ""
        if update:
            self.save_cfg(update)
        if not hits:
            self.log("[WARN] No console found. Check the oracle app is running (its TV screen shows its address) "
                     "and that the console and this PC are on the same network.")
        return found

    def console_status(self, which: str) -> dict:
        """Ask one console how it is: online, offline, wrong key, locked out, or running an old table."""
        ident = self.console_ident(which)
        ip, port, key = ident
        with self.lock:
            linked = bool(self.cfg.get(f"{which}_link", "").strip())
        if not linked and (not is_lan_ipv4(ip.strip()) or not port.strip().isdigit()):
            return {"state": "unset", "ident": ident}
        try:
            base = self.oracle_base(which, ip, port)
        except ValueError:
            return {"state": "offline", "ident": ident}
        req = urllib.request.Request(f"{base}/api/status", headers={"X-API-Key": key})
        try:
            with lan_urlopen(req, timeout=2) as resp:
                d = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            return {"state": {401: "wrong-key", 429: "locked"}.get(e.code, f"http-{e.code}"), "ident": ident}
        except (OSError, ValueError):
            return {"state": "offline", "ident": ident}
        target = "ps3" if which == "ps3" else "x360"
        want = ops_table.table_hash(ops_table.table(target))
        got = (d.get("oracle") or {}).get("hash")
        return {"state": "online" if got == want else "rebuild", "ident": ident, "requests": d.get("requests"),
                "model": str(d.get("model", ""))[:60]}

    def action_speedtest(self, data: dict, which: str):
        """Sweep 4 million generated cases through fadd and fmul and report cases per second."""
        self.action_selftest(data, which, speed=True)

    def action_selftest(self, data: dict, which: str, speed: bool = False):
        """Known-answer checks on one console (tools/oracle_client.py selftest)."""
        if which == "ps3":
            port, key, _, _, ip = self.validate(data, require_ip=True)
            env_name = "PS3_API_KEY"
        elif which == "x360":
            port, key, ip = self.validate_x360(data)
            env_name = "X360_API_KEY"
        else:
            raise ValueError("console must be ps3 or x360")
        py = ENV_BIN / "python"
        cmd = [str(py if py.is_file() else Path(sys.executable)), str(CODE_DIR / "tools" / "oracle_client.py"),
               "selftest", f"--{which}", self.oracle_base(which, ip, str(port))]
        if speed:
            cmd[2:3] = ["sweep"]
            cmd += ["--op", "f[am][du][dl]", "--count", str(1 << 22)]  # fadd, fmul
        env = isolated_env()
        env[env_name] = key

        def task():
            self._run_logged(cmd, WORK_DIR, env, f"oracle_client.py {cmd[2]} --{which}")

        self.run_bg(task)

    def action_compare(self, data: dict):
        """Known-answer self test on each console, then PS3 vs 360 on the shared ops."""
        self.save_cfg(data)
        with self.lock:
            c = dict(self.cfg)
        py = ENV_BIN / "python"
        cmd = [str(py if py.is_file() else Path(sys.executable)), str(CODE_DIR / "tools" / "oracle_client.py"), "compare-all",
               "--ps3", self.oracle_base("ps3", c["ps3_ip"], c["port"]),
               "--x360", self.oracle_base("x360", c["x360_ip"], c["x360_port"]),
               "--cases", "64"]
        env = isolated_env()
        env["PS3_API_KEY"] = c["api_key"]   # environment, not the command line: other users can't read it
        env["X360_API_KEY"] = c["x360_key"]

        def task():
            self._run_logged(cmd, WORK_DIR, env, "oracle_client.py compare-all")

        self.run_bg(task)

    def action_clean(self):
        for target in (
            BUILD_DIR,
            LOCAL_STATE / "tmp",
            WORK_DIR / "ps3-math-node.elf",
            WORK_DIR / "ps3-math-node.self",
            WORK_DIR / "ps3-math-node.fake.self",
            WORK_DIR / "ps3-math-node.pkg",
            WORK_DIR / "ps3-math-node.gnpdrm.pkg",
            X360_DIR / "build",
            X360_DIR / "xenon_oracle.elf",
            X360_DIR / "xenon_oracle.elf32",
            X360_DIR / "xenon_oracle.elf.map",
        ):
            if target.is_dir():
                shutil.rmtree(target)
            elif target.is_file():
                target.unlink()
        ensure_local_state_dirs()
        self.log("Cleaned build artifacts (.runtime, .ps3dev and .xenondev kept).")
