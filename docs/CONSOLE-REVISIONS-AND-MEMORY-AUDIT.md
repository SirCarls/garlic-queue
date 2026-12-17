# Complete Console Sub-Revisions & Memory Audit (`garlic-queue` + All Homebrew Apps)

This audit covers:
1. **Every retail hardware revision and sub-revision** across Xbox 360, PS3, PS4, PS2, Original Xbox, and PS5 for every exploit in `garlic-queue`.
2. **Concrete memory problems found directly in `garlic-queue`'s live Python GUI/logging code** (`gui.py`, `models_tab.py`, `dashboard_tab.py`, `schedules_tab.py`, `consoles_tab.py`, `logs.py`) and **every console homebrew application** (`ps3_oracle_main.c`, `x360_oracle_main.c`, `GRLCCST01` PS4 Garlic LLM, PS2 `QUEUE_CHECK.ELF` / `.IRX`, Original Xbox `.xbe`).

---

## 1. All Console Revisions & Sub-Revisions Matrix

### A. Xbox 360 (Retail Dash `2.0.17559.0` — `IPTVHaxx/DaTArrest`, `ABadAvatar v1.3-beta`, `XeUnshackle v1.03`, `RGH`/`JTAG`)
* **Xenon / Elpis** (Phat, no HDMI, 12V 16.5A, 16 MB NAND): Official XeLL v0.993 (`xell-2f.bin`); early RROD/CPU-cap risk; hardmod = JTAG (`<=7371`) / EXT_CLK / RGH1.2.
* **Zephyr_A / Zephyr_B** (Phat, HDMI + HANA, 12V 16.5A, 16 MB NAND): Official XeLL v0.993 (`xell-2f.bin`); early 90nm GPU RROD risk.
* **Opus** (Phat service board, no HDMI, 12V 14.2A, 16 MB NAND): Official XeLL v0.993 (`xell-2f.bin`).
* **Falcon v1 (early low-Tg) / Falcon v2 (fixed Rhea)** (Phat, HDMI, 12V 14.2A, 16 MB NAND): Official XeLL v0.993 (`xell-2f.bin`); JTAG/RGH1.2/RGH3 on hardmodded units.
* **Jasper v1 (16/256/512 MB Big-Block) & Tonasket / Kronos (Jasper v2)** (Phat, HDMI, 12V 12.1A): Gold-standard reliability; official XeLL v0.993 (`xell-2f.bin`, NEVER Winchester XeLL); dump 64 MB minimum on 256/512 MB BB NANDs using Read-Only Flasher v1.5b.
* **Trinity** (360 S, 12V 10.83A, 16 MB NAND + optional removable 4 GB USB MU): Official XeLL v0.993 (`xell-2f.bin`); keep 1-USB rule active for DaTArrest.
* **Corona v1 / v3 (Waitsburg) / v5 (Stingray 360 E)** (12V 9.6A, **16 MB NAND**, E MFR before ~2014-08-14): Official XeLL v0.993 (`xell-2f.bin`, Corona HDMI); Peer Pressure NOT supported.
* **Corona v2 / v4 (Waitsburg) / v6 (Stingray 360 E)** (12V 9.6A, **4 GB onboard eMMC**): Official XeLL v0.993 (`xell-2f.bin`). **SEVERE WEAR HAZARD:** 4 GB eMMC wears out and bricks consoles — NEVER write logs, saves, or oracle files to onboard `Mu0:`; use FAT32 USB only.
* **Winchester** (Late 360 E, MFR ~2014-08-14+, bare-die XCGPU, 16 MB or 4 GB eMMC): **Requires `alex-free` XeLL `v0.993-d4f08b4`** (official 2021 XeLL black-screens); NO RGH/JTAG/Peer Pressure; on 4 GB eMMC units NEVER write to onboard MU.
* **Already-hardmodded RGH/JTAG rule (ALL boards):** NEVER run IPTVHaxx/BadUpdate/ABadAvatar — boot native XeLL via **Eject**, and NEVER leave `updflash.bin`/`updxell.bin` on USB root (XeLL auto-flashes them without asking!).

