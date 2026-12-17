# Anti-Gravity Pull Manifest & Verified Architecture Changelog (`garlic-queue-release`)

This document is the single up-to-date pull manifest for **Anti-Gravity** and local contributors syncing from Google Drive (`garlic-queue-release`). Every file listed below is **100% Python standard library**, byte-verified (`py_compile`, zero NUL bytes, zero bare `except:`, zero personal/project leaks), and tested under `-W error::ResourceWarning`.

> **Repository Separation Rule:** `garlic-queue-release` is strictly standalone. Even when an embedded copy of `garlic-queue` runs inside a separate static-recompilation project folder, never commit game-specific `.tsv` files, overlay paths, or private API keys into `garlic-queue-release`. Superseded copies are moved cleanly into `garlic-queue-release/to_delete/` for manual review.

---

## 1. End-to-End Encrypted Network Layer (`GLK1` Mutual-Auth AEAD)

Every network path—cross-PC LLM chat, health/thermal probes, console helpers, and PS3/PS4/PS5/Xbox 360/PS2/Original Xbox package delivery—now accounts for **`GLK1` Mutual-Auth AEAD**:

| Component | File | Security & Speed Guarantees |
| :--- | :--- | :--- |
| **`GLK1` AEAD & `GLKPKG01` Transport** | `garlic_queue/lan_auth_transport.py` | 3-way `HMAC-SHA256` mutual handshake (`GLKH` -> `GLKS` -> `GLKC`) with ±60s anti-replay window; drops unauthenticated scanners in `< 0.1 ms` with zero HTTP banner; `HKDF-SHA256` directional keys + `BLAKE2b-512` CTR + `HMAC-SHA256` Encrypt-then-MAC + monotonic sequence counters; 1 MiB streaming `.gpkg` sealing; `Glk1HttpReverseProxy` keeps `llama-server` on loopback `127.0.0.1` only. |
| **Encrypted LLM Client & Pool** | `garlic_queue/client.py`, `garlic_queue/pool.py` | Native `glk1://<LAN_IP>:8083` support across `Client.chat()`, `Client.context_tokens()`, `Member.is_on()`, and `Member.thermal()`, plus automatic system-proxy bypass on RFC 1918 LAN/loopback HTTP servers and solo `cross_check` burn-loop protection. |
| **5-Year-Old-Easy Keys, Client Guides & All-Console Creators** | `garlic_queue/easy_connect.py`, `garlic_queue/easy_connect_gui.py`, `garlic_queue/builtin_modules/easy_connect_mod.py` | 1-click secret key generator/saver (`chmod 600`, `O_NOFOLLOW`, 12-hex Key Badge ID); 3-step connection blueprints for Consoles, Local LLMs, Cloud APIs, and AI Agents (`agent-config`); unified PS3 (binary `PARAM.SFO`), PS4 (`GRLCCST01` binary `param.sfo` + `.gp4`), PS5 (`param.json`), Xbox 360 (`.xex`/`xenon.elf`), PS2 (`.elf`/`.irx`), and Original Xbox (`.xbe`) stage + `GLKPKG01` seal + `GLK1` encrypted transfer. |

---

## 2. Inter-Workflow Info Exchange & Logic-Loop Fixes

| File | Logic Loop / Handoff Defect Fixed |
| :--- | :--- |
| `garlic_queue/workflow_hooks.py` | Added `format_upstream_exchange()` (capped at 1,800 chars/step, 4,200 chars total) and `extract_step_outcomes()` so downstream workflows consume verified upstream results + Handover Cards while `Runner` records `verified_steps`, `executed_on`, and `hardware_status`. |
| `garlic_queue/queue.py` | Added `depends_on` & `context_from` gating in `JobStore.open_jobs()` (waits until upstream jobs complete; fails cleanly on upstream failure/cancellation instead of stalling forever); fixed `write_report()` to persist `hardware_status = "Not assessed"` so `JobStore.replay_not_assessed()` actually replays offline hardware checks; preserved 100% passthrough for raw-math jobs omitting `rigor`/`keep`/`avoid`/`context_from`. |
| `garlic_queue/mcp_server.py` | Added `rigor`, `target`, `keep`, `avoid`, `depends_on`, `context_from`, `hold` to `add_question` / `add_review` / `add_log_triage` plus the `replay_not_assessed` MCP tool so AI agents can chain multi-step workflows cleanly. |

---

## 3. Refined Local LLM Suite Deployments & Auto LLM Selector

| File | Improvements Applied |
| :--- | :--- |
| `garlic_queue/auto_llm_selector.py` | Hardware-aware `LocalLlmAutoSelector` (detects NVIDIA/AMD/Vulkan VRAM, system RAM, CPU cores, laptop battery) + opt-in `PoolAutoSelector` (routes by `fast_triage` / `code_review` / `math_decomp` / `long_context` / `ps4_offline` + thermal headroom). |
| `linux-llm-server/local_llm_manager.py`, `windows-llm-server/local_llm_manager.py` | Unlimited `models.json` registry + synced `config.env`, 1-click Auto LLM Selector, explicit `--port` (fixes Oct 2026 `llama-server` 8080->9931 default-port break), `--api-key-file` (keeps keys out of `ps aux`), `--alias` (no file path leaks), and built-in `Glk1HttpReverseProxy` (`glk1://<LAN_IP>:8083`). |
| `linux-llm-server/start.sh` | Fixed `logs/thermal.json` schema mismatch (`full-speed` / `slowing` / `stopped` + `updated` UTC + `governor: "on"` so `garlic_queue/pool.py` actually reads Linux thermals!), added AMD/Intel `hwmon`/`thermal_zone` support, `--api-key-file`, explicit `--port`, and auto-started GLK1 Encrypted LAN Bridge. |

---

## 4. Verification Commands After Pulling

```bash
python3 -W error -m py_compile garlic_queue/*.py garlic_queue/builtin_modules/*.py linux-llm-server/*.py windows-llm-server/*.py tests/*.py
bash -n linux-llm-server/start.sh
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_suite_e2e_glk1_workflows_and_llm_selector.py" -v
python3 -m garlic_queue.auto_llm_selector --goal code_review
python3 -m garlic_queue.easy_connect key
python3 -m garlic_queue.easy_connect agent-config
```
