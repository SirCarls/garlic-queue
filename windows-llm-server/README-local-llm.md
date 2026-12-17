<!-- local-llm-suite -->
# Local LLM suite: Bonsai models for Cline and garlic-queue (tuned for a laptop with a 6 GB NVIDIA graphics card)

Everything lives in one folder: the folder these scripts are in. The examples use `%USERPROFILE%\llm-suite`
(for example `C:\Users\<you>\llm-suite`). Avoid OneDrive folders such as Desktop or Documents: models are
GBs, and `secrets\api.key` should never be uploaded.

## Easiest way (double-click)

Works on any Windows PC with an NVIDIA card: a 6 GB card gets the 6 GB models, an RTX 50-series card with 12 GB
or more gets Qwen3.5 9B at higher quality and the CUDA 13 build automatically. Setup never
installs or changes drivers: it only checks the driver you already have (RTX 50-series needs 580 or newer) and
tells you if it is too old.


1. Extract the zip to `C:\Users\<you>\` so you get `C:\Users\<you>\llm-suite`.
2. Double-click **SETUP.bat**. Wait for the downloads. Click **Yes** when Windows asks. A folder opens with
   `api.key` selected: copy it to the other PC that will use the AI.
3. Double-click **START.bat** whenever you want the AI on. Close its window to turn it off.
4. To remove everything and put the PC back how it was: double-click **UNINSTALL.bat**, click Yes, type DELETE.

**Faster model (recommended on older 6 GB cards):** double-click **ADD-FAST-MODEL.bat** once (downloads Qwen3.5 4B,
about 2.7 GB, hash-checked), then use **START-FAST-MODEL.bat** instead of START.bat. Only one can run at a time.

**Which model is best on this PC?** Close any START window and double-click **BENCH.bat**. It downloads the
candidates (Qwen3.5 4B, Qwen3.5 9B at two sizes; hash-checked) and runs the same 10 math, logic and code questions on
each plus Bonsai, thinking on and off, hands-off (about 1 to 2 hours). It saves `logs\bench-<time>.csv`.

The rest of this file is the manual way.

## Install

1. Right-click `llm-suite.zip` > **Extract All**, and extract it to `C:\Users\<you>\` so you get
   `C:\Users\<you>\llm-suite\setup.ps1`.
2. Open a **normal** (not admin) PowerShell window:

```powershell
cd $env:USERPROFILE\llm-suite
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -DryRun                 # every URL + expected SHA-256, changes nothing
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Profile Fast9B -IncludeMTP
powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Profile Fast9B -DryRun   # exact command line, changes nothing
powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Profile Fast9B
# in a second window:
powershell -ExecutionPolicy Bypass -File .\verify.ps1
```

Add the 27B later with `setup.ps1 -Profile Deep27B`. Its first start calibrates how many layers fit on the GPU,
which takes several minutes. The result is saved, so later starts are quick.

## Undo everything

One command, in an **admin** PowerShell (right-click PowerShell > Run as administrator), in the suite folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

Type DELETE when asked. It stops the server, switches your original power plan back on and deletes "LLM Cool",
removes the firewall rule (and any Block rule Windows made for llama-server), switches any network that
`-SetPrivate` changed back to Public, removes the `C_LLM_API_KEY` variable if `garlic-key.ps1` made it, and
deletes everything setup downloaded. The PC is left as it was before the suite. (Without admin it does the same,
but stops first if the LAN setup is still there and tells you the one admin command to run.)

## ON / OFF at a glance

* **ON** only while the start-llm window is open. Its title bar reads `LLM ON - ...` and it shows a green banner
  plus a live line: GPU temperature, load and VRAM.
* **OFF**: press Ctrl+C. The server stops, your own power plan comes back, and a banner reads
  `LLM SERVER IS OFF`. Nothing runs in the background, and nothing starts with Windows.
* `status.ps1` prints **LLM: ON** or **LLM: OFF** at any time and changes nothing.
* Closing the window with X also kills the server, but Windows doesn't give the script time to switch the
  power plan back. `status.ps1` will say so; `power-plan.ps1 -Action Restore` fixes it, and so does the next
  start/stop.

## What it changes on your PC (all reversible)

* Files in the suite folder only. Setup refuses to reuse names it didn't create, and uninstall deletes only
  what the suite created (scripts are recognised by a signature line).
* A temporary extra power plan, "LLM Cool". Your existing plans are never edited; uninstall deletes it.
* Only if you run `garlic-key.ps1 -Action Set`: one user environment variable, `C_LLM_API_KEY`.
  `-Action Clear` or uninstall removes it. It never overwrites a variable it didn't create.
* Only if you run `lan-access.ps1 -Action Allow` (admin): one inbound firewall rule, group `local-llm-suite`,
  TCP 8080, only for this folder's `llama-server.exe`, Private networks and your local subnet only.
  `-Action Remove` or uninstall removes it.
  The rule is switched OFF except while the AI runs in LAN mode: each start asks Windows once (Yes/No) to open
  it, and a small admin helper closes it again the moment the start window is gone (Ctrl+C, X or a crash).
* Only with `lan-access.ps1 -Action Allow -SetPrivate`: networks marked Public are switched to Private. Each one is
  recorded in `state.json`, and `-Action Remove` or uninstall switches it back to Public.
* While `start-llm.ps1 -Lan` (or `-KeepAwake`) runs: a keep-awake request, so Windows does not sleep mid-job.
  It ends when the window closes; nothing is stored.
* Never: PATH, services, scheduled tasks, startup entries, Defender exclusions, drivers,
  GPU clocks or BIOS settings. Cline's settings are never edited; you paste the REA entry yourself.

## Files

| File | Purpose | Admin |
|---|---|---|
| `common.ps1` | Shared paths, pinned model hashes and helpers. Used by the others; does nothing alone. | - |
| `setup.ps1` | Downloads and SHA-256-verifies the PrismML CUDA 12.4 build, cudart and models; makes the ACL-locked key. | No |
| `start-llm.ps1` | Launcher: calibration, thermal watchdog, cleanup. Refuses to run as admin. | No |
| `status.ps1` | Read-only: **LLM: ON / OFF**, power plan, GPU. | No |
| `verify.ps1` | Read-only checks: loopback-only binding, key enforcement, key-file ACL, VRAM, speed. | No |
| `power-plan.ps1` | `-Action Apply / Restore / Remove / Status` for "LLM Cool" (max CPU 99% = no Turbo Boost). | Usually no; if Windows refuses, everything else still works |
| `lan-access.ps1` | Optional: `-Action Allow / Remove / Status` for the firewall rule that lets other PCs on your home network use the server (`start-llm.ps1 -Lan`). | Yes (Status: no) |
| `rotate-key.ps1` (ROTATE-KEY.bat) | Replaces secrets\api.key with a new random key, so an old copy stops working (use it if the key was ever pasted or shown anywhere). Updates C_LLM_API_KEY if garlic-key.ps1 set it. Restart START.bat afterwards and copy the new key to the other PC. | No |
| `garlic-key.ps1` | Optional: `-Action Set / Clear / Status` for the `C_LLM_API_KEY` variable (for garlic-queue as an MCP tool). | No |
| `setup-rea.ps1` | Optional: installs REA (reverse-engineering MCP server) into `.\rea`, with portable Node.js and optionally Ghidra + JDK 21. | No |
| `uninstall.ps1` | Stops the server, restores the power plan, removes the variable, deletes what setup created. Asks you to type DELETE. | No |

## Profiles

| | Fast9B (default) | Deep27B | Std4B |
|---|---|---|---|
| Model | Ternary Bonsai 2 9B, PQ2_0 (2.42 GB) | Ternary Bonsai 2.5 27B, PTQ1_0 (5.99 GB) | Qwen3.5 4B, Q4_K_M (2.74 GB), Apache 2.0 |
| Placement | Fully on the GPU | GPU + RAM: it does not fit in 6 GB, so some layers run on the CPU (auto-calibrated) |
| Context | 32768 (drops to 16384 automatically if VRAM is short) | 16384 |
| Use for | Everyday Cline loops and garlic-queue jobs | Occasional hard problems. Slower, and long prompts take a while to read |
| `-EnableMTP` | Worth trying: loads the `-MTP-Q8_0` file instead of the plain one (draft depth 2) | Usually not worth it: the extra weights push more layers to the CPU |

## Cline

API Provider **OpenAI Compatible** · Base URL `http://127.0.0.1:8080/v1` · API key = contents of
`secrets\api.key` (in the suite folder: `Get-Content .\secrets\api.key | Set-Clipboard`) · Model ID `bonsai-2-9b` or
`bonsai-2.5-27b` · context window = the value start-llm prints. Turn on **Use Compact Prompt**: Cline's full
prompt is large for a local model.