### B. PlayStation 3 (Every Phat, Slim & Super Slim Motherboard)
* **BC Phat NAND — `CECHA` (`COK-001` full EE+GS), `CECHB` (`COK-001` no Wi-Fi), `CECHC`/`CECHE` (`COK-002` partial GS):** 256 MB NAND (`metldr`). Full CFW (`Evilnat 4.93 [PEX]` — select **NAND**, double-dump + `PyPS3tools`) OR HFW `4.93.1` + PS3HEN `3.6.0`. 90nm RSX YLOD thermal sensitivity.
* **Non-BC Phat NAND — `CECHG` (`SEM-001`, 90nm RSX):** 256 MB NAND (`metldr`). Full CFW — MUST select **NAND** (not NOR!).
* **Phat NOR — `CECHH` (`DIA-001` 90nm), `CECHJ/K` (`DIA-002` 65nm), `CECHL/M/P/Q` (`VER-001` 65nm):** 16 MB NOR (`metldr`). Full CFW (`NOR` in Flash Writer) OR PS3HEN `3.6.0`.
* **Early Slim CFW-Eligible — `CECH-20xx` (`DYN-001` 65nm), `CECH-21xx` (`SUR-001` 40nm), early `CECH-25xx` (`JTP-001`/`JSD-001`, MinVer `<= 3.56`, `metldr`):** 16 MB NOR. **MUST run MinVerChk on `CECH-25xx`** — NEVER flash CFW on `>= 3.60` (`metldr2`) and NEVER use `9.99` downgrader on `3.56`.
* **Late Slim HEN-Only — Late `CECH-25xx` (`MinVer >= 3.60`, `metldr2`) & `CECH-30xx` (`KTE-001`, 40nm, `metldr2`):** HFW `4.93.1` + PS3HEN `3.6.0` + `webMAN MOD 1.47.50h` (optional hardware BadWDSD RP2040 qCFW).
* **Super Slim NOR — `CECH-40xxB/C` (`MSX`/`MPX` 40nm), `CECH-42xxB/C` (`NPX`/`PPX` 28nm), `CECH-43xxB/C` (`PQX`/`RTX`/`REX` 28nm):** HFW `4.93.1` + PS3HEN `3.6.0` + `webMAN MOD 1.47.50h` (`CECH-43xx` 28nm is coolest/lowest power for 24/7 oracle runs).
* **Super Slim 12 GB eMMC — `CECH-40xxA` / `42xxA` / `43xxA`:** Tiny 12 GB flash (no internal HDD by default) — **NEVER stage large PKGs or Frameshift eMMC dumps to internal flash**; always dump to FAT32 MBR `usb000`.
* **Frameshift v1.1.0 universal rule:** NEVER run on CFW or BadWDSD qCFW; NEVER use for `garlic-queue` PS3 oracle loops; NEVER write NOR/NAND/eMMC/CFW/FSM; perform a **full cold power-off** to clear the soft-reboot `"BadWDSD detected"` illusion.

### C. PlayStation 4 (Fat, Slim & Pro Sub-Revisions — FW `4.50–14.02`)
* **PS4 Fat — `CUH-10xx` (`SAA-001`, 16×512 MB GDDR5), `CUH-11xx` (`SAB-001`), `CUH-12xx` (`SAC-001`, cooler 8×1 GB GDDR5):** SATA II + **2.4 GHz Wi-Fi only** (wired Gigabit Ethernet required for 4.5–26.8 GiB pushes). ~5.0 GiB GPU + 512 MiB `/dev/dmem0`.
* **PS4 Slim — `CUH-20xx` (`SAD`), `CUH-21xx` (`SAE`), `CUH-22xx` (`SAF`):** 16nm FinFET (~75–85 W, coolest base node), SATA II + 5 GHz Wi-Fi; same ~5.0 GiB + 512 MiB `/dev/dmem0` memory map.
* **PS4 Pro — `CUH-70xx` (`NVA`, loud blower), `CUH-71xx` (`NVB`), `CUH-72xx` (`NVG`, quietest):** SATA III, 36 CUs, **+640 MiB direct GPU RAM** (`ext_own_open`, no `/dev/dmem0` fragility) + 1 GB DDR3 OS offload. Use 36/25/20/18 CU thermal profiles on `CUH-70xx`; FW 9.00 Pro shows harmless `CE-34878-0` on 27B exit.

### D. PlayStation 2 (All Fat & Slim BootROM Sub-Revisions)
* **Protokernel JP Fats — `SCPH-10000` / `15000` / `18000` (ROM 1.00–1.01):** Require Protokernel-aware FMCB (`18000` supports OpenTuna).
* **Standard Fats — `SCPH-3000x` / `3500x` / `3900x` / `5000x` (BIOS 1.10–1.90):** Standard FreeMCBoot (`mc0:`) or FHDB; `mass0:/GARLIC_PS2/QUEUE_CHECK.ELF` on FAT32 MBR USB.
* **Early Slims — `SCPH-7000x` / `7500x` / `7700x` / `7900x` & early `SCPH-9000x` (`8A`/`8B`/some `8C`, BIOS `<= 2.20`):** Standard FreeMCBoot (`mc0:`). (`7500x+` emulates IOP via Deckard PPC.)
* **Late Slims — `SCPH-9000x` (`8C`/`8D`/`9x`/`0x`/`1x`, BIOS `2.30+`):** Standard FMCB autoboot is patched — use **FunTuna-Fork**, **OpenTuna**, or the Dec 2026 **OpenGate** standard memory-card installer; never delete the invisible trigger icon on `mc0:`.

