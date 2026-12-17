# Complete Novice Guide: PS4 (GoldHEN, VUE After Free & Garlic LLM v1.22), PS3HEN (All Models) & Xbox 360 Bad Update

This guide is written for someone starting from scratch with zero prior console modding or coding experience. It covers **PS4 (GoldHEN, VUE After Free, and Garlic LLM v1.22)**, **PS3HEN (all PS3 models)**, and **Xbox 360 Bad Update (USB-only, zero extra hardware)** with clear safety rules, model differences, edge cases, and verification steps.

## 1. Golden Rules Before You Touch Anything

- **Do not update past supported versions:** Check your console's current system software or dashboard version first, and never install a newer official update unless a guide explicitly tells you to. If your console is already on a lower supported version, stay where you are rather than updating unnecessarily.
- **Match the USB drive format to the console:**
  - **PS4 (Garlic LLM `.pkg` files):** Use **`exFAT`**. Standard `FAT32` drives cannot store single files larger than 4 GB, and Garlic LLM `.pkg` files range from 6.0 GB to 12.1 GB.
  - **PS3 (System Update / `HFW` / `PS3HEN`):** Use **`FAT32` with `MBR` (Master Boot Record)**. PS3 system update menus do not read `exFAT` or `NTFS`. *(Once HEN is running, homebrew file managers can read `NTFS` for large game files/ISOs, which is separate from updating the PS3 system.)*
  - **Xbox 360 (Bad Update / XeLL):** Use **`FAT32`**.
- **Understand power-off vs. persistence:** Software-only exploits and enablers reset if you fully power off or unplug the console (unless a supported Rest Mode/suspend option keeps it active on PS4). When that happens, you only re-run the enabler or exploit—you do **not** reinstall your apps.
- **Run patch, build, and test scripts locally on your computer:** If you use a local release folder that includes `tools/finish_6_patches.py`, run it locally along with `tools/check_build.py` and `unittest` rather than copying raw Python text from web previews.

## 2. PS4 Setup: GoldHEN, VUE After Free & Garlic LLM (v1.22)

Running **Garlic LLM (v1.22)** turns a PS4 into a private, offline AI assistant right on your console. Because a standard PS4 only runs official PlayStation Store software, you first enable homebrew with **GoldHEN** (via browser, USB `payload.bin`, or **VUE After Free**), then install Garlic LLM from a `.pkg` file.

### 2A. Which Garlic LLM v1.22 Package Should You Pick?

Each Garlic LLM v1.22 `.pkg` already has the AI model packed inside—pick one based on your storage space and how you plan to use it:

| **Package** | **Size** | **Speed (Base/Slim vs. PS4 Pro)** | **Best For** |
| --- | --- | --- | --- |
| `Garlic-LLM-9B-27B-1.22.pkg` | 12.1 GB | Switch between 9B and 27B in Settings | **Best default choice** if you have enough USB and PS4 space; lets you swap between fast chat and deeper reasoning |
| `Garlic-LLM-9B-1.22.pkg` | 6.0 GB | Up to 41 tokens/s (up to 60 tokens/s on Pro) | Fast everyday chat, voice replies in 9 languages, voice-to-text dictation, and running Python code |
| `Garlic-LLM-27B-1.22.pkg` | 6.8 GB | Up to 17 tokens/s (~20 tokens/s on Pro) | Harder math, coding, and reasoning (with Think mode); supports dictation, no voice replies or Python |

### 2B. Check Firmware & Block Accidental Updates

1. **Check your firmware version:** Go to **Settings -> System -> System Information** and check **System Software**. Supported versions are `9.00`, `9.04`, `11.00`, `11.52`, `12.00`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02` (including **VUE After Free -> GoldHEN** on `12.00`).
  - *Custom Multi-Model Fork (`GRLCCST01`):* `garlic-queue` also includes a 1-button **Custom Garlic LLM PKG Creator & FTP Delivery** flow that patches `garlic-llm-main`, builds `IV0000-GRLCCST01_00-GARLICCUSTOM0001.pkg` (isolated in `/data/garlic_custom/` so it never overwrites stock `PSAI*`), and sends it over 1-stream GoldHEN FTP (`:2121` -> `/data/pkg/`).
  - *Safety check:* If you are already on a lower supported version (such as `9.00` or `11.00`), stay on it—do not update to `14.02`, and never update past `14.02`.
2. **Disable automatic downloads:** Go to **Settings -> System -> Automatic Downloads** and uncheck all boxes (especially **System Software Update Files**).
3. **Block Sony's update servers with custom DNS:** Go to **Settings -> Network -> Set Up Internet Connection**, choose **Use Wi-Fi** or **Use a LAN Cable** -> **Custom**, leave IP/DHCP on **Automatic / Do Not Specify**, set DNS to **Manual** (`62.210.38.117` primary, `0.0.0.0` secondary), and keep MTU on **Automatic** and Proxy on **Do Not Use**.
  - *Verification:* PlayStation Store and PSN sign-in fail rather than downloading a system update.

### 2C. Load GoldHEN (Browser / USB `payload.bin` OR VUE After Free)

You can download GoldHEN from SiSTRo's shop at `https://ko-fi.com/sistro/shop` (paying is optional—`$0` works, and leaving a tip helps support SiSTRo's work).