## garlic-queue

In garlic-queue's `settings.toml` (change the existing lines):

```toml
[server]
base_url = "http://127.0.0.1:8080"   # 127.0.0.1, not localhost: the server listens on IPv4 loopback only
model = ""
api_key_env = "C_LLM_API_KEY"
timeout_seconds = 600                # Deep27B: 1800
temperature = 0.7                    # Bonsai's card warns against near-greedy decoding with thinking on
max_reply_tokens = 4000              # thinking counts against this
reasoning_effort = ""                # Bonsai 2.5 knows only medium/xhigh ("low" acts like xhigh); the server already sends medium

[limits]
context_tokens = 0                   # read from the server
```

Provide the key in one of two ways:

* **Terminal only** (nothing permanent), from the suite folder: `$env:C_LLM_API_KEY = (Get-Content .\secrets\api.key -Raw).Trim()`,
  then run garlic-queue from that window.
* **For Cline's MCP tool** (Cline starts garlic-queue itself): `garlic-key.ps1 -Action Set`, then restart VS Code.

By default the server is reachable only from this PC. To use it from another computer, see the next section.

## Use it from another PC on your home network (LAN mode)

Once, in an **admin** PowerShell (right-click PowerShell > Run as administrator), in the suite folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\lan-access.ps1 -Action Allow
```

Run it **before** the first `-Lan` start. If Windows ever shows its own "allow access?" box for llama-server and
it gets cancelled, Windows adds a Block rule that beats the allow rule; `lan-access.ps1 -Action Status` finds it and
`-Action Remove -RemoveBlockRules` (admin) clears it. The rule only applies on **Private** networks: if Status says
your Wi-Fi is Public, switch it to Private in Settings > Network & internet, or add `-SetPrivate` (home only).

Then, in a normal window:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Lan -IdleSleepSeconds 0
```

