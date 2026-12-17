# Garlic Universal Decompilation, Oracle & Fleet Dashboard Suite (v4.0 — Pure Markdown)

> **100% Pure Markdown (`.md`) — Zero `.docx` conversions, Zero Stubs, Zero Hard-Coded Project Paths, Zero Secrets.**

## 1. Companion Production Archive
- **File:** `garlic_universal_decomp_suite_v4_dashboard.zip` (inside `garlic-queue-release/08-UNIVERSAL-DECOMP-SUITE-OOP`)
- **Zero-PATH Execution:** Always launch via `python3 -I garlic_run.py <module>` or the one-click desktop scripts (`scripts/linux/launch_dashboard.sh` / `scripts/win/launch_dashboard.bat`).

## 2. What Was Added & Fixed in v4.0 (Full Review of Your Drive + Requirements)
1. **7-Tab Operator Dashboard GUI + Overhauled Terminal (`garlic_suite/gui/dashboard_app.py`):**
   - Pinned red **✖ EMERGENCY MASTER OFF** bar across every tab (`GARLIC_MASTER_OFF` sentinel + RAM key scrubbing).
   - **Live Fleet Online Counter & Overhauled Status Symbols:** `● READY`, `◐ BUSY (1/4 slots)`, `▲ WARM (77°C)`, `❄ COOLING`, `○ OFFLINE (Not assessed)`, `⬚ PLANNED`, `◈ USB STAGED`, `✖ MASTER OFF`.
   - **Overhauled Ask AI Tab:** Think Harder toggle, Host Wikipedia/StackOverflow Clarification toggle (works for **both** PS4 Garlic-LLM and Laptop/LAN LLMs!), Hardware Oracles toggle, Extended & Private Modules toggle, and 4K PS4 safety budget awareness.
   - **Overhauled Terminal Tab:** Filterable (`ALL`/`SYSTEM`/`LLM`/`ORACLE`/`QUEUE`/`DEPLOY`/`THERMAL`/`ERR`), memory-capped 2,000-line ring buffer (safe on <=8 GB DDR4), automatic `Bearer`/`X-API-Key` secret scrubbing, and Debug Report export.
2. **Offline Automatic Workflow for COD3 or Any Project (`garlic_suite/ops/offline_workflow.py`):**
   - Generic, checkpointed, resumable 5-stage offline pipeline (`xbox360_rexglue_ppc`, `ps3_cell_spu`, `ps2_ee_vu`, `generic_x86_arm64`) — pick your local project folder via GUI Browse button.
   - Runs static binary/engine/crypto triage + `<=1,500`-token slicing on your **Laptop**, distributes offline LLM naming/review across your **Laptop + PS4 Garlic-LLM** (with host `.zim` clarification), routes 64-bit Cell PPU/SPU checks to your online **PS3**, and strictly holds Xbox 360 32-bit `CR0`/`XER[CA]`/VMX128 checks as **`Not assessed`** until your Xbox 360 is online (never substituting PS3 64-bit!).
   - Exports a pure `.md` Handover Card and preserves 100% raw-math passthrough.
3. **Reviewed & Upgraded Laptop/PC Local LLM Scripts (`local_llm_installer.py`, `scripts/llm_server/`):**
   - **Dedicated GPU + Integrated Graphics (iGPU) + RAM + Cooling Safety:** Supports NVIDIA CUDA, AMD Vulkan, Intel/AMD iGPU Vulkan (strict `<=45%` shared-RAM `-ngl` ceiling to prevent display-driver crashes/OOM), and CPU-only mode.
   - **Fixed Non-NVIDIA Laptop Thermal Monitoring:** `start_laptop_llm_linux.sh` now polls BOTH `nvidia-smi` AND `/sys/class/hwmon/hwmon*/temp*_input` + `/sys/class/thermal/thermal_zone*/temp` (fixing the old `linux-llm-server/start.sh` gap on AMD/Intel laptops!).
   - **GUI Folder Path Picker:** Validates spaces, quotes, Unicode, UNC shares (`\\NAS\models`), long paths, WSL `/mnt/x/`, and blocks Windows reserved device names (`CON`, `NUL`, `AUX`, `COM1..9`, `LPT1..9`).
4. **Unbounded Fleet + Same-Console Multi-Instance Conflict Guard (`fleet_manager.py`):**
   - Zero limit on how many LLMs or Oracles you add.
   - Prevents conflicts when running multiple consoles of the same type (e.g. `ps4_1` + `ps4_2`, `ps3_1` + `ps3_2`, `x360_1` + `x360_2`): auto-assigns unique node IDs, unique local relay ports (`18100+`), isolated slot lock prefixes, and blocks duplicate `(IP, port)` collisions.
5. **Remote Ethernet App Deployment (All Ethernet Consoles) + Double-Checked Bad Update/XeUnshackle (`remote_deploy.py`):**
   - Safe, dry-run-first, RFC 1918 LAN-only FTP updater covering **Xbox 360** (`.xex`/`.elf` with strict root `default.xex` E71 blocker), **PS3** (`.pkg` `:21`), **PS4** (`.pkg`/`.elf` `:2121`), **PS5** (`.elf`/`.pkg` `:2121`), **PS2** (Slim/Phat Network Adapter `:21` + FAT32 MBR USB fallback), **Original Xbox** (`.xbe` `:21`), **Wii U** (`.wuhb` `:21`), and **Switch** (`.nro` `:5000`).
   - Verified **ABadAvatar v1.3-beta + XeUnshackle v1.03** pre-flight USB auditor (`Xbox360BadUpdateVerifier`) catching E71 root `default.xex`, NAND flash hazards, missing `BadUpdatePayload/`/`Content/`, and Winchester 360 E vs `v0.993` `xell-2f.bin` selection.
6. **SMB / Network Drive `.zim` Manager & New-Dump Update Checker (`zim_updater.py`):**
   - 3-second bounded timeout probe so sleeping SMB/UNC NAS shares never hang the GUI.
   - Checks official Kiwix primary + 4 backup mirrors for newer `YYYY-MM` Wikipedia (any language) and StackOverflow/StackExchange dumps and downloads atomically via `.part` with Master OFF mid-download abort.
7. **Extended + Private Modules Loader (`garlic_suite/modules/module_loader.py`):**
   - Loads all 15 built-in drop-in `garlic-queue` OOP plugins plus any local private/non-release `.py` modules from a user-selected folder (e.g., your local `Private_non-release-scripts/modules`), while keeping private modules strictly excluded from public release packages.

## 3. Quick Start (Linux & Windows)
```bash
unzip garlic_universal_decomp_suite_v4_dashboard.zip && cd garlic_universal_decomp_suite_v4_dashboard

# 1. Open the 7-Tab Operator Dashboard GUI
./scripts/linux/launch_dashboard.sh        # Linux / macOS
scripts\win\launch_dashboard.bat           # Windows

# 2. Run all sweeps, regression baselines, 30 unit/integration tests, and all 4 C99/C11 self-tests
./scripts/linux/run_all_sweeps.sh          # or scripts\win\run_all_sweeps.bat

# 3. Preview or install the 15 built-in OOP plugins into your local garlic-queue-release clone
python3 -I tools/install_into_garlic_queue.py /path/to/garlic-queue-release
python3 -I tools/install_into_garlic_queue.py /path/to/garlic-queue-release --execute
```