- **Option 1 — Browser or USB `payload.bin`:**
  1. Open the PS4 **Internet Browser**, press **OPTIONS -> Settings**, and delete cookies and clear website data.
  2. Either visit an all-in-one browser host (such as `https://gamerhack.github.io/g2all/`), wait for caching to finish, reopen the browser, and launch **GoldHEN**—or format a USB drive as `exFAT`, rename `goldhen.bin` to `payload.bin` in the top-level (root) folder, plug it into the PS4, visit a compatible host for your firmware (such as `https://rawgame13g.github.io/` on `13.52`), wait for caching, and run GoldHEN.
  3. *Edge case:* A "There is not enough free system memory" popup is common with browser exploits—press **OK** and let it retry.
- **Option 2 — VUE After Free Exploit:**
  1. **Back up personal data first:** If your VUE After Free workflow includes a system backup/restore step, back up saves and captures first because restoring a system backup erases current data on the PS4.
  2. Stage the matching VUE exploit files per your release package (and place `payload.bin` in the top-level folder of an `exFAT` USB drive if loading from USB).
  3. Connect to your local network or hotspot and launch **PlayStation Vue** so the userland and kernel exploit chain runs.
  4. *Edge case:* If PlayStation Vue is sluggish or hangs, or if a kernel panic shuts down the PS4, power back on cleanly (waiting a moment if needed) and retry; if app cache is stale, reinstall the app/exploit data per your release steps.
- **Verify GoldHEN & Rest Mode:** Once **GoldHEN loaded** appears and **GoldHEN** shows up in **Settings**, enable **Update Blocker** and **Rest Mode Support** (plus **Keep Application Suspended** under **Settings -> Power Save Settings -> Set Features Available in Rest Mode**) so waking from Rest Mode keeps GoldHEN active.

### 2D. Install & Chat With Garlic LLM

1. Format a 16 GB+ USB drive as **`exFAT`** (this erases the drive) and copy your chosen `.pkg` file into the top-level (root) folder.
2. With GoldHEN active, plug the USB drive into the PS4, go to **Settings -> GoldHEN -> Package Installer** (or **Settings -> Debug Settings -> Game -> Package Installer**), pick the `.pkg` file, and press **X**.
3. Open **Garlic LLM** from the home screen and press **OPTIONS** to switch models (on the dual package), toggle Think mode or PS4 Pro mode, or enable **API / Web Chat** (port `8080`).
  - *Edge case:* Keep Garlic LLM open on screen while sending requests from a phone, browser, or `garlic-queue`, and note that the PS4 answers one request at a time (with up to 8 waiting).

## 3. PS3HEN Installation Guide (All PS3 Models)

**PS3HEN** works across **all PS3 models**—Original **Fat**, **Slim**, and **Super Slim**—and leaves core system flash untouched compared to full custom firmware on eligible models.

### Safety Checks Before Starting

- **USB Drive Format:** Format your USB drive as **`FAT32` with `MBR` (Master Boot Record)**—not `exFAT` or `NTFS` for PS3 system updates. *(Once HEN is active, homebrew file managers can read `NTFS` for large game files/ISOs, which is different from the `FAT32` system-update rule.)*
- **Firmware Match & Integrity:** Only install the Hybrid Firmware (`HFW`) package matching your target version, and verify checksums (`MD5` / `SHA-256`) if provided.

### Step-by-Step PS3HEN Setup