### E. Original Xbox (`v1.0–1.6b`) & Optional PS5 (`CFI-10xx–71xx`)
* **OG Xbox `v1.0` / `v1.1`:** 1024 KB TSOP, Conexant encoder, 12-pin AT PSU (`v1.0` GPU fan + USB daughterboard + cracking AC solder). **Remove leaking clock cap!**
* **OG Xbox `v1.2` / `v1.3` / `v1.4` (`v1.5` does not exist):** 256 KB TSOP, 20-pin ATX PSU (`v1.2–1.3` Conexant, `v1.4` Focus). **Remove leaking clock cap & inspect 3300µF VRM caps!**
* **OG Xbox `v1.6` / `v1.6b` (`1.6b` = Hynix RAM):** Xcalibur encoder, Xyclops read-only ROM (**NO TSOP**), white 20-pin 1.6-only PSU. **NEVER remove clock cap without replacing it (console will NOT power on!).** Softmod all revisions via **ENDGAME + Rocky5 v1.3.0** (`<= 4 GB` USB 2.0/1.1 + `FATXplorer`) and backup `E:\Backups\EEPROM`.
* **PS5 (`CFI-10xx/11xx/12xx` Fat, `CFI-20xx/21xx` Slim, `CFI-70xx/71xx` Pro):** FW `3.00–12.70` (`etaHEN` non-expired build + `nanoDNS v0.4` `nanodns.elf` `<= 13.60`); FW `14.00+` unexploited.

---

## 2. Concrete Memory Audit: `garlic-queue` Desktop App & Logging (Verified in Live Code)

