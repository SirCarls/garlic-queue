# garlic-queue Design Standard

This document defines the binding design, UX, architecture, cross-platform, and release-hygiene standard for every contributor, script, tab, and module in `garlic-queue`.

---

## 1. Visual & UI Design Standard

Every built-in tab and optional panel (`panels/*.py`) must follow one cohesive visual system so the application looks and behaves consistently on **Windows, macOS, and Linux**.

### Color Tokens (`THEMES` in `garlic_queue/gui.py`)
| Token | Dark Theme (Default) | Light Theme (`--light`) | Usage |
|---|---|---|---|
| `bg` | `#1e1f22` | `#f4f4f5` | Window background and outer frames |
| `panel` | `#2b2d31` | `#ffffff` | Cards, status bar, text inputs, read-only panels |
| `fg` | `#e6e6e6` | `#1e1f22` | Primary body text and headings |
| `muted` | `#a0a4ab` | `#5b5f66` | Captions, hints, secondary metadata |
| `accent` | `#4c8dff` | `#2563eb` | The single primary CTA button (`Big.TButton`) and `#1` badges |
| `select` | `#3a5f9e` | `#bfd4ff` | Active selection highlight |
| `border` | `#45474d` | `#c9cbd0` | 1 px card and input outlines |
| `disabled` | `#6b6e75` | `#9a9da3` | Disabled button text |

### Status Light Semantics (`LIGHT_COLORS`)
| State | Color | Meaning |
|---|---|---|
| `ok` | `#2ea043` (Green) | Ready, connected, online, or busy working normally |
| `warn` | `#d29922` (Amber) | Needs attention (cooling down, unpaired key, outdated app, waiting for install) |
| `bad` | `#e5534b` (Red) | Unreachable, failed, or stale/stopped unexpectedly |
| `idle` / `wait` | `muted` (Grey) | Not set up, planned, or checking |

### Typography, Spacing & Layout Rules
* **Theme Engine:** Always use ttk `clam` so dark/light colors work identically across Windows, macOS, and Linux.
* **Typography Hierarchy:**
  * Page Title (`Title.TLabel`): `TkDefaultFont 15 bold` — one per tab at the top.
  * Section / Card Heading (`Heading.TLabel`): `TkDefaultFont 10–11 bold`.
  * Body & Hints: `TkDefaultFont` regular; `Muted.TLabel` for explanations.
  * Monospace (`TkFixedFont`): commands, hex bits, logs, and `GUIDE.txt`.
* **Spacing Grid:** `14 px` tab padding, `10 px` inner card padding, `6–12 px` vertical rhythm between sections.
* **One Primary Action per Tab:** At most one `Big.TButton` per primary workflow (e.g. **Find my AI**, **Connect**, **Ask**, **Start answering**, **Test build now**). Secondary actions use standard `TButton`.
* **Responsive & Scrollable Everywhere:**
  * Every tab wraps inside `scroll_area()` so small laptop screens never clip buttons.
  * Every dynamically created card (`models_tab.py`, `schedules_tab.py`) MUST call `wrap_labels(card)` immediately after creation so text reflows when the window is resized.
  * Never block the Tkinter UI main thread with network probes, subprocesses (`crontab -l`), or disk scans — run them on daemon worker threads and hand results back via a `queue.Queue` or `after()`.
* **High-DPI & Cross-Platform Input:**
  * Enable Windows DPI awareness (`SetProcessDpiAwareness(1)`) before creating `tk.Tk()`.
  * Support Windows/macOS `<MouseWheel>` and Linux `<Button-4>` / `<Button-5>` scrolling without hijacking `Text`, `Treeview`, `Listbox`, or `TCombobox` scrolling.
  * Bind both `Ctrl+Return` and (on macOS) `Command+Return` for submitting prompts.

---

## 2. Zero-Knowledge UX Standard

