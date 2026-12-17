# `garlic-queue` & `console-oracle` Safeguards & Memory Hardening (`apply_all_safeguards.py`)

`tools/apply_all_safeguards.py` is an atomic, idempotent, zero-dependency patcher that applies and verifies all UI memory-leak fixes, logging/disk rotation caps, PS3 softlock fixes, Xbox 360 archive/USB anti-brick guards, and `HypervisorExploitGuard` preflight checks across your local unified `garlic-queue` tree.

---

## 1. All 9 Patched Targets & Concrete Bugs Fixed

| Target File | Concrete Safeguards & Memory Fixes Applied |
| :--- | :--- |
| **`garlic_queue/dashboard_tab.py`** | 1. **Eliminates 8-second full card rebuild leak:** Keys widget lifecycle strictly on `(id, rank, title, machine_type)` and updates live temperatures/metrics/badges in place instead of destroying and recreating every card + recursive `wrap_labels()` every 8 s (~10,800 full rebuilds/day).<br>2. **Off-thread Tk fix:** Marshals `_run_wf()` status updates onto the main Tk thread via `frame.after(0, ...)`.<br>3. **Hidden-tab gate:** Pauses live HTTP/GVFS polling in `worker_loop()` whenever `outer.winfo_ismapped()` is `False`. |
| **`garlic_queue/models_tab.py`** | 1. **6-Card Pagination (`MAX_VISIBLE_CARDS = 6`):** Prevents mounting dozens of heavy `tk.Text` widgets simultaneously when many `[servers.*]` nodes are configured.<br>2. **8 KiB History Cap (`MAX_HISTORY_CHARS = 8192`):** Bounds inline answer history buffers per card.<br>3. **Hidden-tab gate:** Skips 3-second disk polling when `outer.winfo_ismapped()` is `False`. |
| **`garlic_queue/gui.py`** | 1. **500-Line Connect Log Cap:** `say()` trims oldest 100 lines past 500 lines instead of growing unboundedly.<br>2. **Bounded Undo (`maxundo = 128`):** Caps Tcl/Tk undo stacks on editable `text_box()` widgets.<br>3. **Collapsible Top Status Strip:** Caps pinned status rows to 6 by default with a `Show all (N) / Collapse rows` toggle so large fleets never push tabs off 768p/1080p screens.<br>4. **mtime-Keyed Job Metadata Cache (`_JOBS_META_CACHE`):** Avoids re-reading and parsing every finished job JSON on disk every 10 s. |
| **`garlic_queue/schedules_tab.py`** | 1. **Compact Schedule Metadata:** Strips the up-to-2-MB raw parsed JSON dict from `w["data"]`, keeping only the small control keys (`stop_file`, `test_file`, `install`, `state`, `every_seconds`, `updated`, `test`, `summary`).<br>2. **Hidden-tab gate:** Skips 5-second disk refreshes while hidden. |
| **`garlic_queue/consoles_tab.py`** | 1. **Clear Counter Fix:** Resets `state["log_lines"] = 0` when clicking **Clear**.<br>2. **Clean Thread Shutdown:** Binds `stop_event.set()` to `<Destroy>` so `status_loop()` exits cleanly.<br>3. **`HypervisorExploitGuard` Gate:** Runs fail-closed `console_usb_preflight_guard` before any Xbox 360 build/USB copy and updates `X360_LAYOUT` with `IPTVHaxx / DaTArrest` and `RGH/JTAG` Eject rules. |
| **`garlic_queue/logs.py`** | 1. **Debug Report Pruning:** Auto-prunes `debug-report-*.txt` files beyond the latest 10.<br>2. **Console Logger Rebind:** Closes and rebinds `garlic_queue_console` file handlers whenever `logs.setup()` switches folders. |
| **`garlic_queue/consoles.py`** | Adds `preflight_x360_usb()` delegating to `HypervisorExploitGuard` so CLI and GUI share the same RGH/JTAG/OS/EFI/root-hazard gate. |
| **`console-oracle/x360_usb_safety.py`** | 1. **Archive-Level Anti-Brick Gate:** Blocks `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, and stray root `default.xex` (`E71` hazard) inside extracted archives before writing any file.<br>2. **All `Default =` Lines Replaced:** Replaces every `Default =` entry in `launch.ini` rather than leaving duplicates behind.<br>3. **FAT32 `os.fsync()` + SHA-256 Read-Back:** Flushes and verifies SHA-256 on every write and copy. |
| **`console-oracle/ps3_oracle_core.py`** | 1. **PS3 Softlock Hardening (`MAIN_C_TEMPLATE`):** `static volatile int app_running = 1`, 200 ms bounded `wait_flip_bounded(200)` pumping `sysUtilCheckCallback()` so PS-button XMB overlay never deadlocks, 2-request / 100 ms network slice per loop turn, fatal `errno` exit in `client_close()`, `used == 0` guard in `serve_link()`, `watchdog` started only after `init_video()` succeeds, and full teardown (`free(rsx_host_mem)`, `sysUtilUnregisterCallback`, `memset(api_key, 0, ...)`).<br>2. **Zip Symlink Block:** Rejects symlink entries in `safe_extract_zip()`.<br>3. **Windows `E:\` Root Fix + `fsync` + SHA-256:** Allows removable Windows drive roots (`E:\`) while blocking `C:\`, `/`, EFI/OS drives, `XELL_FIRST`, and root `default.xex`, and writes CRLF `launch.ini`. |

---

## 2. How to Apply & Verify Locally

```bash
# 1. Preview all changes without touching any files
python3 tools/apply_all_safeguards.py /path/to/garlic-queue-clean

# 2. Apply atomically (creates .bak files in ../garlic-queue-clean-safeguard-backups)
python3 tools/apply_all_safeguards.py /path/to/garlic-queue-clean --apply

# 3. Verify idempotency (second run reports ALREADY_PATCHED on every file)
python3 tools/apply_all_safeguards.py /path/to/garlic-queue-clean --apply

# 4. Run strict syntax check, unit tests, and module discovery
cd /path/to/garlic-queue-clean
python3 -W error -m py_compile garlic_queue/*.py garlic_queue/builtin_modules/*.py console-oracle/*.py tools/*.py
python3 -W error::ResourceWarning -m unittest discover -s tests -v
bash garlic-queue.sh modules
bash garlic-queue.sh doctor
```