| File / Area | Concrete Memory / Leak Bug Found | Impact Over 24h+ or Large Fleets | Concrete Fix |
| :--- | :--- | :--- | :--- |
| **`dashboard_tab.py`** (`_render_snapshot`, `_run_wf`, `worker_loop`) | 1. `llm_sig` includes volatile `metrics`/`used` strings (temps/counts), causing `for w in llm_box.winfo_children(): w.destroy()` + full card rebuild + recursive `wrap_labels(frame)` every **8 seconds** (~10,800 full widget teardown/rebuilds/day -> Tcl/Tk heap fragmentation).<br>2. `_run_wf` calls `handoff_msg.set(...)` directly from a background thread (Tk thread-safety violation).<br>3. `worker_loop` polls live HTTP/GVFS even when Dashboard is hidden. | High RSS growth & random Tk crashes on long runs | Key widget creation ONLY on `(id, rank)` list; update existing `StringVar`/Labels in place; marshal `_run_wf` message via `frame.after(0, ...)`; pause live probes when `not frame.winfo_ismapped()`. |
| **`models_tab.py`** (`make_panel`, `refresh`) | 1. **Zero cap/pagination on displayed models:** mounts a full `tk.Frame` + live `tk.Text(height=7)` widget for *every* `[servers.*]` simultaneously.<br>2. Runs `refresh()` every **3 seconds** even when tab is hidden (`winfo_ismapped()` unchecked), performing `fleet.fleet_summary()` & `server_activity.load()` disk I/O on the **main Tk thread**.<br>3. Stores duplicate full answer history strings in `text._shown` + Tcl widget buffer. | High RAM & UI stutter with 6+ models | Paginate or collapse to **<= 6 visible model cards** (expand selected card's `tk.Text` on click); skip refresh when hidden; move disk reads off-thread; cap history preview to last 5 entries / 8 KiB. |
| **`gui.py`** (`say()`, `helper_rows`, `text_box()`, `jobs_snapshot()`) | 1. `say()` appends to Connect `status` `tk.Text` forever (zero line cap).<br>2. Editable `text_box()` sets `undo=True` with **unlimited `maxundo`** (Ask prompt + Dashboard inbox).<br>3. Top status strip (`helper_rows`) pins **every** server & console row permanently above all tabs (unbounded height + destroys/recreates console rows when new servers appear).<br>4. `jobs_snapshot()` runs `store.all()` (parsing EVERY job JSON on disk) every 10 s and per log line. | Unbounded text/undo RAM, clipped UI on 768p/1080p screens, high disk/heap churn on large job folders | Cap `say()` at 500 lines; set `maxundo=128`; make top status strip collapsible (default 1-line summary, max 6 rows expanded); cache finished job metadata by mtime instead of re-reading all JSONs. |
| **`schedules_tab.py`** (`make_panel`, `show`) | Mounts **2 `ttk.Treeview` + 1 `tk.Text(height=10)`** per watched schedule simultaneously, polls every **5 s** even when hidden, reads up to **2 MB JSON** synchronously on the Tk main thread, and retains full 2 MB parsed `w["data"]` dict in RAM per card. | 2+ MB retained RAM per schedule + UI freezes | Skip refresh when hidden; move `read_status()` off-thread; retain only compact displayed fields (not raw 2 MB JSON dict). |
| **`consoles_tab.py`** (Legacy 4-subtab vs. 2-Pane Studio) | 1. **Legacy 4-subtab (`garlic-queue-app`):** double-nested scroll canvases (`scroll_area` inside 4 `ttk.Notebook` pages inside `scroll_area`), **unbounded** `lines`/`statuses` queues, polls even when hidden.<br>2. **New 2-pane (`garlic-queue-release`):** much cleaner (bounded queues + 1,500-line terminal + `winfo_ismapped()`), **bug:** `Clear` button empties `log` without resetting `state["log_lines"] = 0`, and `status_loop` lacks a shutdown event. | Legacy queues can grow unbounded during long builds; 2-pane trims early after Clear | Standardize on 2-pane `consoles_tab.py`; reset `state["log_lines"] = 0` on Clear; add `stop_event` on window close; cap backend `b.logs` in `ps3_oracle_core.py` to `collections.deque(maxlen=2000)`. |
| **`logs.py`** | Main + console logs properly rotate (`2 MB x 5` = 24 MB max). **Two minor leaks:** `debug-report-*.txt` files are never auto-pruned, and `console_logger()` never updates its file handler if `logs.setup()` switches folders. | Slow disk growth on repeated debug reports | Keep only last 10 `debug-report-*.txt` files; close/rebind `console_logger` handler inside `logs.setup()`. |

---

## 3. Concrete Memory Audit: All Console Homebrew Applications

* **PS3 Oracle (`ps3_oracle_main.c` — 256 MiB XDR / ~200 MiB GameOS, 256 MiB RSX VRAM):** Allocates **3 full main-RAM framebuffers** (`shadow_fb`, `shown_fb[0]`, `shown_fb[1]` = **~24.9 MiB** at 1080p) plus 2 VRAM buffers (~16.6 MiB) + 1 MiB RSX FIFO. Fits cleanly on boot, but add partial-allocation cleanup (`free` prior buffers if any `memalign` fails and fall back to direct VRAM blit), keep Activity Log strictly static **32 entries** (zero per-request `malloc`), and cap `webMAN MOD` to Standard/Lite if running extra VSH plugins.
* **Xbox 360 Oracle (`x360_oracle_main.c` / `libxenon` — 512 MiB Unified GDDR3):** Guard `reply()` against `/ops-list` (1,152 entries) exceeding `sizeof(c->out)` (return explicit HTTP `500` JSON or chunked stream instead of silent 0-byte `200 OK`), scrub `poll_pads()` stack struct, ensure lwIP TCP PCBs are closed on idle timeout / abort (`close_all_conns()`), and enforce DaTArrest's `0x40000` (256 KiB) `xell.bin` ceiling.
* **PS4 Custom Garlic LLM (`GRLCCST01` — 8 GB Unified GDDR5, ~5.0–5.8 GiB Usable):** Tightest budget in the fleet. Enforce lazy `rec_buf` (0 B when Voice Killswitch ON), `API_QUEUE_BYTES = 4 MiB` (max 8 queued), `<= 4 MiB` cap on optional PS4-native `.zim` cluster buffers (hard-disabled while `:8080` API is active), `append_only=True` in `askloop.py` (prevents KV-cache invalidation), `:8082` embedded helper zero-buffer yield when `:8080` busy, and automatic context down-cap (`9B -> 32K`, `27B -> 8K`) when `GET /garlic/memory` reports `ext_mem_mib == 0` on Base/Slim.
* **PS2 (`QUEUE_CHECK.ELF` + `MY_MOD.IRX` — 32 MiB EE RDRAM + 2 MiB IOP RAM + 4 MiB GS VRAM):** Stream `mass0:/GARLIC_PS2/queue_batch.tsv` line-by-line (fixed 4 KiB line buffer, never slurp full TSV into EE heap), flush results incrementally to `queue_results.txt`, and return `MODULE_NO_RESIDENT_END` from one-shot `.IRX` modules so 2 MiB IOP RAM is never fragmented or exhausted.
* **Original Xbox (`UnleashX` / `.xbe` — 64 MiB Unified DDR):** Keep any `.xbe` helper static footprint `< 8–16 MiB` (leave room for dashboard/FTP; `v1.6`/`1.6b` cannot be RAM-upgraded past 64 MiB).
