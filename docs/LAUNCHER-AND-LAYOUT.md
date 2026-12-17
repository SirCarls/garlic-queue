# How garlic-queue Operates & Where Everything Lives

This guide explains the exact layout of the `garlic-queue` folder, how the launcher scripts work, and where your settings, keys, jobs, and logs live on **Windows, macOS, and Linux**. Everything is portable and keeps your personal configuration completely separate from the program files.

---

## 1. Folder Map (Where Everything Is)

```text
garlic-queue-release/
├── garlic-queue.sh          ← Main launcher for Linux & macOS (supports install/uninstall/where/setup)
├── garlic-queue.bat         ← Main launcher for Windows (double-click or run in PowerShell)
├── garlic.sh / garlic.bat   ← Direct Python runners called by the launchers
├── README.md                ← Full manual
├── GUIDE.txt                ← Plain-text quick guide (also shown in the window's Guide tab)
├── pyproject.toml           ← Python package metadata
├── garlic_queue/            ← Core application (GUI, queue runner, server pool, MCP server, Wikipedia)
│   ├── gui.py               ← Desktop window (Connect, Ask, Jobs, Models, Schedules, Consoles, Guide)
│   ├── config.py            ← Settings loader, validator, and `server_order` priority manager
│   ├── pool.py              ← Multi-LLM router (honors priority order, thermal governor, context fit)
│   ├── queue.py             ← Background job queue (priority tiers, resume after restart, parallel slots)
│   ├── client.py            ← OpenAI-compatible HTTP client (PS4 Garlic LLM, LM Studio, Ollama, llama.cpp)
│   ├── wiki.py / zimfile.py ← Offline Wikipedia (.zim) reader tuned for small local LLMs
│   ├── askloop.py           ← Helper exchange loop with automatic context compaction & duplicate guard
│   ├── mcp_server.py        ← MCP tool server for AI agents (Cline, LM Studio, Claude Desktop)
│   ├── keys.py              ← Private API key storage (outside the project folder)
│   └── consoles.py / *_tab.py ← PS3 / Xbox 360 console oracle integration & UI tabs
├── console-oracle/          ← Optional PS3 & Xbox 360 hardware instruction oracle + 6-layer USB/EFI safety
│   ├── x360_usb_safety.py   ← Fail-closed EFI/USB guard & Bad Update stick builder
│   ├── ps3_oracle_core.py   ← Builder backend for PS3 & Xbox 360
│   ├── oracle/              ← Shared C oracle engine (`oracle_common.c`, `ops_table.py`)
│   ├── x360/                ← Xbox 360 libxenon oracle (`source/main.c`)
│   └── tools/               ← PC client (`oracle_client.py`) and USB/Bluetooth bridges
├── docs/                    ← Guides (`START-HERE.md`, `LOCAL-LLMS.md`, `LAUNCHER-AND-LAYOUT.md`, etc.)
└── tests/                   ← Automated regression tests (including `test_x360_usb_safety.py`)
```

### Where Your Personal Data Lives (Never Mixed Into Source Code)

| What | Location | Shared if you zip the folder? |
|---|---|---|
| **Settings** | `settings.toml` in the app folder (portable) or `~/.config/garlic-queue/config.toml` / `%APPDATA%\garlic-queue\config.toml` | Ignored by `.gitignore` |
| **API Keys** | `~/.config/garlic-queue/keys/<server>.key` (chmod `600`) or `%APPDATA%\garlic-queue\keys\<server>.key` | **Never** — always stored outside the app folder |
| **Launcher Config** | `~/.config/garlic-queue/launcher.conf` or `%APPDATA%\garlic-queue\launcher.conf` | **Never** — keeps personal paths out of the release |
| **Jobs, Reports, Logs, Slots** | `<app folder>/data/` (`jobs/`, `reports/`, `logs/`, `slots/`) | Ignored by `.gitignore` |
| **Offline Wikipedia** | Anywhere you keep your `.zim` file (picked with **Pick Wikipedia (.zim)...** on the Connect tab) | **Never** — read-only reference |

---

## 2. How the Launcher Operates (`garlic-queue.sh` & `garlic-queue.bat`)

You can run the launcher from **any directory**, via a symlink, or by double-clicking it in your file manager. It resolves its own real folder automatically and never hardcodes personal paths or project names.

| Command | What it does |
|---|---|
| `./garlic-queue.sh` (or double-click `garlic-queue.bat`) | Opens the desktop window (or your custom monitor if configured). |
| `./garlic-queue.sh app` | Always opens the full desktop window with all tabs. |
| `./garlic-queue.sh where` | Prints the exact path of every file, folder, setting, key variable, and installed shortcut on your machine. |
| `./garlic-queue.sh setup` | Interactive 30-second wizard to point the launcher at a custom app folder, an optional external monitor script, or a custom API key variable name. Saves to `~/.config/garlic-queue/launcher.conf` (never edits the script). |
| `./garlic-queue.sh status` | Prints a quick read-only text summary of your queue without starting or stopping anything. |
| `./garlic-queue.sh install` | Linux/macOS: creates `~/.local/bin/garlic-queue` and app-menu desktop entries. Windows: creates a Desktop shortcut. |
| `./garlic-queue.sh uninstall` | Cleanly removes the terminal symlink and all desktop menu entries (leaves settings, jobs, and keys untouched). |
| `./garlic-queue.sh ask "question"` / `doctor` / `run` / `oracle ...` | Passes any command straight through to `garlic-queue`, keeping your current working directory so relative filenames work as typed. |

---

## 3. How Everything Connects Together (Step-by-Step)

1. **Connect & Prioritize Your AI Models (Zero Knowledge Needed):**
   - Open the app (`./garlic-queue.sh` or `garlic-queue.bat`).
   - Click **Find my AI** to scan both your own computer (LM Studio, Ollama, llama.cpp, vLLM) and your home network automatically—or type a PS4 / second PC address (e.g. `192.168.1.20:8080`) and click **Connect**.
   - If you have multiple machines (e.g., Gaming PC, Laptop, PS4), use **★ Make #1**, **▲ Move up**, and **▼ Move down** right on the **Connect** tab. Your `#1` machine is always tried first; if it is busy, asleep, off, or cooling down, `#2` takes over automatically.
2. **Ask Now or Queue for Later:**
   - **Ask tab:** Type a question, press **Ask** (or `Ctrl+Enter`), or click **Put in queue for later**.
   - **Jobs tab:** Click **Start answering** to grind through queued jobs in the background (with parallel workers when you have multiple servers). Click **▲ Move to front** to bump any waiting job ahead of the rest.
3. **Offline Wikipedia & Agent Exchanges (Tuned for Small Local LLMs):**
   - Click **Pick Wikipedia (.zim)...** on the **Connect** tab to attach any Kiwix `.zim` encyclopedia file.
   - When **my encyclopedia** is ticked on the **Ask** tab (or used over MCP), `wiki.py` strips navigation/footer/References boilerplate, matches titles forgivingly, and `askloop.py` automatically compacts older helper excerpts and blocks duplicate requests so 4K–8K local models never overflow or loop.
4. **API Key Safety:**
   - Keys saved in the app are stored privately outside the repo folder (`chmod 600` on Linux/macOS).
   - If you prefer an environment variable in `~/.profile` (or `~/.zprofile` / `~/.bash_profile`), `garlic-queue.sh` loads **only** your configured variable name safely without using `eval`—so desktop app-menu launches still have your key while never executing arbitrary shell code or printing the key.
