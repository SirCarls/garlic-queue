# `garlic-queue` Master Console Softmod, Modules & Drive Unification Guide (Dec 2026)

This is the single consolidated reference covering:
1. Every supported console softmod (updated through **December 14, 2026**), including **WebKitty + nanoDNS v0.4**, **PS3 Frameshift v1.1.0**, and **Xbox 360 DaTArrest / IPTVHaxx**.
2. Every supported `garlic-queue` / `garlic_suite` module and strict silicon isolation boundary.
3. Exact steps to untangle your Google Drive folders and verify/download all external console dependencies locally using `tools/sync_deps_and_unify.py`.

---

## 1. Deep Dive on New December 2026 Hypervisor Exploits

### A. Xbox 360 — `IPTVHaxx` via `RBEnhanced/DaTArrest` (Dec 13, 2026) — **HIGH VALUE FOR `garlic-queue`**
* **What it is:** A **100%-reliable** software hypervisor exploit discovered by `lander` (with AI assistance) and integrated by `Emma / InvoxiPlayGames` (with `ihatecompvir`) into **`RBEnhanced/DaTArrest`** (*Rock Band Blitz* DTA scripting engine savegame exploit). It exploits a buffer overflow in the hypervisor's handling of legacy IPTV encryption keys across retail dashboards **6683–17559** (currently packaged for retail **17559**).
* **What it does:** On retail **2.0.17559.0**, launching *Rock Band Blitz* (full game or demo) loads **`/xell.bin`** from the FAT32 USB root and boots **XeLL Reloaded** — which automatically launches **`/xenon.elf`** (`xenon_oracle.elf32`).
* **Why it upgrades `garlic-queue` (`--on x360`):** Unlike probabilistic BadUpdate/ABadAvatar runs that occasionally stall and require power-cycling, **`IPTVHaxx` boots XeLL → `xenon.elf` with 100% reliability** and slightly faster startup. It does **not** add Corona/Winchester support to Peer Pressure, and it does **not** write to NAND/flash (completely non-persistent and resets on cold power-off).
* **Mandatory safety & reliability rules:**
  1. Connect **only 1 USB device** (your FAT32 exploit stick) when triggering.
  2. Delete the **Rock Band Blitz Library File** on all drives before running.
  3. Move any **Rock Band DLC** onto a separate external drive and leave it disconnected.
  4. **Motherboard XeLL rule still applies:** Verify `/xell.bin` matches your board (**`alex-free` `v0.993-d4f08b4`** on late **360 E Winchester** vs. official `v0.993` `xell-2f.bin` on Xenon–Corona).
  5. Keep `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, and stray root `default.xex` (`E71` risk) off the USB root.
  6. Keep **ABadAvatar v1.3-beta + XeUnshackle BETA v1.03** on a separate stick whenever you want DashLaunch, dashboard homebrew, or Read-Only NAND dumping (`Simple 360 NAND Flasher v1.5b` on Hold `X`).

### B. PlayStation 3 — `Frameshift` v1.1.0 by `sagemono` (Dec 2026) — **OPT-IN POWER-USER ONLY (DO NOT USE FOR ORACLE LOOPS)**
* **What it is:** A software **LV1 hypervisor write primitive** (`github.com/sagemono/Frameshift`, writeup `https://sage.derg.lol/2026/frameshift/`) triggered from an unprivileged application via a bug in the PS3 hypervisor's periodic tracer/profiler: after the first page, LV1 stops checking whether subsequent output pages still belong to your partition, allowing a 4-byte controlled write (+ 36 uncontrolled bytes) to physical memory to install an LV1 hypercall route.
* **Requirements:** Retail CEX PS3 on **4.93 with PS3HEN** (addresses hold unchanged across **4.55–4.93**; DEX/DECR requires recompiling header with `REAL=0x08000000`) with **syscalls 6 and 7 open**.
* **What it enables:** Volatile LV1 access on non-CFW PS3 Slims (`25xx`/`30xx`) and Super Slims (`CECH-4xxx`) without a BadWDSD RP2040 modchip — already detected by **`webMAN MOD 1.47.50h`** (`Frameshift implementation by @aomsin2526 & @sagemono`) for LV1 peek/poke, dynamic RSX overclocking on HEN, and full eMMC/flash dumping to FAT32 `usb000`.
* **CRITICAL SAFETY WARNING ("A miss is not free"):**
  * Frameshift is **probabilistic**: a failed launch faults LV1, triggers a **Syscon checkstop + livelock shutdown**, and **behaves identically to a YLOD** (requiring the physical power button). Nothing is written to storage and no hardware is damaged (it is not a real hardware YLOD), and nothing survives a full cold reboot.
  * **Impact on `garlic-queue`:** **Do NOT use Frameshift to run your PS3 Instruction Oracle (`ps3_oracle_main.c`).** Your PS3 oracle already runs 100% safely under normal GameOS on **HFW 4.93.1 + PS3HEN 3.6.0** (or **Evilnat 4.93 CFW**) with zero LV1 exploits and zero checkstop/fake-YLOD halts. Treat Frameshift strictly as a manual, opt-in power-user tool kept out of automated overnight runs.

