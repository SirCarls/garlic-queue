# Ask-Loop, Client, Console-Ask & Dependency Integration Audit (`garlic-queue-release`)

Records logic-loop hallucinations, runtime reliability defects, and open-source dependency integrations applied directly to `garlic-queue-release` (keeping all game-specific workspaces completely separate, and moving superseded copies into `to_delete/`).

---

## 1. Ask-Loop, Client & Console-Ask Fixes

| File | Logic Loop / Defect Found | Verified Fix Applied |
| :--- | :--- | :--- |
| `garlic_queue/askloop.py` | **Silent all-helper drop on 4K–8K models:** With 15–20+ built-in modules loaded, `HELPERS_PROMPT` overflowed 4K–8K budgets and silently dropped **every** helper (even `WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`). | Added OOP `AskLoopBudgetGuard.fit_helpers()` to progressively keep priority helpers (`WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`, then remaining helpers) within `budget_chars`. |
| `garlic_queue/askloop.py` | **PS4 KV-cache thrashing & 70-turn hallucination loops:** `_compact_older_results()` mutated earlier messages in-place (triggering 8–23 min PS4 re-prefills), and `requests_left = sum(rounds) + len(helpers)` allowed 70+ turns on malformed helper loops. | Added `AskLoopEngine` with `append_only` KV-cache mode (never mutates earlier messages), `max_total_rounds=12` cap, and a 3-consecutive-error loop breaker. |
| `garlic_queue/client.py` | **Case-sensitive `<think>` stripping, multimodal size bug & LAN proxy breakage:** `THINK_BLOCK` lacked `re.IGNORECASE`, `chat()` miscounted `list` content lengths, and system `HTTP_PROXY` env vars intercepted private LAN PS4/PC requests. | Added case-insensitive `<think>`/`</think>` regexes, `_message_text_chars()`, and automatic `_LAN_OPENER` (`ProxyHandler({})`) for loopback & RFC 1918 private LAN servers. |
| `garlic_queue/console_ask.py` | **Unsafe hex slicing in `_signed()`:** `describe_result()` passed `rd[2:]` blindly, corrupting bare hex values without `"0x"`. | Updated `_signed()` to strip optional `0x`/`0X` safely and clarified `on=x360` 32-bit CR0/carry hint in `PROMPT_LINE`. |

---

## 2. Hardened Modules & Open-Source Dependency Integrations (`chat_depend_temp`)

* **Updated `garlic_queue/builtin_modules/device_fleet_setup.py` & `console_app_builder.py`:**
  * Fixed `AskLoopHelper.run()` to enforce `room` truncation instead of discarding `room`.
  * Unified fail-closed killswitch checks across `GARLIC_MASTER_OFF`, `GARLIC_SUITE_OFF`, `MASTER_OFF`, and `SUITE_OFF.flag`.
  * Updated PS4 entries for **FW 9.00–14.02 (including 12.00 Vue-After-Free `CUSA00960` GoldHEN)**, isolated **Custom Multi-Model Garlic-LLM Fork (`GRLCCST01`, `/data/garlic_custom/`)**, real binary `\x00PSF` `param.sfo` + 1-button FTP `:2121`, and **host-mediated `.zim` routing (`wiki.py` / `ZIMROUTE`)**.
* **Added `garlic_queue/builtin_modules/recomp_pipeline_mod.py` (`RECOMPPIPE`):**
  * Pure-stdlib OOP module integrating verified workflows from `chat_depend_temp`:
    * **Original Xbox:** `extract-xiso` + `sp00nznet/xboxrecomp` (7-stage XBE -> C) + `nxdk`
    * **PS4:** `AzaharPlus/ShadPs4Plus-PkgExtractor` (v1.1+ required to avoid >2 GB PKG corruption) + `wie-project/PS4Recomp` (with offline `ShadPs4PatchXmlAuditor` rejecting `mask`/`mask_jump32`/`utf16`) + `shadPS4` HLE reference
    * **PS5 / PS3 / X360 / PS2 / N64:** `AnyPS5`, `RPCS3` reference + `--on ps3`, `ReXGlue` v0.14+ + `--on x360`, `PS2Recomp`, and `N64Recomp` / `sm64`.

---

## 3. Local Verification Commands

```bash
python3 -W error -m py_compile garlic_queue/askloop.py garlic_queue/client.py garlic_queue/console_ask.py garlic_queue/builtin_modules/device_fleet_setup.py garlic_queue/builtin_modules/console_app_builder.py garlic_queue/builtin_modules/recomp_pipeline_mod.py tests/test_askloop_client_and_recomp_modules.py
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_askloop_client_and_recomp_modules.py" -v
python3 -I garlic_queue/builtin_modules/recomp_pipeline_mod.py --self-test
```
