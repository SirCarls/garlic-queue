"""Tests for GRLCCST01 custom fork patcher, anti-softlock guards, web/in-app switchers, and module interactions."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.apply_garlic_custom_fork import patch_garlic_llm_repo
from garlic_queue import config, modules
from garlic_suite.gui.console_builder_gui import ConsoleBuilderStudioModel
from garlic_suite.gui.ps4_model_switcher_gui import Ps4ModelSwitcherGuiModel
from garlic_suite.knowledge.ps4_model_switcher import Ps4ModelSwitcher


class _FakeResp:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._data if n < 0 else self._data[:n]

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class CustomForkAndModulesTests(unittest.TestCase):
    def test_synthetic_minimal_garlic_repo_patches_and_stays_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "chat" / "assets").mkdir(parents=True)
            (repo / "pc").mkdir()
            (repo / "build_chat.py").write_text(
                'B27 = "--27b" in sys.argv\nDUAL = "--dual" in sys.argv\n'
                '    TITLE, VERSION, TITLE_ID, SUFFIX = ("Garlic LLM" if DUAL else "Garlic LLM 9B"), "1.22", "PSAI00001", "01"\n'
                '    REMOTE = "/data/pkg/Garlic-LLM.pkg"\n'
                'CONTENT_ID = f"IV0000-{TITLE_ID}_00-PS4LOCALAICHAT{SUFFIX}"\n'
                '        if flex:\n            model.append(f"-DGARLIC_FLEX_MIB={flex}")\n'
                '    if FULL:\n        (PKGDIR / "models").mkdir()\n        for name in FULL_MODELS:   # hard links: no second copy on the disk\n            os.link(ROOT / "models" / name, PKGDIR / "models" / name)\n'
                '    if FULL:\n        pad_body(PKGDIR / "sce_sys")\n'
                '    if FULL:\n        files += [f"models/{name}" for name in FULL_MODELS]\n',
                encoding="utf-8",
            )
            (repo / "chat" / "models.h").write_text(
                '#define MODELS_DIR "/data/garlic/models"\n#ifdef GARLIC_27B   // (each app its own: the 9B\'s folders are not the 27B\'s)\n'
                '#define MODEL_LAST_FILE "/data/garlic_model_27b.txt"\n#else\n'
                '#define MODEL_LAST_FILE "/data/garlic_model.txt"   // the folder chosen last; empty or missing: the built-in model\n#endif\n',
                encoding="utf-8",
            )
            (repo / "chat" / "api.h").write_text("void api_set_ui(const char* json);\n\n#endif\n", encoding="utf-8")
            (repo / "chat" / "api.c").write_text(
                '#include <unistd.h>\n#define API_KEY_FILE "/data/garlic_api_key.txt"   // optional: if it holds a key, requests need "Authorization: Bearer <key>"\n'
                '#ifdef GARLIC_LEAN                // their bodies together, past the first (the 27B: ~10 MiB of system RAM in all)\n#define API_QUEUE_BYTES (2u << 20)\n#else\n#define API_QUEUE_BYTES (8u << 20)\n#endif\n'
                'static int authorized(const HttpRequest* r) {\n    scePthreadMutexLock(&cfg_mu);\n    size_t k = strlen(key);\n'
                '    int ok = !k || (strncmp(r->auth, "Bearer ", 7) == 0 && strlen(r->auth + 7) == k && !memcmp(r->auth + 7, key, k));\n'
                '    scePthreadMutexUnlock(&cfg_mu);\n    return ok;\n}\n'
                '    FILE* f = fopen(API_KEY_FILE, "wb");\n'
                '  if (wants_other(cr.model)) { // (the package with both models) the app restarts with the other one\n    return 0;\n  }\n'
                '  sceNetSetsockopt(fd, API_SOL_SOCKET, API_SO_NOSIGPIPE, &one, sizeof(one));\n'
                '  if (!strcmp(req.method, "GET") && (!strcmp(req.path, "/v1/models") || !strcmp(req.path, "/models"))) {\n'
                '    Sb s;\n    sb_init(&s);\n'
                '    if (other_name[0]) api_json_models_two(&s, model_name, 0, context_length, other_name);\n'
                '    else api_json_models(&s, model_name, 0, context_length);\n'
                '    reply(fd, 200, "OK", "application/json", s.p, s.n);\n'
                '    sb_free(&s);\n'
                '    } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/v1/chat/completions")) {\n'
                '        if (fd >= 0 && !(on && handle(fd))) sceNetSocketClose(fd);\n',
                encoding="utf-8",
            )
            (repo / "chat" / "audio_out.c").write_text(
                '#define RING (1 << 19)\n'
                'static float ring[RING];\n'
                'static void* play_main(void* arg) {\n'
                '  for (;;) {\n'
                '    for (int i = 0; i < CHUNK; i++) w[2 * TAPS - 1 + i] = i < n ? ring[(rd + i) & (RING - 1)] : 0.0f;\n'
                '  }\n'
                '}\n'
                'int aout_init(int32_t user_id) {\n    if (port >= 0) return 0;\n}\n'
                'void aout_push(const float* pcm, int n) {\n  int64_t w0 = wr;\n}\n',
                encoding="utf-8",
            )
            (repo / "chat" / "main.c").write_text(
                '#include <unistd.h>\n'
                '#if defined(GARLIC_4B)\n#define LOG_NAME "/data/ps4ai_log_4b"\n'
                '#elif defined(GARLIC_27B)\n#define LOG_NAME "/data/ps4ai_log_27b"\n'
                '#else\n#define LOG_NAME "/data/ps4ai_log"\n#endif\n'
                '#define DUAL_FILE "/data/garlic_dual.txt"          // "9b" or "27b"; missing: the list at the first start\n'
                '#define DUAL_API_FILE "/data/garlic_dual_api.txt"  // the API was on at the switch: on again after it (then deleted)\n'
                '    for (;;) {\n#ifndef GARLIC_4B\n        uint32_t b = read_buttons(), pressed = b & ~prev;\n        prev = b;\n'
                '        if (dual && (pressed & ORBIS_PAD_BUTTON_CROSS)) {\n            ui_error_other = 0;\n'
                '            loading((void*)tr(S_DUAL_SWITCHING), 0.0f, NULL);\n            dual_exec(other);   // (returns only if it did not start)\n'
                '            dual_set(other);\n            ui_error_other = 1;\n        }\n#endif\n        draw_error(what);\n        present();\n    }\n'
                'static int16_t rec_buf[REC_RATE * REC_MAX_S];\nstatic int mic_open(void) {\n    if (mic >= 0) return 0;\n'
                'static int voice_to_text(uint32_t button, DrawUnder under, char* text, int max) {\n'
                'static void voice_mode(void) {\n    in_voice_mode = 1;\n'
                'static void push_to_talk(void) {\n    static char text[2048];\n'
                '#define API_FILE "/data/garlic_api.txt"   // "1": the API is on when the app starts (Settings; until 1.20, L3 wrote it)\n'
                'static void model_choose(void) {\n    static char names[MODELS_MAX + 1][MODEL_NAME_MAX], notes[MODELS_MAX + 1][MODEL_NAME_MAX + 24];\n'
                '    int n = models_scan(MODELS_DIR, weights, names + 1, MODELS_MAX);\n    if (n <= 0) return;   // no other model: the app starts as always\n'
                '    uint32_t prev = read_buttons();   // (a button still down from the home screen is not a choice)\n'
                '    for (;;) {\n        uint32_t pressed = newly_pressed(&prev);\n'
                '        if ((pressed & ORBIS_PAD_BUTTON_UP) && sel > 0) sel--;\n'
                '        if ((pressed & ORBIS_PAD_BUTTON_DOWN) && sel < n - 1) sel++;\n'
                '        if (pressed & ORBIS_PAD_BUTTON_CROSS) break;\n        draw_models(name_p, note_p, n, sel);\n        present();\n    }\n'
                '    snprintf(model_dir, sizeof(model_dir), "%s/%s", MODELS_DIR, names[sel]);\n'
                '#else\nstatic void dual_menu(void) {}\n#endif\n'
                'int main(void) {\n    __libc.threads_minus_1 = 1;\n'
                '    api_set_model(MODEL_SHOWN);\n    api_set_context((int)eng.max_seq);   // (GET /v1/models reports it, so clients size their prompts)\n'
                '        api_console_busy(generating);   // (for GET /health; the modes below that keep the model say so before)\n'
                '        if (dual && !generating && !in_voice_mode && api_switch_wanted()) dual_switch_api();\n'
                '        } else if (pressed & ORBIS_PAD_BUTTON_SQUARE) {\n            api_console_busy(1);\n            push_to_talk();\n            prev = read_buttons();\n',
                encoding="utf-8",
            )
            (repo / "chat" / "settings.inc").write_text(
                '        if (dual)   // (the package with both models: which one runs; the app restarts with the other)\n'
                '            rows[n++] = (SetRow){tr(S_DUAL_ROW), tr(S_DUAL_ROW_DESC), DUAL_SELF_NAME, SR_CHOICE, 0};\n'
                '        if (dual) k--;   // (the model\'s row came first: -1)\n        if (k < 0) dual_menu();\n',
                encoding="utf-8",
            )
            (repo / "chat" / "assets" / "chat.html").write_text(
                '</style></head><body><header><button type="button" class="btn" id="new"><svg class="i" aria-hidden="true"><use href="#i-plus"/></svg><span data-t="new"></span></button>\n</header>'
                '<script>if(UIKEY&&!KEY)askKey(false);else loadModels();</script></body></html>\n',
                encoding="utf-8",
            )
            (repo / "pc" / "upload_model.py").write_text('MODELS_DIR = "/data/garlic/models"   # chat/models.h\n', encoding="utf-8")

            r1 = patch_garlic_llm_repo(repo, dry_run=True)
            self.assertTrue(r1["ok"], r1)
            r2 = patch_garlic_llm_repo(repo, dry_run=False)
            self.assertTrue(r2["ok"], r2)
            r3 = patch_garlic_llm_repo(repo, dry_run=False)
            self.assertTrue(r3["ok"], r3)
            self.assertTrue(all(x["status"] in ("already_patched", "skipped_optional") for x in r3["results"]))

            api_c = (repo / "chat" / "api.c").read_text(encoding="utf-8")
            self.assertIn("/garlic/oracle/eval", api_c)
            self.assertIn("/garlic/consoles/probe", api_c)
            self.assertIn("/garlic/models", api_c)
            main_c = (repo / "chat" / "main.c").read_text(encoding="utf-8")
            self.assertIn("custom_rollback_on_boot_if_needed", main_c)
            self.assertIn("custom_model_menu", main_c)
            chat_html = (repo / "chat" / "assets" / "chat.html").read_text(encoding="utf-8")
            self.assertIn('id="csw"', chat_html)
            self.assertIn("/garlic/oracle/eval", chat_html)

            studio = ConsoleBuilderStudioModel(ROOT)
            dry_pkg = studio.build_and_ftp_custom_garlic_llm(repo, "192.168.1.20", ftp_port=2121, dry_run=True)
            self.assertTrue(dry_pkg["ok"], dry_pkg)
            self.assertIn("--custom", dry_pkg["build_cmd"])
            self.assertEqual(dry_pkg["ftp_target"], "ftp://192.168.1.20:2121/data/pkg/Garlic-LLM-Custom.pkg")

    def test_ps4_switcher_custom_oracle_and_lan_probe(self) -> None:
        seen_urls: list[str] = []

        def fake_open(req, timeout=5.0):
            seen_urls.append(req.full_url)
            if req.full_url.endswith("/garlic/models"):
                return _FakeResp({
                    "ok": True,
                    "active": "qwopus-9b-coder-flash-v2",
                    "context_length": 65536,
                    "models": [
                        {"id": "qwopus-9b-coder-flash-v2", "source": "custom", "engine": "9b", "loaded": True, "valid": True},
                        {"id": "bonsai-27b-uncensored", "source": "embedded", "engine": "27b", "loaded": False, "valid": True},
                    ],
                })
            if req.full_url.endswith("/garlic/oracle/eval"):
                return _FakeResp({"ok": True, "arch": "x86_64", "f32_value": "3.75", "u32_bits": "0x40700000"})
            if req.full_url.endswith("/garlic/consoles/probe"):
                return _FakeResp({"ok": True, "probed": True, "consoles": [{"name": "PS3", "online": True, "host": "192.168.1.50", "port": 8080}]})
            if req.full_url.endswith("/garlic/voice-killswitch"):
                return _FakeResp({"ok": True, "voice_killed": True})
            if req.full_url.endswith("/garlic/memory"):
                return _FakeResp({"ok": True, "flex_free_kib": 65536, "gpu_used_mib": 4800, "gpu_total_mib": 5022})
            return _FakeResp({"ok": True})

        sw = Ps4ModelSwitcher(opener=fake_open)
        inv = sw.list_custom_models("192.168.1.20")
        self.assertTrue(inv["ok"])
        self.assertEqual(len(inv["models"]), 2)
        orc = sw.eval_builtin_oracle("192.168.1.20", "ieee754_f32", fn="add", a=1.5, b=2.25)
        self.assertEqual(orc["u32_bits"], "0x40700000")
        pr = sw.probe_lan_consoles("192.168.1.20", targets=[{"name": "PS3", "host": "192.168.1.50", "port": 8080}])
        self.assertTrue(pr["consoles"][0]["online"])
        with self.assertRaises(ValueError):
            sw.probe_lan_consoles("192.168.1.20", targets=[{"name": "Public", "host": "8.8.8.8", "port": 80}])

        gui = Ps4ModelSwitcherGuiModel(switcher=sw)
        cards = gui.build_cards("192.168.1.20")
        self.assertTrue(cards["ok"])
        self.assertEqual(len(cards["cards"]), 2)
        self.assertIn("/garlic/models", seen_urls[0])

    def test_all_shipped_modules_load_without_tool_or_word_clashes(self) -> None:
        s = config.Settings()
        mods = modules.load(modules.folders_for(s), reserved_tool_names=modules.builtin_tool_names())
        problems = [(m.name, m.problem) for m in mods if m.problem]
        self.assertEqual(problems, [])
        tool_names = [t["name"] for t in modules.mcp_tools(mods, s)]
        self.assertIn("ps4_oracle_eval", tool_names)
        self.assertIn("ps4_consoles_probe", tool_names)
        self.assertEqual(len(tool_names), len(set(tool_names)))


if __name__ == "__main__":
    unittest.main()
