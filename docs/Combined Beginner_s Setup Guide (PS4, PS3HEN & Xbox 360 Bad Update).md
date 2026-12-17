# Combined Beginner's Setup Guide: PS4 (GoldHEN, VUE After Free & Garlic LLM v1.22), PS3HEN (All Models) & Xbox 360 Bad Update

This guide walks through setting up **Garlic LLM (v1.22)** on a PS4 (via **GoldHEN** or **VUE After Free**), installing **PS3HEN** on any PS3 model, and running **Bad Update** on an Xbox 360—written in plain language with safety checks and verification steps.

## Before You Start: Golden Rules for Beginners

- **Never rush updates:** Check your console's current system software or dashboard version first, and never update past supported versions.
- **Match the USB drive format to the console:**
  - **PS4 (Garlic LLM `.pkg` files):** Use **`exFAT`** (FAT32 cannot store files over 4 GB, and Garlic LLM `.pkg` files range from 6.0 GB to 12.1 GB).
  - **PS3 (System Update / `HFW` / `PS3HEN`):** Use **`FAT32` with `MBR` (Master Boot Record)**—PS3 system menus do not read `exFAT` or `NTFS` for standard updates.
  - **Xbox 360 (Bad Update / XeLL):** Use **`FAT32`**.
- **Know what resets on power-off:** Temporary or software-only exploits reset if you fully power off or unplug the console (unless a supported Rest Mode/suspend option keeps it active on PS4), so you only re-run the enabler or exploit—not reinstall your apps.
- **Apply local patches and verify before trusting code:** If you work from a local `garlic-queue-release` folder that includes `tools/finish_6_patches.py`, run the patcher, `tools/check_build.py`, and `unittest` locally rather than copying raw Python text from web previews.

## Part 1: PS4 Setup — GoldHEN, VUE After Free & Garlic LLM (v1.22)

Running **Garlic LLM (v1.22)** on a PS4 gives you a private, offline AI assistant on your console. Because a stock PS4 only runs approved PlayStation Store software, you first enable homebrew via **GoldHEN** (through the PS4 browser, USB `payload.bin`, or **VUE After Free**), and then install Garlic LLM as a `.pkg`.

### 1A. Pick Which Garlic LLM v1.22 Package to Download

Garlic LLM v1.22 includes the AI model inside each `.pkg` file:

| **Package** | **Size** | **Speed (Base/Slim vs. PS4 Pro)** | **Features & Best Fit** |
| --- | --- | --- | --- |
| `Garlic-LLM-9B-27B-1.22.pkg` | 12.1 GB | Switch between 9B and 27B in Settings | **Best default choice** if you have enough USB and PS4 storage space; lets you swap between fast chat and deeper reasoning |
| `Garlic-LLM-9B-1.22.pkg` | 6.0 GB | Up to 41 tokens/s (up to 60 tokens/s on Pro) | Fast everyday chat, voice replies in 9 languages, voice-to-text dictation, and running Python code |
| `Garlic-LLM-27B-1.22.pkg` | 6.8 GB | Up to 17 tokens/s (~20 tokens/s on Pro) | Stronger math, coding, and reasoning (with Think mode); supports dictation, no voice replies or Python |

### 1B. Check Firmware & Block Accidental Updates

