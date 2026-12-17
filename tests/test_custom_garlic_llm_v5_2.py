#!/usr/bin/env python3
"""End-to-end verification suite for Custom PS4 Garlic-LLM v5.2 toolchain & LAN bridge."""
from __future__ import annotations

import ftplib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import sys
_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_ROOT / 'tools'), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import apply_garlic_custom_fork as patcher
import port_ps4_model as porter
import ps4_lan_bridge_server as bridge


def _make_mock_garlic_llm_repo(root: Path) -> None:
    """Create a realistic 12-file mock tree matching upstream garlic-llm-main v1.22 anchors."""
    (root / "chat" / "assets").mkdir(parents=True)
    (root / "pc").mkdir(parents=True)

    (root / "build_chat.py").write_text(
        'import os, shutil, sys\n'
        'B27 = "--27b" in sys.argv\n'
        'DUAL = "--dual" in sys.argv\n'
        'if B27:\n'
        '    TITLE, VERSION, TITLE_ID, SUFFIX = "Garlic LLM 27B", "1.22", "PSAI00027", "27"\n'
        'else:\n'
        '    TITLE, VERSION, TITLE_ID, SUFFIX = ("Garlic LLM" if DUAL else "Garlic LLM 9B"), "1.22", "PSAI00001", "01"\n'
        '    REMOTE = "/data/pkg/Garlic-LLM.pkg"\n'
        'CONTENT_ID = f"IV0000-{TITLE_ID}_00-PS4LOCALAICHAT{SUFFIX}"\n'
        'def compile_all():\n'
        '    for src in []:\n'
        '        if flex:\n'
        '            model.append(f"-DGARLIC_FLEX_MIB={flex}")\n'
        'def main():\n'
        '    if FULL:\n'
        '        (PKGDIR / "models").mkdir()\n'
        '        for name in FULL_MODELS:  # hard links: no second copy on the disk\n'
        '            os.link(ROOT / "models" / name, PKGDIR / "models" / name)\n'
        '    if FULL:\n'
        '        pad_body(PKGDIR / "sce_sys")\n'
        '    if FULL:\n'
        '        files += [f"models/{name}" for name in FULL_MODELS]\n',
        encoding="utf-8",
    )

    (root / "chat" / "models.h").write_text(
        '#pragma once\n'
        '#define MODELS_DIR "/data/garlic/models"\n'
        '#ifdef GARLIC_27B // (each app its own: the 9B\'s folders are not the 27B\'s)\n'
        '#define MODEL_LAST_FILE "/data/garlic_model_27b.txt"\n'
        '#else\n'
        '#define MODEL_LAST_FILE "/data/garlic_model.txt" // the folder chosen last; empty or missing: the built-in model\n'
        '#endif\n',
        encoding="utf-8",
    )

    (root / "chat" / "audio_out.c").write_text(
        '#include "audio_out.h"\n'
        '#define RING (1 << 19)\n'
        'static float ring[RING];\n'
        'static void* play_main(void* arg) {\n'
        '  for (;;) {\n'
        '    for (int i = 0; i < CHUNK; i++) w[2 * TAPS - 1 + i] = i < n ? ring[(rd + i) & (RING - 1)] : 0.0f;\n'
        '  }\n'
        '}\n'
        'int aout_init(int32_t user_id) {\n'
        '  if (port >= 0) return 0;\n'
        '  return 0;\n'
        '}\n'
        'void aout_push(const float* pcm, int n) {\n'
        '  int64_t w0 = wr;\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "chat" / "conv_disk.h").write_text(
        '#ifndef GARLIC_CONV_DISK_H\n'
        '#define CONV_FORMAT 1\n'
        '#define CONV_SLOTS_MAX 4\n'
        '#endif\n',
        encoding="utf-8",
    )

    (root / "chat" / "engine.c").write_text(
        '#include "engine.h"\n'
        '#define ROW_CACHE 4096 // embedding rows kept in memory (power of two)\n'
        'int eng_neo_off;\n'
        'static void begin(Engine* e) {\n'
        '  uint32_t all[2] = {0xFFFFFFFF, 0xFFFFFFFF}, none[2] = {0, 0};\n'
        '  set_sh(e, SH_STATIC_THREAD_MGMT_SE0, 2, all);\n'
        '  // (a PS4 Pro in Neo mode: shader engines 2 and 3 as well, or, the Pro mode off in Settings, none of their units)\n'
        '  if (e->neo_hw) set_sh(e, SH_STATIC_THREAD_MGMT_SE2, 2, e->neo ? all : none);\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "chat" / "api.h").write_text(
        '#ifndef CHAT_API_H\n'
        'void api_set_ui(const char* json);\n\n'
        '#endif\n',
        encoding="utf-8",
    )

    (root / "chat" / "api.c").write_text(
        '#include "api.h"\n'
        '#include <unistd.h>\n'
        '#define API_KEY_FILE "/data/garlic_api_key.txt" // optional: if it holds a key, requests need "Authorization: Bearer <key>"\n'
        '#ifdef GARLIC_LEAN // their bodies together, past the first (the 27B: ~10 MiB of system RAM in all)\n'
        '#define API_QUEUE_BYTES (2u << 20)\n'
        '#else\n'
        '#define API_QUEUE_BYTES (8u << 20)\n'
        '#endif\n'
        'int api_set_key(const char* k) {\n'
        '  FILE* f = fopen(API_KEY_FILE, "wb");\n'
        '  return 0;\n'
        '}\n'
        'static int authorized(const HttpRequest* r) {\n'
        '  scePthreadMutexLock(&cfg_mu);\n'
        '  size_t k = strlen(key);\n'
        '  int ok = !k || (strncmp(r->auth, "Bearer ", 7) == 0 && strlen(r->auth + 7) == k && !memcmp(r->auth + 7, key, k));\n'
        '  scePthreadMutexUnlock(&cfg_mu);\n'
        '  return ok;\n'
        '}\n'
        'static int serve_chat(int fd, HttpRequest* req) {\n'
        '  if (wants_other(cr.model)) { // (the package with both models) the app restarts with the other one\n'
        '    return 0;\n'
        '  }\n'
        '  return 1;\n'
        '}\n'
        'static int handle(int fd) {\n'
        '  sceNetSetsockopt(fd, API_SOL_SOCKET, API_SO_NOSIGPIPE, &one, sizeof(one));\n'
        '  if (!strcmp(req.method, "GET") && (!strcmp(req.path, "/v1/models") || !strcmp(req.path, "/models"))) {\n'
        '    Sb s;\n'
        '    sb_init(&s);\n'
        '    if (other_name[0]) api_json_models_two(&s, model_name, 0, context_length, other_name);\n'
        '    else api_json_models(&s, model_name, 0, context_length);\n'
        '    reply(fd, 200, "OK", "application/json", s.p, s.n);\n'
        '    sb_free(&s);\n'
        '  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/v1/chat/completions")) {\n'
        '    return serve_chat(fd, &req);\n'
        '  }\n'
        '  return 0;\n'
        '}\n'
        'static void* api_main(void* arg) {\n'
        '  for (;;) {\n'
        '    if (fd >= 0 && !(on && handle(fd))) sceNetSocketClose(fd);\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "chat" / "main.c").write_text(
        '#include <unistd.h>\n'
        '#if defined(GARLIC_4B)\n'
        '#define LOG_NAME "/data/ps4ai_log_4b"\n'
        '#elif defined(GARLIC_27B)\n'
        '#define LOG_NAME "/data/ps4ai_log_27b"\n'
        '#else\n'
        '#define LOG_NAME "/data/ps4ai_log"\n'
        '#endif\n'
        '#define DUAL_FILE "/data/garlic_dual.txt" // "9b" or "27b"; missing: the list at the first start\n'
        '#define DUAL_API_FILE "/data/garlic_dual_api.txt" // the API was on at the switch: on again after it (then deleted)\n'
        'static void show_error(const char* what) {\n'
        '  for (;;) {\n'
        '#ifndef GARLIC_4B\n'
        '    uint32_t b = read_buttons(), pressed = b & ~prev;\n'
        '    prev = b;\n'
        '    if (dual && (pressed & ORBIS_PAD_BUTTON_CROSS)) {\n'
        '      ui_error_other = 0;\n'
        '      loading((void*)tr(S_DUAL_SWITCHING), 0.0f, NULL);\n'
        '      dual_exec(other); // (returns only if it did not start)\n'
        '      dual_set(other);\n'
        '      ui_error_other = 1;\n'
        '    }\n'
        '#endif\n'
        '    draw_error(what);\n'
        '    present();\n'
        '  }\n'
        '}\n'
        'static int16_t rec_buf[REC_RATE * REC_MAX_S];\n'
        'static int mic_open(void) {\n'
        '  if (mic >= 0) return 0;\n'
        '  return 0;\n'
        '}\n'
        'static int voice_to_text(uint32_t button, DrawUnder under, char* text, int max) {\n'
        '  return 0;\n'
        '}\n'
        'static void voice_mode(void) {\n'
        '  in_voice_mode = 1;\n'
        '}\n'
        'static void push_to_talk(void) {\n'
        '  static char text[2048];\n'
        '}\n'
        '#define API_FILE "/data/garlic_api.txt" // "1": the API is on when the app starts (Settings; until 1.20, L3 wrote it)\n'
        'static void model_choose(void) {\n'
        '  static char names[MODELS_MAX + 1][MODEL_NAME_MAX], notes[MODELS_MAX + 1][MODEL_NAME_MAX + 24];\n'
        '  int n = models_scan(MODELS_DIR, weights, names + 1, MODELS_MAX);\n'
        '  if (n <= 0) return; // no other model: the app starts as always\n'
        '  uint32_t prev = read_buttons(); // (a button still down from the home screen is not a choice)\n'
        '  for (;;) {\n'
        '    uint32_t pressed = newly_pressed(&prev);\n'
        '    if ((pressed & ORBIS_PAD_BUTTON_UP) && sel > 0) sel--;\n'
        '    if ((pressed & ORBIS_PAD_BUTTON_DOWN) && sel < n - 1) sel++;\n'
        '    if (pressed & ORBIS_PAD_BUTTON_CROSS) break;\n'
        '    draw_models(name_p, note_p, n, sel);\n'
        '    present();\n'
        '  }\n'
        '  snprintf(model_dir, sizeof(model_dir), "%s/%s", MODELS_DIR, names[sel]);\n'
        '}\n'
        '#else\n'
        'static void dual_menu(void) {}\n'
        '#endif\n'
        'int main(void) {\n'
        '  __libc.threads_minus_1 = 1;\n'
        '  api_set_model(MODEL_SHOWN);\n'
        '  api_set_context((int)eng.max_seq); // (GET /v1/models reports it, so clients size their prompts)\n'
        '  for (;;) {\n'
        '    api_console_busy(generating); // (for GET /health; the modes below that keep the model say so before)\n'
        '    if (dual && !generating && !in_voice_mode && api_switch_wanted()) dual_switch_api();\n'
        '    if (0) {\n'
        '    } else if (pressed & ORBIS_PAD_BUTTON_SQUARE) {\n'
        '      api_console_busy(1);\n'
        '      push_to_talk();\n'
        '      prev = read_buttons();\n'
        '    }\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "chat" / "settings.inc").write_text(
        'static void settings_menu(void) {\n'
        '  if (dual) // (the package with both models: which one runs; the app restarts with the other)\n'
        '    rows[n++] = (SetRow){tr(S_DUAL_ROW), tr(S_DUAL_ROW_DESC), DUAL_SELF_NAME, SR_CHOICE, 0};\n'
        '  if (dual) k--; // (the model\'s row came first: -1)\n'
        '  if (k < 0) dual_menu();\n'
        '}\n',
        encoding="utf-8",
    )

    (root / "chat" / "assets" / "chat.html").write_text(
        '<style>body{background:#000}</style>\n'
        '<header>\n'
        '<button type="button" class="btn" id="new"><svg class="i" aria-hidden="true"><use href="#i-plus"/></svg><span data-t="new"></span></button>\n'
        '</header>\n'
        '<script>if(UIKEY&&!KEY)askKey(false);else loadModels();</script>\n',
        encoding="utf-8",
    )

    (root / "pc" / "export_kernels_27b.py").write_text(
        'if blocks == "4":\n'
        '    export_chat.CLANG = export_chat.CLANG + ["-DTQ_BLOCKS=4"]\n',
        encoding="utf-8",
    )

    (root / "pc" / "upload_model.py").write_text(
        'MODELS_DIR = "/data/garlic/models" # chat/models.h\n',
        encoding="utf-8",
    )


