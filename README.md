# garlic-queue

> **New to all of this?** Start with **[docs/START-HERE.md](docs/START-HERE.md)**: a step-by-step guide from
> nothing, including setting up Garlic LLM on a PS4 or LM Studio on your computer.
>
> **Want to see where every file lives and how the launcher works?** Read
> **[docs/LAUNCHER-AND-LAYOUT.md](docs/LAUNCHER-AND-LAYOUT.md)**, run `./garlic-queue.sh where`, or click
> **Where everything lives** on the window's **Guide** tab.
>
> **Want the short, plain-text version?** **[GUIDE.txt](GUIDE.txt)** has every step and command on one page, with
> what you should see and what to do when something fails. It's written so a small local model can read it too.
>
> **UI, queue, portability & release rules:** **[docs/DESIGN-STANDARD.md](docs/DESIGN-STANDARD.md)**.

Ask a language model (an "LLM") that runs on your own hardware, prioritize which machine answers first with one click,
and give it long lists of work to grind through automatically: rewriting and double-checking code, summarizing log
files, or answering batches of questions. It keeps count of every request, never sends something too big for the
model, and picks up where it left off after a restart.

It also works as a **helper for an AI agent**: add it to Cline (in VS Code), Claude Desktop, or LM Studio as an MCP
tool ([docs/LOCAL-LLMS.md](docs/LOCAL-LLMS.md)).

Works on **Windows, macOS, and Linux** (plus WSL 2 for building PS3/Xbox 360 console programs) using only Python 3.11+
from the standard library.

---

## Quick Start (Zero Experience Needed)

1. **Start any local AI server:** LM Studio (Developer tab -> Start server), Ollama, llama.cpp, vLLM, or Garlic LLM
   on a PS4 (press L3 on the chat screen).
2. **Install Python 3.11+** from <https://www.python.org/downloads/> (on Windows, tick *"Add python.exe to PATH"*).
3. **Unzip the release folder** anywhere you like (it is completely portable).
4. **Open the window:**
   - **Windows:** double-click **`garlic-queue.bat`** (or `garlic.bat`).
   - **Linux / macOS:** run **`bash garlic-queue.sh`** (or `sh garlic.sh`).
5. **Click `Find my AI`:** automatically checks both this computer and your home network (or type a PS4 / second PC
   address like `192.168.1.20:8080` and click **Connect**).
6. **Prioritize multiple AIs (optional):** use **★ Make #1 / ▲ Move up / ▼ Move down** on the **Connect** or
   **Models** tab.
7. **Ask or Queue:** type a question on the **Ask** tab and press **Ask** (`Ctrl+Enter`), or click
   **Put in queue for later** (the queue auto-starts automatically!).

---

## Portable Launchers, Folder Map & Design Standard

### 1. User-Configurable Launchers (`garlic-queue.sh` & `garlic-queue.bat`)

In addition to `garlic.sh` / `garlic.bat`, every release includes portable, zero-personal-info launchers at the top of the folder that work from any directory, through a symlink, or by double-clicking:

| Command (Linux / macOS) | Command (Windows) | What it does |
|---|---|---|
| `./garlic-queue.sh` | Double-click `garlic-queue.bat` | Opens the desktop window (or your configured monitor). |
| `./garlic-queue.sh dashboard` | `.\garlic.bat setup --tab Dashboard` | Opens directly on the live Fleet Dashboard & Killswitch tab. |
| `./garlic-queue.sh where` | `.\garlic-queue.bat where` | Prints the exact resolved paths of settings, data, logs, keys, and shortcuts. |
| `./garlic-queue.sh setup` | `.\garlic-queue.bat setup` | Interactive wizard to configure a custom app folder, optional monitor script, or API key variable name — saved privately in `~/.config/garlic-queue/launcher.conf` (`%APPDATA%\garlic-queue\launcher.conf`), never inside the script. |
| `./garlic-queue.sh install` | `.\garlic-queue.bat install` | Adds the `garlic-queue` terminal command and app-menu / Desktop shortcut (OneDrive-aware on Windows). |
| `./garlic-queue.sh uninstall` | Delete Desktop shortcut | Cleanly removes installed shortcuts without touching settings, jobs, or keys. |
| `./garlic-queue.sh status` | `.\garlic-queue.bat fleet --offline` | Live fleet & queue summary (`● [ON]`, `▶ [RUN]`, `◐ [COOL]`, `■ [KILL]`). |
| `./garlic-queue.sh ps4-pkg` | `python3 garlic_queue/ps4_pkg_creator_gui.py` | Opens the 1-button **Custom Garlic-LLM Fork (`GRLCCST01`) PKG Creator & FTP Delivery** tool. |
| `./garlic-queue.sh ps4-switch` | `.\garlic.bat ps4-switch` | Opens the **PS4 Multi-Model Switcher, Built-In Oracles & LAN Probe** window. |
| `./garlic-queue.sh killswitch on` | `.\garlic.bat killswitch on` | Engages the emergency Master Killswitch (`MASTER_OFF` + `SUITE_OFF.flag`). |

See **[docs/LAUNCHER-AND-LAYOUT.md](docs/LAUNCHER-AND-LAYOUT.md)** for the complete folder map and explanation of where every file lives and how every component connects.

### 2. LLM Priority & Automatic Queue Optimization

* **One-Click AI Priority (`server_order`):** On either the **Connect** tab or the **Models** tab, click **★ Make #1**, **▲ Move up**, or **▼ Move down** to choose which AI server answers first. Changes save atomically to `settings.toml` as `server_order = ["pc", "main", ...]` and are hot-reloaded automatically by any running queue between steps without restarting.
* **Auto-Start Queue:** On the **Jobs** tab, **Auto-start when a job is added** is enabled by default so clicking **Put in queue for later** on the Ask tab begins answering immediately. Click **▲ Move to front** to bump any queued job ahead of the rest.
* **Fit-Aware Parallel Dispatch:** Across multiple servers with different context windows (for example, a 32K PC and a 4K PS4), parallel workers avoid head-of-line blocking by dispatching a fitting job to an immediately free smaller server instead of leaving it idle behind a large job.
* **Small-Model Wikipedia & Agent Hardening:** Offline Wikipedia (`wiki.py`) strips navigation, footers, `[edit]` links, and trailing *References / External links* boilerplate, while `askloop.py` strips `<think>` blocks, blocks duplicate helper calls, and compacts older helper results automatically so 4K–8K local models never overflow or loop.

### 3. Project Design Standard

All UI tabs, CLI tools, launchers, and release builds follow **[docs/DESIGN-STANDARD.md](docs/DESIGN-STANDARD.md)**, which specifies:
* Unified dark/light color tokens, status light semantics (`ok`/`warn`/`bad`/`idle`), HiDPI support, cross-platform scrolling, dynamic label wrapping, and non-blocking background probes.
* Zero-knowledge UX defaults (auto-discovery on both PC and LAN, GUI Wikipedia picker, GUI priority controls, plain-language errors, undoable installs).
* Strict privacy, atomic crash-safe file writes, fail-closed USB/EFI hardware protection, and clean standalone GitHub release hygiene.

---

## GUI Screenshots

*Sanitized demo views captured against an isolated profile (no personal IPs, paths, or keys).*

| Fleet Dashboard & Persistent Killswitch | Jobs Queue, Filters & Cancel/Remove |
|---|---|
| ![Fleet Dashboard & Persistent Killswitch](docs/screenshots/dashboard.png) | ![Jobs Queue, Filters & Cancel/Remove](docs/screenshots/jobs.png) |

| Connect & AI Priority Order | Add Unlimited AI & Focus-Masked Key |
|---|---|
| ![Connect & AI Priority Order](docs/screenshots/connect.png) | ![Add Unlimited AI & Focus-Masked Key](docs/screenshots/add_ai_wizard.png) |