1. **Check your PS4 firmware:** Go to **Settings -> System -> System Information** and check **System Software**. Supported versions are `9.00`, `9.04`, `11.00`, `11.52`, `12.00`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02` (including **VUE After Free -> GoldHEN** on `12.00`).
  - *Custom Fork Option (`GRLCCST01`):* Alongside stock Garlic LLM (`PSAI00001`), you can build and FTP-install the **Custom Multi-Model Garlic LLM Fork** (`GRLCCST01`, `/data/garlic_custom/`) via the 1-click PS4 Custom PKG Creator in `garlic-queue` (adds multi-model switching in PS4 Settings, Web UI, and `garlic-queue`, Voice/Mic Killswitch, built-in `x86_64` oracles, and private-LAN console probe).
  - *Edge case:* If you are already on a lower supported firmware (such as `9.00` or `11.00`), stay on it—do not update to `14.02`. Never update past `14.02`.
2. **Turn off automatic downloads:** Go to **Settings -> System -> Automatic Downloads** and uncheck every box (especially **System Software Update Files**).
3. **Block Sony's update servers with DNS:** Go to **Settings -> Network -> Set Up Internet Connection**, choose **Use Wi-Fi** or **Use a LAN Cable** -> **Custom**, set IP/DHCP to **Automatic / Do Not Specify**, set DNS to **Manual** (`62.210.38.117` primary, `0.0.0.0` secondary), and leave MTU on **Automatic** and Proxy on **Do Not Use**.
  - *Verification:* PlayStation Store and PSN sign-in fail rather than downloading a system update.

### 1C. Enable GoldHEN (Browser / USB `payload.bin` OR VUE After Free)

You can download GoldHEN from SiSTRo's shop at `https://ko-fi.com/sistro/shop` (paying is optional—`$0` works, and leaving a tip supports SiSTRo's ongoing work).

- **Option 1 — Browser or USB `payload.bin`:**
  1. Open the PS4 **Internet Browser**, press **OPTIONS -> Settings**, and delete cookies / clear website data.
  2. Either visit an all-in-one browser host (such as `https://gamerhack.github.io/g2all/`), let it finish caching, reopen the browser, and select **GoldHEN**—or format a USB drive as `exFAT`, rename `goldhen.bin` to `payload.bin` in the top-level (root) folder, plug it into the PS4, visit a compatible host for your firmware (such as `https://rawgame13g.github.io/` on `13.52`), wait for caching, and run GoldHEN.
  3. *Edge case:* A "There is not enough free system memory" popup is common with browser exploits—press **OK** and let it retry.
- **Option 2 — VUE After Free Exploit:**
  1. **Back up personal data first:** If your VUE After Free workflow involves a system backup/restore step, back up saves and captures first because restoring a system backup wipes current data on the PS4.
  2. Stage the matching VUE exploit files per your release package (and place `payload.bin` at the root of an `exFAT` USB stick if loading via USB).
  3. Connect to your local network or hotspot and launch **PlayStation Vue** so the userland and kernel exploit chain runs.
  4. *Edge case:* If PlayStation Vue is sluggish or hangs, or if a kernel panic powers off the PS4, power back on cleanly (pausing briefly if needed) and retry; if app cache is stale, reinstall the app/exploit data per your release steps.
- **Verify GoldHEN & Rest Mode:** Confirm **GoldHEN loaded** appears and **GoldHEN** is listed in **Settings**. Turn on **Update Blocker** and **Rest Mode Support** (and check **Keep Application Suspended** under **Settings -> Power Save Settings -> Set Features Available in Rest Mode**) so waking from Rest Mode keeps GoldHEN active.

### 1D. Install & Use Garlic LLM

1. Format a 16 GB+ USB drive as **`exFAT`** (this erases everything on the drive) and copy your chosen `.pkg` file to the **root (top-level)** folder.
2. With GoldHEN active, plug the USB drive into the PS4, open **Settings -> GoldHEN -> Package Installer** (or **Settings -> Debug Settings -> Game -> Package Installer**), pick the `.pkg` file, and press **X**.
3. Once **Garlic LLM** appears on the home screen, open it and press **OPTIONS** to switch models (on the dual package), toggle Think mode or PS4 Pro mode, or enable **API / Web Chat** (port `8080`).
  - *Edge case:* Keep Garlic LLM open on screen while sending requests from a phone, browser, or `garlic-queue`, and note that the PS4 answers one request at a time (with up to 8 waiting).

## Part 2: PS3HEN Installation Guide (All PS3 Models)

**PS3HEN** works across **all PS3 models**—Original **Fat**, **Slim**, and **Super Slim**—without touching core system flash the way full custom firmware does on compatible consoles.

### Safety Checks Before Starting