def _make_fake_pmq5_model(folder: Path, weights_name: str = "qwen3.5-9b-q4s.bin", *, with_mtp: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    # Build minimal valid PMQ5 model.idx: 224-byte header + 2 records (embed fmt=4 + ids fmt=7)
    hdr = bytearray(224)
    hdr[0:4] = b"PMQ5"
    path_bytes = f"/data/{weights_name}".encode("utf-8")
    hdr[52 : 52 + len(path_bytes)] = path_bytes
    struct.pack_into("<QI", hdr, 180, 64, 2)  # gpu_size=64, n_tensors=2
    struct.pack_into("<I", hdr, 220, 4)  # flags bit 2 = ids record present
    # Rec 0: embed rows (off=0, size=64, rows=16, cols=4, scales=0, fmt=4)
    rec0 = struct.pack("<QQIIQI", 0, 64, 16, 4, 0, 4)
    # Rec 1: ids table (off=64, size=16, rows=4, cols=1, scales=0, fmt=7)
    rec1 = struct.pack("<QQIIQI", 64, 16, 4, 1, 0, 7)
    idx_bytes = bytes(hdr) + rec0 + rec1
    (folder / "model.idx").write_bytes(idx_bytes)

    weights = bytearray(80)
    struct.pack_into("<4I", weights, 64, 0, 1, 2, 15)  # all < vocab_bound 16
    (folder / weights_name).write_bytes(bytes(weights))

    if with_mtp:
        mtp = bytearray(156)
        mtp[0:4] = b"PMTP"
        mp = b"/data/qwen3.5-9b-mtp.bin"
        mtp[8 : 8 + len(mp)] = mp
        struct.pack_into("<QQI", mtp, 136, 32, 16, 1)  # total = 48 bytes
        (folder / "mtp.idx").write_bytes(bytes(mtp))
        (folder / "qwen3.5-9b-mtp.bin").write_bytes(b"\xAB" * 48)
    return folder


class _MockFtp:
    def __init__(self, *, reported_size_override: int | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.pasv = False
        self.reported_size_override = reported_size_override

    def __enter__(self) -> "_MockFtp":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def connect(self, host: str, port: int, timeout: float = 30.0) -> None:
        self.host, self.port = host, port

    def login(self, user: str = "anonymous", password: str = "") -> None:
        self.user = user

    def set_pasv(self, val: bool) -> None:
        self.pasv = bool(val)

    def mkd(self, path: str) -> None:
        return None

    def storbinary(self, cmd: str, fp: object, blocksize: int = 8192, callback: object = None) -> None:
        target = cmd.split(" ", 1)[1]
        buf = bytearray()
        while True:
            chunk = fp.read(blocksize)  # type: ignore[attr-defined]
            if not chunk:
                break
            buf.extend(chunk)
            if callable(callback):
                callback(chunk)
        self.files[target] = bytes(buf)

    def retrlines(self, cmd: str, cb: object) -> None:
        target = cmd.split(" ", 1)[1]
        sz = self.reported_size_override if self.reported_size_override is not None else len(self.files[target])
        cb(f"-rw-r--r-- 1 root wheel {sz} Dec 14 00:00 {Path(target).name}")  # type: ignore[operator]

    def delete(self, path: str) -> None:
        if path in self.files:
            del self.files[path]
        else:
            raise ftplib.error_perm("550 Not found")

    def rename(self, src: str, dst: str) -> None:
        self.files[dst] = self.files.pop(src)


class TestCustomGarlicLlmV52(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {k: os.environ.get(k) for k in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF")}
        for k in self._old_env:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_patcher_dry_run_execute_and_idempotent_all_12_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "garlic-llm-main"
            _make_mock_garlic_llm_repo(repo)

            dry = patcher.patch_garlic_llm_repo(repo, dry_run=True)
            self.assertTrue(dry["ok"], dry)
            self.assertEqual(len(dry["results"]), 12)
            for item in dry["results"]:
                self.assertEqual(item["status"], "would_patch", item)

            ex = patcher.patch_garlic_llm_repo(repo, dry_run=False)
            self.assertTrue(ex["ok"], ex)
            for item in ex["results"]:
                self.assertEqual(item["status"], "patched", item)

            # Verify critical v5.2 fixes landed cleanly
            bc = (repo / "build_chat.py").read_text(encoding="utf-8")
            self.assertIn("THIN_SHELL", bc)
            self.assertIn('if (FULL and not THIN_SHELL) or EMBED_MODELS:\n        pad_body(PKGDIR / "sce_sys")', bc)
            self.assertIn("models_manifest.json", bc)
            self.assertIn("PSAI00029", bc)

            ao = (repo / "chat" / "audio_out.c").read_text(encoding="utf-8")
            self.assertIn("static float* ring;", ao)
            self.assertIn("calloc(RING, sizeof(float))", ao)

            cd = (repo / "chat" / "conv_disk.h").read_text(encoding="utf-8")
            self.assertIn("#define CONV_SLOTS_MAX 8", cd)

            eng = (repo / "chat" / "engine.c").read_text(encoding="utf-8")
            self.assertIn("#define ROW_CACHE 8192", eng)
            self.assertIn("int eng_cu_profile;", eng)

            api_c = (repo / "chat" / "api.c").read_text(encoding="utf-8")
            self.assertIn("API_TCP_NODELAY", api_c)
            self.assertIn("/garlic/cu-profile", api_c)
            self.assertIn("neo_hw", api_c)

            # Idempotency: third run must report already_patched on every file
            again = patcher.patch_garlic_llm_repo(repo, dry_run=True)
            self.assertTrue(again["ok"], again)
            for item in again["results"]:
                self.assertEqual(item["status"], "already_patched", item)

    def test_port_ps4_model_validation_budget_and_64bit_ftp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mdir = _make_fake_pmq5_model(root / "qwopus-9b-coder-flash-v2", with_mtp=True)
            res = porter.validate_ps4_model_folder(mdir)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["engine"], "9b")
            self.assertEqual(res["mtp_status"], "custom_valid")

            # Corrupt weights size -> rejected immediately
            (mdir / "qwen3.5-9b-q4s.bin").write_bytes(b"\x00" * 40)
            bad = porter.validate_ps4_model_folder(mdir)
            self.assertFalse(bad["ok"])
            self.assertIn("bytes", bad["error"])

            # Restore valid weights and test 150 GiB budget (Option A vs Option B)
            _make_fake_pmq5_model(mdir, with_mtp=True)
            opt_a = porter.plan_ps4_storage_budget(
                ["garlic-decomp-lifter-9b", "qwopus-9b-coder-flash-v2", "bonsai-27b-uncensored"],
                free_gib=150.0,
                thin_shell=False,
            )
            self.assertTrue(opt_a["ok"], opt_a)
            self.assertAlmostEqual(opt_a["pkg_gib"], 26.78, places=2)
            self.assertGreaterEqual(opt_a["extra_9b_models_capacity"], 23)

            opt_b = porter.plan_ps4_storage_budget(
                [],
                ["garlic-decomp-lifter-9b", "qwopus-9b-coder-flash-v2", "bonsai-27b-uncensored"],
                free_gib=150.0,
                thin_shell=True,
            )
            self.assertTrue(opt_b["ok"], opt_b)
            self.assertEqual(opt_b["pkg_gib"], 0.65)
            self.assertGreater(opt_b["remaining_free_gib"], 130.0)

            # Test 1-stream FTP upload with 64-bit LIST verification + passive mode
            mock_ftp = _MockFtp()
            up = porter.upload_model_folder_ftp(
                mdir, "192.168.1.20", custom_fork=True, dry_run=False, ftp_factory=lambda: mock_ftp
            )
            self.assertTrue(up["ok"], up)
            self.assertTrue(mock_ftp.pasv)
            self.assertIn("/data/garlic_custom/models/qwopus-9b-coder-flash-v2/qwen3.5-9b-q4s.bin", mock_ftp.files)

            # Reject public IP
            pub = porter.upload_model_folder_ftp(mdir, "8.8.8.8", dry_run=True)
            self.assertFalse(pub["ok"])

            # Dual killswitch fail-closed
            os.environ["GARLIC_SUITE_OFF"] = "1"
            ks = porter.upload_model_folder_ftp(mdir, "192.168.1.20", dry_run=True)
            self.assertFalse(ks["ok"])
            self.assertIn("Killswitch", ks["error"])

    def test_lan_bridge_oracle_parity_zim_and_range_resume(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            models_root = root / "models"
            _make_fake_pmq5_model(models_root / "test-9b", with_mtp=False)

            exec_calls: list[tuple[str, dict]] = []

            def fake_exec(tgt: bridge.OracleTarget, payload: dict) -> dict:
                exec_calls.append((tgt.target_id, payload))
                return {"ok": True, "rd": "0x00000000", "xer": "0x20000000"}

            def fake_zim(topic: str, lang: str) -> dict:
                return {
                    "title": topic,
                    "excerpt": f"Looked up from /home/user/zims/wiki.zim: {topic} uses 32-bit carry on Xenon.",
                }

            state = bridge.Ps4LanBridgeState(
                models_dir=models_root,
                bridge_token="test-token-123456",
                oracles={
                    "x360": bridge.OracleTarget("x360", "PPC32_Xenon", "http://192.168.1.60:8080", "X360_API_KEY", True, False),
                    "ps3": bridge.OracleTarget("ps3", "Cell_PPU64", "http://192.168.1.50:8080", "PS3_API_KEY", True, True),
                    "pc": bridge.OracleTarget("pc", "x86_64", "http://127.0.0.1:8083", "PC_API_KEY", True, True),
                },
                oracle_executor=fake_exec,
                zim_lookup_fn=fake_zim,
            )
            srv = bridge.create_bridge_server(state, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                hdrs = {"Authorization": "Bearer test-token-123456", "Content-Type": "application/json"}

                # 1. Unauthenticated /health works
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{base}/health", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read())["keys_host_only"])

                # 2. Missing auth rejected with 401
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{base}/oracle/targets", timeout=5)
                self.assertEqual(ctx.exception.code, 401)
                ctx.exception.close()

                # 3. /oracle/targets leaks ZERO URLs or API keys
                req = urllib.request.Request(f"{base}/oracle/targets", headers=hdrs)
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    raw = r.read().decode("utf-8")
                    self.assertNotIn("192.168.1.60", raw)
                    self.assertNotIn("X360_API_KEY", raw)
                    data = json.loads(raw)
                    self.assertEqual(len(data["targets"]), 3)

                # 4. 32-bit carry op `addc` with x360 offline MUST NOT substitute PS3 -> Not assessed!
                body = json.dumps({"op": "addc", "ra": "0xFFFFFFFF", "rb": "1"}).encode("utf-8")
                req = urllib.request.Request(f"{base}/oracle/exec", data=body, headers=hdrs, method="POST")
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    res = json.loads(r.read())
                    self.assertEqual(res["status"], "Not assessed")
                    self.assertEqual(res["target"], "x360")
                    self.assertTrue(res["raw_math_passthrough"])
                    self.assertEqual(len(exec_calls), 0)

                # 5. Non-mode-sensitive float op `fmadds` on online PS3 executes cleanly
                body = json.dumps({"op": "fmadds", "on": "ps3", "fa": "1.5", "fc": "2.0", "fb": "0.25"}).encode("utf-8")
                req = urllib.request.Request(f"{base}/oracle/exec", data=body, headers=hdrs, method="POST")
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    res = json.loads(r.read())
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["target"], "ps3")
                    self.assertEqual(len(exec_calls), 1)

                # 6. /zim/lookup scrubs host paths and enforces <= 900 char cap
                body = json.dumps({"topic": "Xenon", "lang": "en"}).encode("utf-8")
                req = urllib.request.Request(f"{base}/zim/lookup", data=body, headers=hdrs, method="POST")
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    zres = json.loads(r.read())
                    self.assertTrue(zres["found"])
                    self.assertNotIn("/home/user", zres["excerpt"])
                    self.assertLessEqual(len(zres["excerpt"]), bridge.MAX_ZIM_EXCERPT_CHARS)

                # 7. Resumable HTTP Range model download (206 Partial Content)
                rhdrs = dict(hdrs, Range="bytes=0-15")
                req = urllib.request.Request(f"{base}/models/test-9b/qwen3.5-9b-q4s.bin", headers=rhdrs)
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    self.assertEqual(r.status, 206)
                    self.assertEqual(r.headers.get("Content-Range"), "bytes 0-15/80")
                    self.assertEqual(len(r.read()), 16)

                # 8. Dual Master Killswitch blocks with 503
                os.environ["GARLIC_SUITE_OFF"] = "1"
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{base}/health", timeout=5)
                self.assertEqual(ctx2.exception.code, 503)
                ctx2.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()


    def test_custom_pkg_studio_full_pipeline_option_a_and_option_b(self) -> None:
        import tools.ps4_custom_pkg_studio as studio

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "garlic-llm-main"
            _make_mock_garlic_llm_repo(repo)
            m1 = _make_fake_pmq5_model(root / "staged" / "qwopus-9b-coder-flash-v2", with_mtp=True)
            m2 = _make_fake_pmq5_model(root / "staged" / "garlic-decomp-lifter-9b", with_mtp=True)

            # 1. Dry-run Option A (Multi-Model Embedded PKG on 150 GiB PS4)
            pipe = studio.Ps4CustomPkgPipeline()
            cfg_dry = studio.CustomPkgBuildConfig(
                repo_dir=str(repo),
                ps4_revision="pro_71xx_72xx",
                ps4_free_gib=150.0,
                thin_shell=False,
                embed_model_dirs=[str(m1)],
                sideload_model_dirs=[str(m2)],
                dry_run=True,
            )
            dry_res = pipe.run_pipeline(cfg_dry, skip_health_probe=True)
            self.assertTrue(dry_res["ok"], dry_res)
            self.assertEqual(dry_res["status"], "dry_run_ready")
            self.assertIn("--custom", dry_res["build_command"])
            self.assertTrue(any(a.startswith("--embed-models=") for a in dry_res["build_command"]))

            # 2. Execute full pipeline with mock build_chat.py producing a \x7fCNT PKG + mock 1-stream FTP
            def fake_build_runner(cmd, **kwargs):
                out_dir = repo / "build" / "chat"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "IV0000-GRLCCST01_00-GARLICCUSTOM0001.pkg").write_bytes(b"\x7fCNT" + b"\x00" * 124)
                class _Done:
                    returncode = 0
                    stdout = "built ok"
                    stderr = ""
                return _Done()

            mock_ftp = _MockFtp()
            cfg_exec = studio.CustomPkgBuildConfig(
                repo_dir=str(repo),
                ps4_revision="slim_20xx_22xx",
                ps4_free_gib=150.0,
                thin_shell=True,
                sideload_model_dirs=[str(m1)],
                ps4_host="192.168.1.20",
                deliver_mode="ftp",
                dry_run=False,
            )
            ex_res = pipe.run_pipeline(
                cfg_exec,
                runner=fake_build_runner,
                ftp_factory=lambda: mock_ftp,
                skip_health_probe=True,
            )
            self.assertTrue(ex_res["ok"], ex_res)
            self.assertEqual(ex_res["status"], "complete")
            self.assertIn("/data/pkg/Garlic-LLM-Custom.pkg", mock_ftp.files)
            self.assertIn("/data/garlic_custom/models/qwopus-9b-coder-flash-v2/qwen3.5-9b-q4s.bin", mock_ftp.files)

            # 3. Stock PSAI00001 overwrite attempt is hard-blocked
            cfg_bad = studio.CustomPkgBuildConfig(repo_dir=str(repo), title_id="PSAI00001", dry_run=True)
            bad_res = pipe.run_pipeline(cfg_bad, skip_health_probe=True)
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["status"], "invalid_title_id")

    def test_custom_pkg_audit_regressions_switcher_oracles_and_smb_zim(self) -> None:
        from garlic_queue import port_ps4_model as gq_porter
        from garlic_queue import ps4_custom_pkg_studio as gq_studio
        from garlic_queue import ps4_pkg_builder
        from garlic_queue import zim_lookup_hardened as zlh

        # 1. garlic_queue studio resolves tools/apply_garlic_custom_fork automatically
        self.assertIsNotNone(gq_studio.fork_patcher)

        # 2. Expanded multi-model catalog includes 9B, 27B, and 4B presets
        self.assertGreaterEqual(len(gq_porter.CURATED_PS4_PRESETS), 12)
        for slug in ("qwen35-9b-stock", "qwopus-9b-coder-flash-v2", "qwen35-9b-abliterated", "bonsai-27b-stock", "bonsai-27b-uncensored"):
            self.assertIn(slug, gq_porter.CURATED_PS4_PRESETS)

        # 3. Patcher fixes: MODEL_AUTO_FILE (no false rollback), CUSTOM_IDX_9B/27B, --custom --27b -> GRLCCST27
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "garlic-llm-main"
            _make_mock_garlic_llm_repo(repo)
            res = patcher.patch_garlic_llm_repo(repo, dry_run=False)
            self.assertTrue(res["ok"], res)
            main_c = (repo / "chat" / "main.c").read_text(encoding="utf-8")
            models_h = (repo / "chat" / "models.h").read_text(encoding="utf-8")
            build_py = (repo / "build_chat.py").read_text(encoding="utf-8")
            self.assertIn('#define MODEL_AUTO_FILE "/data/garlic_custom/model_auto.txt"', models_h)
            self.assertIn("CUSTOM_IDX_9B", main_c)
            self.assertIn("CUSTOM_IDX_27B", main_c)
            self.assertIn("model_last_set(MODEL_AUTO_FILE, clean);", main_c)
            self.assertIn('GRLCCST27', build_py)

            # 4. Oracle sync writes both oracles.json and oracle_bridge.json with LAN targets
            mock_ftp = _MockFtp()
            sync_res = ps4_pkg_builder.sync_oracles_manifest_via_ftp(
                "192.168.1.20",
                {"ps3": "http://192.168.1.50:8080", "x360": "http://192.168.1.60:8080"},
                ftp_factory=lambda: mock_ftp,
            )
            self.assertTrue(sync_res["ok"])
            self.assertIn("/data/garlic_custom/oracles.json", mock_ftp.files)
            self.assertIn("/data/garlic_custom/oracle_bridge.json", mock_ftp.files)
            bridge_doc = json.loads(mock_ftp.files["/data/garlic_custom/oracle_bridge.json"].decode("utf-8"))
            self.assertTrue(bridge_doc["keys_host_only"])
            self.assertEqual(len(bridge_doc["targets"]), 2)

            # 5. Hardened ZIM discovery resolves smb:// URIs read-only via GVFS without mounting
            fake_runtime = Path(td) / "xdg_runtime"
            gvfs_wiki = fake_runtime / "gvfs" / "smb-share:server=192.168.1.20,share=wiki_share" / "Wikipedia_"
            gvfs_wiki.mkdir(parents=True)
            fake_zim = gvfs_wiki / "wikipedia_en_all_nopic_2026-06.zim"
            fake_zim.write_bytes(b"ZIM\x04" + b"\x00" * 76)
            old_xdg = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = str(fake_runtime)
            try:
                found = zlh.discover_zims_safe(["smb://192.168.1.20/wiki_share/Wikipedia_"])
            finally:
                if old_xdg is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old_xdg
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].corpus, "wikipedia")
            self.assertEqual(found[0].date_tag, "2026-06")
            self.assertTrue(found[0].is_network)

if __name__ == "__main__":
    unittest.main()