---

## 2. Master Softmod Matrix Across All Supported Consoles (Dec 2026)

| Console (`garlic-queue` target) | Recommended 2026 Softmod | Firmware & USB Format | Persistence & Network | `garlic-queue` Role & Silicon Boundary |
| :--- | :--- | :--- | :--- | :--- |
| **PS4** (`ps4`)<br>Fat `CUH-10xx–12xx`<br>Slim `CUH-20xx–22xx`<br>Pro `CUH-70xx–72xx` | **ArabPixel/WebKitty** (`wobkot` + Lapse / Afterglow) + **GoldHEN `2.4b18.14`** (`14.02`) / **`2.4b18.13`** (`14.00`) + **`drakmor/nanoDNS v0.4`** (Primary DNS `127.0.0.1`)<br>*(Coexists with VUE After Free `<=13.00` & BD-JB Lapse `1.2` `<=13.00`)* | **FW `9.00–14.02`** (stay on `9.00`/`11.00` if already there; never `>14.02`; not PS5)<br>**USB:** **exFAT** (2× `.pkg` free HDD peak) | RAM-only tethered (survives Rest Mode with GoldHEN Rest Mode Support + Keep App Suspended); `:8080` LLM, `:8082` helper, `:2121` 1-stream FTP, `:8088` optional local WebKitty host | Offline LAN LLM (`Garlic LLM v1.22` stock or custom `GRLCCST01` + `PORTMODEL` side-loaded 9B/27B) + standalone Jaguar `x86_64` oracle (`GRLO00001` `:8082`, yields when `:8080` busy) |
| **PS3** (`--on ps3`)<br>BC Phat, Non-BC Phat, Slim `20xx–30xx`, Super Slim `40xx–43xx` | **HFW `4.93.1`** (MD5 `d5b1f953972d0fbbba5981181d5dd086`) + **PS3HEN `3.6.0`** (`ps3xploit.me`) + **webMAN MOD `1.47.50h`** (`L1+X` Full edition; SHA-256 `ffffa4b5...7a8`) on all models; OR **Evilnat `4.93` CFW `[PEX]`** (eligible Fats/early Slims — double-dump + `PyPS3tools` verify before & after Flash Writer)<br>*(Optional manual-only: `sagemono/Frameshift v1.1.0`)* | **HFW `4.93.1`** or CFW `4.93`<br>**USB:** **FAT32 (MBR)** (`/PS3/UPDATE/PS3UPDAT.PUP` in rightmost front USB port) | HEN resets on full power-off or PS2 exit (**Enable HEN**; never enable FSM on HEN); CFW persistent; `:8080` oracle, `:80` `webMAN` probe (PS3-only), `:21` FTP (`1–2` streams) | Live 64-bit Cell PPU (`EM_PPC64`), Cell SPU (non-IEEE FTZ/RTZ), RSX GPU (`POST /rsx-test`, `POST /rsx-surface`), and read-only PS2 tier/GS/header check (`Not assessed` for live MIPS) |
| **Xbox 360** (`--on x360`)<br>Xenon, Zephyr, Opus, Falcon, Jasper, Trinity, Corona, **360 E Winchester** | **Oracle direct boot (100% reliable):** `RBEnhanced/DaTArrest` (**IPTVHaxx**, *Rock Band Blitz*) → `/xell.bin` → `/xenon.elf`<br>**Dashboard/NAND backup:** **ABadAvatar `v1.3-beta`** (fallback `vPB1.0`) + **XeUnshackle `BETA v1.03`** (SHA-256 `dfc8cbc8...792c`) + **Simple 360 NAND Flasher `v1.5b` RO** | **Dashboard `2.0.17559.0`**<br>**USB:** **FAT32** (format on 360; board-matched `xell.bin`; zero root flash/boot hazards) | Non-persistent RAM exploit (resets on cold power-off); trigger offline (Auto-Off disabled, Auto Sign-In off), plug wired Ethernet only after XeLL/Oracle loads | Live 32-bit PowerPC `CR0` / `XER[CA]` carry/borrow (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, `.` forms), `VMX128`, 256-byte `POST /exec-mem` |
| **PS2** (`ps2`)<br>Fat & Slim (`SCPH-9000x` BIOS `v2.30+`) | **FreeMCBoot (`mc0:`)** + **wLaunchELF** (`Configure OSDSYS... → Save CNF to MC0`); **`israpps/Funtuna-Fork`** (or BIOS-verified **OpenGate**) on `SCPH-9000x` | Retail PS2 BIOS + FMCB card<br>**USB:** **FAT32 (MBR)** (`mass0:/GARLIC_PS2/`) | Persistent on `mc0:`; Ethernet-free USB batch round-trip (`QUEUE_CHECK.ELF` + `MY_MOD.IRX` + `queue_batch.tsv` → `queue_results.txt`) | Physical Emotion Engine (`MIPS R5900` / `COP1` / `VU0–VU1` / `GS`) and IOP (`MIPS R3000A` `.IRX`) ground truth |
| **Original Xbox** (`xbox`)<br>`v1.0–v1.6b` | **ENDGAME** (dashboard Memory exploit) + **Rocky5 Softmodding Tool `v1.3.0`** + UnleashX *(remove leaking clock cap on `v1.0–1.5`, leave `v1.6/1.6b` intact; backup `E:\Backups\EEPROM`)* | Retail dash; `<= 4 GB` **USB 2.0/1.1** (`FATXplorer`) | Persistent on FATX HDD; built-in RJ-45 FTP (`UnleashX`) | `x86_32` Pentium III / x87 control words (`0x027F`, `0x007F`, `0x0E7F`, `0x037F`) & NV2A via `x87_eval` / `og_xbox_oracle.py` |
| **Host / Dedicated PC** (`pc_x86` / `--on pc`) | RAM-only (`tmpfs`) Linux USB temp boot or local daemon (`pc_oracle_min.c` `:8083`, `pc_oracle_core.c`, `x87_oracle.c`, `host_helper_8082.py` `:8082`) | Native Linux / Windows / macOS | Loopback `127.0.0.1` or RFC 1918 LAN; ephemeral on `tmpfs` | Native x87 / `SSE` / `AVX2` / `FMA3` / `MXCSR` / `EFLAGS` (reports Intel vs. AMD); optional Unicorn 2 / QEMU stamped `"Emulated — Hardware Not assessed"` |
| **Optional Fleet** (`PS5`, `Wii U`, `Switch`, `DC`, `N64`) | **PS5 `etaHEN`** (`3.00–12.70`, fetch non-expired build; `14.00+` has no exploit) + **`nanoDNS v0.4`** (`nanodns.elf`, SHA-256 `fcfb7d47...fc5`); **Wii U** (`.wuhb`), **Switch** (`.nro`) | Platform-specific verified packages via `garlic-queue deploy` | Private LAN / USB placement with magic-byte & anti-brick guards | Kept strictly isolated from PS4 Jaguar (`:8082`) and PowerPC/MIPS targets |