- **USB Format:** Format your USB stick as **`FAT32` with `MBR` (Master Boot Record)**—PS3 system menus do not read `exFAT` or `NTFS` for standard updates. *(Once HEN is active, homebrew file managers can read `NTFS` for large game files/ISOs, which differs from the `FAT32` system-update rule.)*
- **Firmware Match:** Only install the Hybrid Firmware (`HFW`) file matching your target version, and verify checksums (`MD5` / `SHA-256`) if provided.

### Step-by-Step PS3HEN Setup

1. **Check your model & firmware:** Check your PS3 model label (Fat, Slim, or Super Slim) and check **System Software** under **Settings -> System Settings -> System Information**.
2. **Stage `HFW` on the `FAT32` (`MBR`) USB stick:** Create `/PS3/UPDATE/` (all uppercase) on your `FAT32` (`MBR`) USB stick and save the Hybrid Firmware file as `/PS3/UPDATE/PS3UPDAT.PUP`.
  - *Verification:* The file is located at `PS3\UPDATE\PS3UPDAT.PUP` with no extra nested folders.
3. **Install Hybrid Firmware (`HFW`):** Plug the USB stick into the rightmost front USB port on your PS3, go to **Settings -> System Update -> Update via Storage Media**, select the update, and let the console reboot.
  - *Verification:* **System Information** shows the installed `HFW` version and the PS3 boots into XMB.
4. **Install PS3HEN & enable it:** Run the PS3HEN installer for your `HFW` version to add **Enable HEN** under the XMB **Game** column, then launch **Enable HEN** whenever you want homebrew active.
  - *Edge case & verification:* **Enable HEN** appears under **Game**. Because PS3HEN is non-persistent, if you fully power off the PS3 (or exit a PS2 title that reboots the system), select **Enable HEN** again before launching homebrew or `.pkg` installers.

## Part 3: Xbox 360 Bad Update Guide

**Bad Update** is a non-persistent software exploit chain for Xbox 360 consoles on dashboard `17559` that launches unsigned code—such as **XeLL** and `xenon.elf`—from a **`FAT32`** USB stick without opening the console or soldering hardware.

### Critical Safety Rules

- **Never keep unintended NAND flash files (`updflash.bin` or `updxell.bin`) on the USB root** unless you intentionally intend to flash NAND.
- **The stick builder does not format or wipe drives:** Format the USB stick as **`FAT32`** first (for example on the Xbox 360 under **Settings -> System -> Storage**, or on a computer).
- **Expect to re-run after power-off:** Bad Update is non-persistent and probabilistic—run it again after a full power-off, and power-cycle to retry if a run freezes or stalls.

### Step-by-Step Bad Update Setup

1. **Check dashboard `17559` & format USB as `FAT32`:** Check your dashboard under **Settings -> System -> Console Settings -> System Info** (confirming `17559`), and format a USB stick as **`FAT32`**.
  - *Verification:* Dashboard reads `17559`, the USB stick is `FAT32`, and no `updflash.bin` or `updxell.bin` file is at the root.
2. **Stage Bad Update, demo content & `xenon.elf`:** Copy the required Bad Update stage files, payload (`default.xex`), demo path (`Content/0000000000000000/5841122D/000D0000/...`), and `xenon.elf` onto the `FAT32` USB stick using the exact layout expected by your package (without extra wrapper folders or conflicting top-level boot files like `kboot.conf`, `xenon.z`, or `vmlinux`).
  - *Verification:* All required files sit at their exact expected paths on the `FAT32` USB stick.
3. **Trigger Bad Update & launch `xenon.elf`:** Insert the `FAT32` USB stick into the Xbox 360 (with Auto Power-Off disabled so the console does not shut off mid-run), launch the exploit entry point (such as **Rock Band Blitz**), and wait while the stages run.
  - *Edge case & verification:* Watch the indicator lights and progression as the stages complete and hand off to your payload or `xenon.elf`. If it stalls, power-cycle the Xbox 360 and retry. When using `garlic-queue`'s instruction oracle, keep in mind that PS3 runs in 64-bit mode whereas Xbox 360 games rely on 32-bit-mode `CR0` and carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and record forms ending in `.`), so use `--on x360` when those flags or carries matter.