A first-time user with zero programming or networking background must be able to operate the entire app safely:
1. **Auto-Discovery First:** Clicking **Find my AI** checks both the local machine (LM Studio, Ollama, llama.cpp, vLLM) and the local home network automatically before asking the user to type an address.
2. **No Config Editing Required:** Common actions—connecting, setting LLM priority (**★ Make #1 / ▲ Up / ▼ Down**), picking an offline Wikipedia `.zim` file, saving API keys, auto-starting the queue, bumping a queued job to the front, and removing watched schedules—must be one-click GUI controls.
3. **Plain-Language Messages:** Never show raw Python tracebacks or bare HTTP codes in the UI. Always state *what happened* and *the exact next button or command to fix it*.
4. **Reversible Everything:** Every installer or shortcut command (`garlic-queue.sh install`, `SETUP.bat`) must have a clean undo (`garlic-queue.sh uninstall`, `UNINSTALL.bat`) that never deletes user data without confirmation.
5. **Full Transparency (`where`):** Both the CLI (`./garlic-queue.sh where`, `garlic-queue.bat where`) and the window (**Guide -> Where everything lives**) show the exact file paths of settings, data, logs, keys, Wikipedia, and modules.

---

## 3. Automatic Queue & Multi-LLM Priority Standard

* **User Priority Wins (`server_order`):** Requests always try active servers in the user's chosen order (`#1` first), while respecting thermal safety (cooling/stopped laptops are skipped; hot/unguarded laptops yield behind cool peers).
* **Live Hot-Reload:** Reordering priority in the UI (`★ Make #1`) updates `settings.toml` atomically and is automatically picked up by a running queue runner between steps—no restart needed.
* **Auto-Start Queue:** Adding a job from the **Ask** tab automatically starts the window queue runner when **"Auto-start when a job is added"** is enabled (default ON).
* **No Head-of-Line Blocking:** In multi-server parallel mode, workers use fit-aware dispatch (`pick_next_for_client`) so a free smaller-context machine (such as a 4K PS4) takes a fitting job immediately instead of sitting idle behind a huge job waiting on a busy 32K PC.
* **Crash-Safe & Concurrent:** Every job state, config write, tally append, and server-activity update uses atomic temp-file replacement (with Windows `PermissionError` retry backoff) and cross-process locking where shared.

---

## 4. Local-LLM & Helper Exchange Standard

All Wikipedia lookups, console oracle runs, modules, and MCP agent tools must assume **small local models (1B–9B parameters, 4K–8K context windows)**:
* Keep helper system prompts ultra-concise and unambiguous.
* Strip `<think>...</think>` blocks before scanning replies for helper commands (`WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`).
* Strip HTML boilerplate (`<nav>`, `<footer>`, `<aside>`, `[edit]`, trailing *References / External links / See also* sections) from offline Wikipedia excerpts and cut only on word boundaries.
* Guard against infinite loops: track normalized `(helper, request)` pairs and force a direct answer on duplicate calls.
* Automatically compact older helper results before a tight context window overflows, and recover gracefully if the server still returns `PromptTooLarge`.
* Keep MCP tool schemas concise and validate/coerce forgiving inputs (e.g., scalar `imm` -> `[imm]`) with clear error messages.

---

## 5. Cross-Platform Pathing, Privacy & Release Hygiene Standard

* **Zero Personal Info in Tracked Files:** No personal usernames, home paths, project codenames, personal machine names, LAN IPs (outside RFC 5737 / obvious examples like `192.168.1.50`), or API keys may appear in any tracked code, script, or documentation.
* **Private Key & Config Separation:**
  * API keys live strictly outside the repo folder (`~/.config/garlic-queue/keys/` with `0600` on POSIX; `%APPDATA%\garlic-queue\keys\` on Windows) or in user environment variables.
  * Personal launcher paths live in `~/.config/garlic-queue/launcher.conf` (or `%APPDATA%\garlic-queue\launcher.conf`), never hardcoded into `garlic-queue.sh` or `garlic-queue.bat`.
  * Shell launchers must **never** call `eval` on profile or config files.
* **Portable Path Resolution:**
  * Relative paths in `settings.toml` (`data_dir`, `wiki_zim`, `status_files`) resolve relative to the settings file's folder so moving the portable folder never breaks paths.
  * Windows Desktop shortcuts resolve `[Environment]::GetFolderPath('Desktop')` so OneDrive-redirected Desktops work reliably.
  * Linux/macOS launchers resolve symlinks portably (even on macOS without GNU `readlink -f`).
* **Hardware Safety (Fail-Closed):** Any tool writing to removable media (`console-oracle/x360_usb_safety.py`) must fail closed on EFI/system partitions, non-FAT32 volumes, and unsafe XeLL filenames, and require explicit user confirmation.
* **Batched Release & File-Transfer Rule (Zero Missed Files):**
  * Whenever an automated agent, sync workflow, or release script cannot fit all files into a single action or batch, it **MUST** split the remaining work into explicit, numbered batches and schedule the next message/batch **1 minute later** (when running in an environment with scheduling support), or provide the exact remaining batch manifest for immediate continuation in interactive chats that cannot self-schedule.
  * Every multi-batch transfer must maintain a source-vs-destination checklist (excluding `.gitignore` private/runtime files) and run a final completeness verification so **zero files are ever silently dropped**.
  * Never overwrite or clutter the original source folder; all batches write exclusively to the separate standalone release folder.
* **Clean GitHub Releases:** Edited releases are always packaged in a separate standalone folder containing 100% of required files, verified with `python3 tools/check_build.py` and `python3 -m unittest discover -s tests`, with zero private/runtime artifacts included.
* **Accessible Status Badges & Fleet Telemetry:** Every server, console oracle, and background workflow uses high-contrast symbol + text badges (`● [ON]`, `▶ [RUN]`, `◐ [COOL]`, `◐ [RAM]`, `▲ [WARN]`, `○ [OFF]`, `■ [KILL]`, `· [IDLE]`) so status never relies on color alone.
* **Focus-Masked Key Inputs (`secret_ui.py`):** All GUI key/password textboxes default to `•` masking, reveal text only while actively receiving focus input (with 8s idle timeout, Escape/Return/Unmap re-mask, and an "Always hide" lock), and store secrets strictly outside `settings.toml` with private permissions.
* **Fail-Closed Killswitch & Safe Hardware Budgets:** `MASTER_OFF` / `SUITE_OFF.flag` halts LLM calls, queues, deploys, and background workflows fail-closed; local servers compute safe RAM ceilings, free-RAM floors, iGPU/CUDA/CPU fallback backends, and thermal guards automatically.
* **Markdown Documentation Policy:** Documentation is authored and distributed in Markdown/plain text (never `.docx`).