---

## 3. Supported `garlic-queue` Modules & Core Guardrails

* **Core Queue, Fleet & UI:** `garlic-queue.sh` / `garlic-queue.bat`, `gui.py`, `queue.py`, `pool.py`, `client.py`, `cli.py`, `consoles.py`, `consoles_tab.py`, `models_tab.py`, `schedules_tab.py`, `wiki.py`, `zimfile.py` (`auto_wiki_all_servers = true`, SMB/Kiwix updates), `askloop.py`, `mcp_server.py`, `workflow.py`, `workflow_hooks.py`, `next_step.py`, `app_oracle_toggle.py` (defaults to `Oracle OFF (Not assessed)`), dual killswitch (`MASTER_OFF` + `SUITE_OFF.flag`), and **100% raw-math passthrough** for `ORACLE_EXEC` jobs omitting `rigor`, `keep`, and `avoid`.
* **Built-In & Drop-In OOP Modules (`garlic_queue/builtin_modules/` or `modules/`):**
  * Standard: `calculator.py` (`CALC`), `logic.py` (`LOGIC`).
  * Decomp & Fleet: `golden_corpus.py` (`CORPUS`), `symbol_slicer.py` (`SYMSLICE`), `shader_auditor.py` (`SHADERAUDIT`), `diff_harness.py` (`DIFFGUARD`), `console_expand.py` (`CONEXPAND`), `asset_inspector.py` (`ASSETINFO`), `device_fleet_setup.py` (`FLEETSETUP`), `console_app_builder.py` (`APPBUILD`).
  * Portable Single-File Drop-Ins: `bitfield_struct_mod.py` (`BITSTRUCT`), `fixed_point_qmath_mod.py` (`QFIXED`), `ps3_elf_nid_mod.py` (`PS3NID`), `ps2_vif_gif_mod.py` (`PS2PKT`), `x360_ppc_idiom_mod.py` (`PPCIDIOM`), `tsv_batch_planner_mod.py` (`TSVPLAN`), `universal_zim_router_mod.py` (`ZIMROUTE`), `recomp_pipeline_mod.py` (`RECOMPPIPE`), `custom_model_porter_mod.py` (`PORTMODEL`).
  * **New Safe PS4 Exploit & DNS Modules:** `ps4_webkitty_host_mod.py` (`WEBKITTY`, private-LAN `:8088` read-only self-host, zero flash writes) and `ps4_nanodns_guard_mod.py` (`NANODNS`, pinned v0.4 SHA-256 verification, `127.0.0.1` fail-closed `nanodns.ini` audit, non-destructive USB staging).
