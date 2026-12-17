# Bad Update & ABadAvatar downloads go here (Xbox 360 only, dashboard 17559)

You have two easy ways to build the FAT32 USB stick on **Windows, Linux, or macOS**:

* **Option A — All-in-one GUI/CLI (`badavatar_unshackled_builder.py`):**
  Inside `console-oracle/`, run:
  ```bash
  python3 badavatar_unshackled_builder.py --gui
  ```
  It automatically downloads and SHA-256 verifies **ABadAvatar** + **XeUnshackle** + **XeLL Launch / XeLL Reloaded** + **Read-Only NAND Dumper**, stages `xenon.elf`, sets `launch.ini` under `[QuickLaunchButtons]`, and includes a read-only USB pre-flight verifier (`--verify`).
* **Option B — Consoles tab button (`Make the Bad Update stick`):**
  Put your own downloaded `.zip` / `.tar.gz` (or unpacked folders) inside this `x360/badupdate/` folder, format your USB stick as **FAT32 on the Xbox 360**, then press **Make the Bad Update stick** in the **Consoles** tab.

---

## Verified Upstream Links

0. **System Update 17559** *(only if Settings > System > Console Settings > System Info is below `2.0.17559.0`)*:
   * `https://www.xbox.com/system-update-usb` (`$SystemUpdate` folder)
1. **Exploit (pick ONE — ABadAvatar is recommended):**
   * **ABadAvatar v1.3-beta (recommended — boots from dashboard, no game demo needed):**
     `https://github.com/bibarub/Xbox360BadUpdate/releases/tag/avatar-v1.3-beta`
     (Upstream: `https://github.com/shutterbug2000/ABadAvatar/releases`)
   * **Classic Bad Update (Rock Band Blitz):**
     `https://github.com/grimdoomer/Xbox360BadUpdate/releases` + Rock Band Blitz trial (`https://archive.org/download/rbblitz-trial`)
2. **XeUnshackle v1.03 (`Byrom90`):**
   * `https://github.com/Byrom90/XeUnshackle/releases`
   * Verified SHA-256 (`XeUnshackle-BETA-v1_03.zip`): `dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c`
3. **XeLL Launch + XeLL Reloaded v0.993:**
   * **XeLL Launch (and 360 E Winchester `xell.bin`):**
     `https://github.com/alex-free/xell-reloaded/releases/download/v0.993-d4f08b4/xelllaunch-v0.993-d4f08b4.zip`
   * **Non-Winchester consoles (Fat / Trinity / Corona — tick/untick "360 E" accordingly):**
     `https://github.com/Free60Project/xell-reloaded/releases/download/v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz`
4. **Simple 360 NAND Flasher v1.5b Read-Only (optional safe NAND + CPU key backup):**
   * `https://github.com/alex-free/XDK_Projects/releases/download/v1.5b/simple-360-nand-flasher-v1.5b-read-only.zip`

---

## Critical Hardware Safety Rules

* Never format, repartition, or delete existing files on the USB stick; only copy to an already-formatted **FAT32** USB drive.
* **Never put `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, or a stray root `default.xex`** on the root of the stick (NAND flash / E71 hazard).
* Always use Xbox 360 apps via subfolders (e.g. `Apps/XeLL Launch/`, `Apps/GarlicOracle/`) and keep the console offline from Xbox Live while running unshackled/BadUpdate payloads.
* Safely unmount/eject the USB stick before unplugging, and note that Bad Update / ABadAvatar resets on full power-off (non-persistent by design).