The window prints `Base URL : http://<this PC's IP>:8080/v1`. `verify.ps1` checks the binding, the rule and the key.
The API key is still required for every request, so copy it to the other PC (USB stick or a password manager;
`Get-Content .\secrets\api.key | Set-Clipboard`). On that PC:

* **garlic-queue** `settings.toml`: `base_url = "http://<IP>:8080"`, `model = ""`, `api_key_env = "<a variable name>"`,
  `context_tokens = 0`, and put the key in that environment variable (never in the file).
* **Any OpenAI-compatible client**: base URL `http://<IP>:8080/v1`, the key as Bearer token, model `bonsai-2-9b`
  (or `bonsai-2.5-27b`, or the model START prints, such as `qwen3.5-9b` on a 12 GB card).
* Quick test from Linux: `curl -s http://<IP>:8080/v1/models -H "Authorization: Bearer $KEY"`.

Give the PC a fixed address in your router (DHCP reservation) so the IP stays the same. LAN mode keeps Windows
awake while the window is open, but closing the lid can still sleep a laptop: set "When I close the lid" to
"Do nothing" while plugged in, or keep the lid open. The traffic is plain HTTP inside your home network.

**As a second server beside another one** (garlic-queue sends each question to whichever server is free and
skips one that is off; README section 9e): keep your first server as it is and add a table to `settings.toml`:

```toml
[servers.laptop]
base_url = "http://<IP>:8080"
model = "bonsai-2-9b"         # the model START prints (qwen3.5-9b on a 12 GB card)
api_key_file = "<the folder you copied it to>/api.key"   # or api_key_env = "<a variable name>"
context_tokens = 0            # 0 = ask the server (START prints it too)
enable_thinking = "on"        # sent every time; garlic-queue turns it off by itself for log triage
thinking_tokens = 2500        # extra reply room for the thinking
temperature = 0.7
timeout_seconds = 900
health_path = "/health"       # asked without the key: no answer = off, and questions go to the other server
thermal_path = "/thermal.json"   # the heat report START serves under -Lan: a slowed-down laptop is asked after a
                              # cooler one, and a stopped one is skipped (the job goes to another server)
retries = 1                   # one more try after a dropped connection or a busy (503) answer
```