* **Console Builders & Architecture Helpers:** `ps4_pkg_builder.py` (`GRLCCST01` / `GRLO00001`), `ps4_pkg_creator_gui.py`, `ps4_helper_8082.py`, `ps4_separate_helper.py`, `ps4_wiki_relay.py` (`:8091`), `badavatar_unshackled_builder.py`, `x360_usb_safety.py`, `x360_ordinals.py`, `rexglue_helper.py`, `tex_vertex.py`, `abi_mapper.py`, `ps3_oracle_core.py`, `ps3_spu_oracle.py`, `ps3_spu_exec_mem.py`, `ps3_elf_nid.py`, `ps3_rsx_gpu.py`, `ps2_decomp_helper.py`, `og_xbox_oracle.py`, `native/x87_oracle.c`, `pc_oracle_min.c` (`:8083`), and `windows-llm-server/` + `linux-llm-server/`.

---

## 4. Untangling Your Google Drive Layout & Downloading All Dependencies Locally

Your Drive currently splits `garlic-queue` across five folders:
1. **`garlic-queue-github-release/`** — **Canonical GitHub-ready release tree** (holds `garlic-queue-github-release.zip`, `garlic-queue-portable-dropin-modules-v1.zip`, `garlic-queue-ps4-webkitty-nanodns-modules-v1.zip`, `garlic-queue-master-docs-and-dep-sync-v1.zip`, latest 18-section `GUIDE.txt`, and `README.md`).
2. **`garlic-llm-github-custom-fork/`** — Keep strictly separate for PS4 C/OpenCL fork source & `.pkg` builds (`GRLCCST01`).
3. **`Ps4-llm-helpers/garlic-queue-release/`**, **`Garlic-queue-v42/`**, **`garlic-queue-app/`**, **`Ps4-llm-helpers/garlic-queue-blueprints/`** — Legacy/parallel snapshots containing `.docx`-exporting Google Docs, duplicate `ps4_pkg_builder.py`, nested `to_delete/`, and unpatched `tests/test_ps4_helper_8082.py` (bare import and non-example LAN IP). Archive these once merged locally.

### Run Local Unification, Dependency Check/Download & Full Verification
```bash
# 1. Dry-run merge of all downloaded zip drops into one clean local tree
python3 tools/sync_deps_and_unify.py unify   --downloads ~/Downloads/garlic-drive-zips   --target ~/garlic-queue-clean   --quarantine ~/garlic-queue-quarantine

# 2. Apply merge (extracts cleanly & moves any .docx/.bak/to_delete outside repo)
python3 tools/sync_deps_and_unify.py unify   --downloads ~/Downloads/garlic-drive-zips   --target ~/garlic-queue-clean   --quarantine ~/garlic-queue-quarantine --apply

# 3. Check all external console dependencies (and download pinned direct-URL assets)
python3 tools/sync_deps_and_unify.py deps --deps-dir ~/garlic-console-deps
python3 tools/sync_deps_and_unify.py deps --deps-dir ~/garlic-console-deps --download
# (Add --include-opt-in ONLY if you manually want PS3 Frameshift v1.1.0 listed)

# 4. Run local patchers, build hygiene, strict compile, unit tests & module check
cd ~/garlic-queue-clean
python3 tools/finish_6_patches.py --dry-run
python3 tools/finish_6_patches.py
python3 tools/wire_workflow_hooks.py
python3 tools/check_build.py
python3 -W error -m py_compile garlic_queue/*.py garlic_queue/builtin_modules/*.py tools/sync_deps_and_unify.py
python3 -W error::ResourceWarning -m unittest discover -s tests -v
bash garlic-queue.sh modules
bash garlic-queue.sh doctor
```
