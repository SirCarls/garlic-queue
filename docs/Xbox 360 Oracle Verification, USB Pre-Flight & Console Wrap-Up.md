# Xbox 360 Oracle Verification, USB Pre-Flight & Complete Console Wrap-Up

This guide covers the final verification steps for **Xbox 360 Bad Update / XeLL / Instruction Oracle**, **PS4 (GoldHEN / VUE After Free / Garlic LLM v1.22)**, and **PS3 (PS3HEN / webMAN MOD / Math Oracle)**—including pre-flight USB safety checks, live oracle queries, and local repository verification so nothing is left incomplete.

## 1. Xbox 360 Pre-Flight USB Check & Oracle Verification (USB-Only)

Before running **Bad Update** on an Xbox 360 (dashboard `17559`, using only a **`FAT32`** USB drive with zero hardware mods):

1. **Run a read-only USB & archive safety check first:**
  - Format your USB drive as **`FAT32`** (on the Xbox 360 under **Settings -> System -> Storage**, or on your computer). The stick builder never formats or deletes files on your drive.
  - Verify that no risky flash/boot files (`updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`) sit at the top-level root of the stick unless intentionally flashing NAND or booting those specific images.
  - If running the local safety checker script on your PC, run the read-only `check` and Bad Update `--dry-run` subcommands before copying files to the stick.
2. **Trigger Bad Update & reach `xenon.elf`:**
  - Unplug Ethernet / forget Wi-Fi networks, sign out of Xbox Live (**Guide** -> **X**), and set **Settings -> System -> Console Settings -> Startup and Shutdown -> Auto-Off** to **Disable** (**A**).
  - Launch **Rock Band Blitz** (**A**) from **Games -> My Games**, press **A** / **Start** on the title screen, and wait while the stages run. If it freezes or stalls, power-cycle (off -> 5 seconds -> on) and retry.
  - Once **XeUnshackle** runs, XeLL starts automatically if configured in `launch.ini` (or via **Apps -> XeLL Launch**), loads `xenon.elf` from the `FAT32` USB root (using a Winchester-compatible XeLL build on `360 E` rather than older `v0.993` `xell-2f.bin`), and opens the **Xbox 360 Instruction Oracle** TV screen (**D-pad** to move, **A** to confirm, **B** to cancel).
  - Remember that **Bad Update is non-persistent**—re-run it after any full power-off.
3. **Run an Xbox 360 instruction check & mind 32-bit vs. 64-bit mode:**
  - Connect the Xbox 360 to your private local network, verify it appears online on `garlic-queue`'s **Consoles** tab, and use `--on x360` when checking 32-bit `CR0` or carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and `.` record forms) rather than relying on PS3's 64-bit mode.

## 2. All Three Consoles at a Glance

- **PS4 (`Garlic LLM v1.22`):**
  - Supported firmwares: `9.00`, `9.04`, `11.00`, `11.52`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02`—never update past `14.02`, and stay on your current lower supported version if already on one.
  - USB format: **`exFAT`** (for `6.0 GB`, `6.8 GB`, and `12.1 GB` `.pkg` files and USB payloads).
  - Key actions: DNS update block (`62.210.38.117` / `0.0.0.0`), GoldHEN from SiSTRo's shop (`https://ko-fi.com/sistro/shop` where `$0` works and tipping is optional), **L3** to toggle the `8080` API, **OPTIONS** for auto-start / key, and leave **Model name** blank on the dual-model package unless intentionally switching models.
- **PS3 (Fat, Slim, Super Slim — `HFW` + `PS3HEN` + `webMAN MOD`):**
  - USB format: **`FAT32` with `MBR`** for `/PS3/UPDATE/PS3UPDAT.PUP` and `.pkg` installs (homebrew file managers can read `NTFS` later once HEN is active).
  - Key actions: Install `HFW` via **Settings -> System Update -> Update via Storage Media** (or Safe Mode **6. System Update** with `START + SELECT`), run the PS3HEN installer, click **Game -> Enable HEN** (**X**) after every full power-off or PS2 exit, and hold **L1** + press **X** on **webMAN MOD Installer** for the Full edition with FTP (`port 21`, `1`–`2` concurrent streams).
- **Xbox 360 (Dashboard `17559` — `Bad Update` + `XeLL` + `xenon.elf`):**
  - USB format: **`FAT32`** with zero hardware mods.
  - Key actions: Keep `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, and `vmlinux` off the USB root; disable Auto-Off; run **Rock Band Blitz** (**A**) to reach **XeUnshackle** -> **XeLL** -> `xenon.elf`; power-cycle to retry if stalled; re-run after power-off; and use `--on x360` for 32-bit `CR0`/carry verification.

## 3. Final Local Verification Checklist (`garlic-queue-release`)

Because Google Drive's text reader flattens Python indentation, always apply patches, wire hooks, and run tests locally on your downloaded `garlic-queue-release` folder:

`python3 tools/finish_6_patches.py --dry-run`

```
python3 tools/finish_6_patches.py
python3 tools/wire_workflow_hooks.py
python3 tools/check_build.py
python3 -m unittest discover -s tests -v
```