1. **Check your model & system version:** Check the model label on your PS3 (Fat, Slim, or Super Slim) and open **Settings -> System Settings -> System Information** to check **System Software**.
2. **Stage `HFW` on your `FAT32` (`MBR`) USB drive:** Create `/PS3/UPDATE/` (all uppercase) on your `FAT32` (`MBR`) USB drive and place the Hybrid Firmware file as `/PS3/UPDATE/PS3UPDAT.PUP`.
  - *Verification:* The file is at `PS3\UPDATE\PS3UPDAT.PUP` with no extra nested folders.
3. **Install Hybrid Firmware (`HFW`):** Plug the USB drive into the rightmost front USB port on your PS3, go to **Settings -> System Update -> Update via Storage Media**, select the update, and let the console reboot.
  - *Verification:* **System Information** shows the installed `HFW` version and the PS3 boots into the XMB home menu.
4. **Install PS3HEN & click "Enable HEN":** Run the PS3HEN installer for your `HFW` version to add **Enable HEN** under the XMB **Game** column, then launch **Enable HEN** whenever you want homebrew active.
  - *Edge case & verification:* **Enable HEN** appears under **Game**. Because PS3HEN is non-persistent, if you fully power off the PS3 (or exit a PS2 game that reboots the system), select **Enable HEN** again before opening homebrew or `.pkg` installers.

## 4. Xbox 360 Bad Update Guide (USB-Only, Zero Extra Hardware)

For a **zero-hardware, USB-only** setup (no opening the case, no soldering, and no modchip), **Bad Update** is the software-only exploit workflow on Xbox 360 dashboard `17559`. By contrast, **RGH / JTAG** requires hardware/soldering work, and **Peer Pressure** modifies NAND/hard drive security sectors and is restricted to supported motherboards rather than every revision (such as Winchester `360 E`).

### Alternate Xbox 360 Models & Critical Safety Rules

- **All boards vs. `360 E` (Winchester):** Xbox 360 revisions span **Xenon, Zephyr, Falcon, Jasper, Trinity, Corona**, and **Winchester (`360 E`)**. If your setup offers a **360 E** toggle or Winchester-compatible loader/binary option, select it on a `360 E` console.
- **Never keep unintended NAND flash files (`updflash.bin` or `updxell.bin`) on the USB root** unless you intentionally intend to flash NAND.
- **The stick builder does not format or wipe drives:** Format the USB drive as **`FAT32`** first (on the Xbox 360 under **Settings -> System -> Storage**, or on your computer).
- **Disconnect network & disable Auto Power-Off:** Disconnect from Xbox Live (unplug Ethernet / remove saved Wi-Fi networks) before running exploits, and turn off Auto Power-Off so the console does not power down mid-run.
- **Re-run after power-off & retry if stalled:** Bad Update is non-persistent and probabilistic—if a run freezes or stalls, power-cycle the Xbox 360 and try again, and re-run it after any full power-off.

### Step-by-Step Bad Update Setup (From Scratch, USB Only)

1. **Check dashboard `17559` & format USB as `FAT32`:** Go to **Settings -> System -> Console Settings -> System Info** to confirm dashboard `17559` (updating to `17559` first if older and using Bad Update), and format your USB stick as **`FAT32`**.
  - *Verification:* Dashboard shows `17559`, the USB stick is `FAT32`, and no `updflash.bin` or `updxell.bin` sits at the root.
2. **Stage Bad Update, demo files & `xenon.elf`:** Copy the required Bad Update stage files, payload (`default.xex`), demo path (`Content/0000000000000000/5841122D/000D0000/...`), and `xenon.elf` onto the `FAT32` USB drive in the exact layout expected by your package—without extra wrapper folders or conflicting top-level boot files (`kboot.conf`, `xenon.z`, or `vmlinux`).
  - *Verification:* Every required file is in its expected folder on the `FAT32` USB drive.
3. **Disconnect network, disable Auto Power-Off & run Bad Update:** Unplug Ethernet / remove Wi-Fi networks, turn off Auto Power-Off, plug the `FAT32` USB stick into the Xbox 360, launch the exploit entry point (such as **Rock Band Blitz**), and wait for the stages to complete.
  - *Edge case & verification:* Watch the console's indicator lights and progression as the stages complete and launch your payload or `xenon.elf`. If it stalls, power-cycle and retry. When using `garlic-queue`'s console oracle, remember that PS3 runs in 64-bit mode whereas Xbox 360 games depend on 32-bit-mode `CR0` and carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and record forms ending in `.`), so pass `--on x360` when those flags or carries matter.