| Models, Thermal Slowdown & Live Stream | Ask Tab |
|---|---|
| ![Models, Thermal Slowdown & Live Stream](docs/screenshots/models.png) | ![Ask Tab](docs/screenshots/ask.png) |

| Offline Wikipedia / StackOverflow / SMB & Kiwix Updates | Console Studio, Per-Console Killswitch & FTP Deploy |
|---|---|
| ![Offline Knowledge Sources](docs/screenshots/zim_manager.png) | ![Console Studio, Per-Console Killswitch & FTP Deploy](docs/screenshots/consoles_deploy.png) |

---

## Key Documentation Index

| Guide | What it covers |
|---|---|
| [GUIDE.txt](GUIDE.txt) | Single-page plain-text quick reference (also shown in the window's **Guide** tab). |
| [docs/START-HERE.md](docs/START-HERE.md) | Click-by-click setup from scratch for PS4 Garlic LLM and PC LM Studio. |
| [docs/LAUNCHER-AND-LAYOUT.md](docs/LAUNCHER-AND-LAYOUT.md) | Exact folder map, private data vs. release files, and launcher (`where`/`setup`/`install`/`uninstall`). |
| [docs/DESIGN-STANDARD.md](docs/DESIGN-STANDARD.md) | Binding UI, UX, queue, small-LLM, cross-platform, and release-hygiene standard. |
| [docs/LOCAL-LLMS.md](docs/LOCAL-LLMS.md) | LM Studio, Ollama, llama.cpp, vLLM, Gemini, Cline/MCP setup, and thinking-model tuning. |
| [docs/OFFLINE-WIKIPEDIA.md](docs/OFFLINE-WIKIPEDIA.md) | Adding a Kiwix `.zim` offline Wikipedia for local models. |
| [docs/CODE-WORK.md](docs/CODE-WORK.md) | Decompilation, code review loops, log triage, and compiler/hardware verification workflows. |
| [docs/ADDING-MODULES.md](docs/ADDING-MODULES.md) | Dropping custom `.py` helper modules into `modules/` (calculator & logic included). |
| [docs/JOB-STATUS.md](docs/JOB-STATUS.md) | Watching external scheduled jobs safely on the **Schedules** tab. |
| [docs/LIMITS.md](docs/LIMITS.md) | Complete table of settings, context budgets, and validation ranges. |
| [console-oracle/README.md](console-oracle/README.md) | PS3 + Xbox 360 PowerPC/VMX128 hardware oracle and 6-layer fail-closed USB/EFI safety. |
| [windows-llm-server/README.md](windows-llm-server/README.md) | Two-click Windows NVIDIA GPU model server suite with laptop thermal governor. |
| [docs/CONSOLE-SOFTMOD-AND-WORKFLOW-MASTER.md](docs/CONSOLE-SOFTMOD-AND-WORKFLOW-MASTER.md) | Master console softmod (`12.00` Vue-After-Free → GoldHEN, PS3 webMAN, X360 BadAvatar/XeUnshackle) & 1-click workflows. |
| [docs/PS4-CUSTOM-PKG-AND-ZIM-GUIDE.md](docs/PS4-CUSTOM-PKG-AND-ZIM-GUIDE.md) | Custom Garlic-LLM v5.2 Fork (`GRLCCST01`), 3-UI model switching, `.pkg` FTP creator, and hardened ZIM lookup. |
| [docs/EASY-CONNECT-AND-ENCRYPTED-SUITE-GUIDE.md](docs/EASY-CONNECT-AND-ENCRYPTED-SUITE-GUIDE.md) | Easy Connect GUI & `GLK1` mutual-auth AEAD LAN transport. |
| [docs/GARLIC-QUEUE-OOP-MODULES.md](docs/GARLIC-QUEUE-OOP-MODULES.md) | Extended portable drop-in OOP modules, PS4 WebKitty/NanoDNS & console memory guards. |
| [docs/SAFEGUARDS-AND-MEMORY-PATCH-GUIDE.md](docs/SAFEGUARDS-AND-MEMORY-PATCH-GUIDE.md) | Bounded memory, log rotation, killswitch, and X360 USB/PS3 lifecycle safeguards. |
| [docs/HV-EXPLOITS-SAFETY-AND-COEXISTENCE.md](docs/HV-EXPLOITS-SAFETY-AND-COEXISTENCE.md) | Hypervisor exploit coexistence & hardware revision memory safety guards. |
| [docs/BROWSER-SYNC-HANDOFF.md](docs/BROWSER-SYNC-HANDOFF.md) | Web-Browser & Google Drive sync manifest, low-usage routing (`route`/`hold`/`release`), and clean-release rules. |

### 4. Dashboard, Emergency Killswitch, Unlimited Fleet & Remote Deploy

* **Live Fleet Dashboard & Top Killswitch Strip:** Shows AI online/busy counts, per-machine RAM & temperature telemetry (`laptop_gpu`, `laptop_igpu`, `laptop_cpu`, `ps4`, `desktop_gpu`, `server`), unlimited console oracles, conflict detection, active ZIMs, and one-click **■ MASTER OFF / Reset Killswitch**.
* **Focus-Masked Key Fields:** Key and password fields in the GUI act as a normal textbox only while actively focused (`•` obfuscated whenever unfocused, idle for 8 seconds, Enter/Escape/Unmap, or locked via **Always hide**), never written to `settings.toml`, and saved with `0600` / user-only permissions.
* **Unlimited AI Servers & Console Oracles:** Configure any number of `[servers.<id>]` LLMs and `[consoles.<id>]` hardware oracles without same-type endpoint collisions.
* **Offline Wikipedia, StackOverflow & SMB/Kiwix Updates:** Supports multiple `.zim` archives in `wiki_dirs` (local, USB, UNC, and read-only GVFS SMB sessions), shared with all LLMs via `auto_wiki_all_servers = true`, plus Kiwix HTTPS update checks & cancellable downloads.
* **Safe LAN Remote Deploy (`garlic-queue deploy` & Consoles Tab):** Private-LAN `.xex` / `.pkg` / `.elf` deploy across Xbox 360 (BadAvatar + XeUnshackle & Bad Update), PS3, PS4, PS5, PS2, Original Xbox, Wii U, and Switch with magic-byte validation and anti-brick path guards.
* **Markdown-Only Documentation:** All documentation is maintained in `.md` / `.txt` format (no `.docx` binaries).

## Settings Quick Reference (`settings.toml`)

* `base_url`, `model`, `server_name`, `machine_type`, `api_key_env`, `api_key_file` — primary server connection (keys stay outside the app folder).
* `server_order = ["pc", "main"]` — priority order for choosing which AI answers first (managed via **★ Make #1 / ▲ Up / ▼ Down**).
* `[servers.NAME]` — unlimited extra LAN/PC/laptop servers (`base_url`, `model`, `machine_type`, `health_path`, `thermal_path`, `slots`, `retries`, `cross_check`, `enabled`).
* `[consoles.ID]` — unlimited hardware console oracles (`type`, `label`, `url`, `api_key_env`, `api_key_file`, `enabled`).
* `context_tokens`, `fallback_context_tokens`, `max_reply_tokens`, `chars_per_token`, `safety_margin_tokens` — context-window guard.
* `wiki_zim`, `wiki_dirs`, `auto_wiki_all_servers`, `wiki_max_chars`, `wiki_rounds` — offline Wikipedia & StackOverflow (`.zim` / SMB manager on Connect tab).
* `status_files`, `auto_jobs` — external automatic workflows & handoff batch jobs.
* `oracle_dir`, `ps3_url`, `x360_url`, `oracle_rounds`, `tool_profile` — console oracle & MCP tool filtering.
* `use_extended_modules` — enables all shipped modules in `garlic_queue/extended_modules/`.

## Developer Verification

```bash
python3 tools/check_build.py
python3 -m unittest discover -s tests
```

## License

MIT — see [LICENSE](LICENSE).