Small models get math and logic wrong much more often with thinking off, so keep it on for those. A third PC is
one more table (`[servers.desk]`, and so on); they are asked after your first server, in the order of the tables.

## REA (reverse-engineering tools for Cline)

```powershell
powershell -ExecutionPolicy Bypass -File .\setup-rea.ps1 -DryRun        # shows every download + checksum
powershell -ExecutionPolicy Bypass -File .\setup-rea.ps1 -WithGhidra    # REA + Ghidra 12.1.2 + JDK 21, about 1 GB
powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -ForRea        # 9B model with a 64K context
```

Then paste the `rea` entry from `rea\cline-mcp-rea.json` into Cline's MCP settings (Cline panel > MCP Servers >
Configure). The script never edits Cline's files.

* Everything stays in `.\rea`: portable Node.js, REA 7.0.0, Ghidra, the JDK and REA's cache. Nothing is
  installed system-wide and PATH is not changed.
* **Why the tool profile matters:** REA 7.0.0 has 274 tools, about 98,000 tokens of descriptions, which is far
  beyond a local model's context. The registration limits it with `REA_MCP_TOOL_FAMILIES`:
  `decomp` = session, direct, enhanced (81 tools, about 21k tokens; the default with Ghidra) or
  `inspect` = session, native (69 tools, about 23k tokens; the default without Ghidra). Use `-ToolProfile full`
  only with a large cloud model.
* **Windows limits** (from REA's docs): native disassembly on Windows is experimental, Ghidra only, and covers
  native x86/x86-64 PE programs. Xbox 360 and PS3 (PowerPC) binaries need REA on Linux.
* A 9B model is weak at long tool-driven work: keep REA tasks small, keep Cline's approval prompts on, and
  check its conclusions.

## Useful switches (start-llm.ps1)

`-Backend Auto|Cuda|Vulkan|Cpu` (supports discrete NVIDIA, AMD/Intel integrated GPUs via Vulkan, and CPU fallback) · `-ModelDir <folder>` (or `model-dir.txt`, quotes spaces safely) · `-CoolMode` (ub 64, 3 threads) · `-AutoRelaunch` (restart in cool mode after a red-zone stop) · `-MaxCpuPercent 80` (stronger CPU cap) · `-ContextSize 16384|65536` · `-Mode instruct` (thinking off) · `-IdleSleepSeconds 0` (keep the model loaded) · `-Lan` (serve other PCs on your home network) · `-Fast` (bigger GPU batches for faster prompt reading; laptop-safe: half the CPU cores (4 to 8), LLM Cool plan and thermal governor stay on) · `-AllowBattery` (by default it refuses to start on battery and stops after 30 s unplugged) · `-KeepAwake` · `-ForRea` (64K context for REA's tools) · `-Recalibrate` · `-NoPowerPlan` · `-RemovePowerPlanOnExit` · `-MaxCommitGB -1` (auto-calculated RAM cap from free/total RAM; set `0` to turn off) · Killswitch: respects `SUITE_OFF.flag` / `GARLIC_MASTER_OFF`.

## Thermal zones

Laptops get hot, so the AI slows itself down instead of stopping. From 76 C a thermal governor pauses
llama-server for part of every second (up to 85 %), adjusting once a second. The GPU settles just under
76 C and requests keep being answered, only slower. Laptop fans wait for heat before they spin up, so for the first
45 s at the warn line it lets the GPU ride (it only acts at 3 C over), giving the fans time to ramp. The live line shows "slowed NN%". Nothing on the PC is
changed: no driver, clock, fan or power setting. The pause is an ordinary suspend of the suite's own server
process, which is always resumed.

The hard stop is now only a last-resort safety: 82 C or more for 10 s stops the server, waits until under
74 C, and restarts in cool mode if you passed `-AutoRelaunch` (START.bat does). The limits are lowered
automatically for cards that report a lower maximum temperature.

Under `-Lan`, other PCs can read `http://<laptop>:8080/thermal.json` with the key:
`{"temp_c":75,"pause_pct":30,"state":"slowing",...}`. During a hard stop the server is unreachable, so a
queue should send the job to another server instead of waiting.

## Not verified

* PrismML's documentation doesn't say whether its CUDA 12.4 build supports Pascal (sm_61). The first start
  runs a one-token test and stops with a clear message if it doesn't.
* These scripts were written without a Windows machine to run them on. Use the `-DryRun` switches first.
