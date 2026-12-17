# Complete Console & Guide Fix Checklist (PS4, PS3HEN, Xbox 360 Bad Update & garlic-queue)

This document summarizes the fixes and documentation updates for **garlic-queue**, **console-oracle**, and the PS4 / PS3HEN / Xbox 360 setup guides so everything stays accurate and easy for a complete novice to follow.

## 1. PS4 GoldHEN, VUE After Free & Garlic LLM (v1.22)

- **Supported firmwares & update safety:** Garlic LLM v1.22 works with GoldHEN on PS4 firmwares `9.00`, `9.04`, `11.00`, `11.52`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02`. Cancel any system software update prompt immediately, do not update past `14.02`, and stay on your current supported firmware if you are already on a lower supported version. Block Sony update servers with custom DNS (`62.210.38.117` primary, `0.0.0.0` secondary) and verify that PlayStation Network / PlayStation Store checks fail.
- **GoldHEN download & optional tip:** Download GoldHEN from SiSTRo's shop at `https://ko-fi.com/sistro/shop`. Paying is optional (`$0` works), though tipping supports SiSTRo's ongoing work.
- **Garlic LLM v1.22 model packages (`exFAT` USB):** Format the USB drive as `exFAT` (FAT32 cannot store files over 4 GB) and place the chosen `.pkg` in the root (top-level) folder:
  - `Garlic-LLM-9B-27B-1.22.pkg` (12.1 GB): Includes both 9B and 27B models so you can switch in `Settings -> Model`. Best default pick if you have enough USB and PS4 storage space.
  - `Garlic-LLM-9B-1.22.pkg` (6.0 GB): Faster replies (up to 41 tokens/s on base/Slim, up to 60 tokens/s on PS4 Pro), voice replies in 9 languages, voice-to-text dictation, and MicroPython execution.
  - `Garlic-LLM-27B-1.22.pkg` (6.8 GB): Stronger reasoning, math, and coding (slower, around 17 tokens/s on base/Slim and ~20 tokens/s on PS4 Pro; no voice replies or Python).
- **VUE After Free safety:** Block Sony updates first, back up personal saves/captures before any system backup/restore step because restoring a backup wipes current console data, stage the release's VUE exploit files and payload cleanly, and power-cycle to retry cleanly if a crash or kernel panic occurs.

## 2. PS3HEN Installation (All PS3 Models: Fat, Slim, Super Slim)

- **All models & non-destructive activation:** PS3HEN works across Fat, Slim, and Super Slim PS3 models, leaves core system flash untouched, and requires running **Enable HEN** after a full power-off.
- **Filesystem & folder path (`FAT32` with `MBR`):** Format the USB drive as `FAT32` using `MBR` (PS3 system menus do not read `exFAT` or `NTFS` for standard updates). Place the matching Hybrid Firmware (`HFW`) file at `/PS3/UPDATE/PS3UPDAT.PUP` (all uppercase).
- **Install & verify:** Plug the USB drive into the rightmost front USB port, install via **Settings -> System Update -> Update via Storage Media**, let the console reboot, run the PS3HEN installer for your HFW version, and verify **Enable HEN** appears under **Game** and enables homebrew/PKG installation.

## 3. Xbox 360 Bad Update & Oracle Fixes

- **Dashboard & USB format:** Confirm Xbox 360 dashboard `17559` under **Settings -> System -> Console Settings -> System Info**, and format the USB stick as `FAT32`. Because Bad Update is non-persistent, run it again after a full power-off.
- **Flash file hazard & stick assembly:** Never leave unintended NAND flash files (`updflash.bin` or `updxell.bin`) on the USB root unless intentionally flashing NAND. Stage the Bad Update files, payload (`default.xex`), demo path (`Content/0000000000000000/5841122D/000D0000/...`), and `xenon.elf` without extra wrapper folders, and power-cycle to retry if a run stalls.
- **Oracle & tool fixes:**
  - Zero-initialize controller data in `poll_pads()` and skip disconnected ports so uninitialized stack bytes cannot trigger phantom TV UI button presses.
  - Guard large responses (such as `/ops-list`) and clamp header lengths cleanly instead of silently sending a 0-byte `200 OK` or overflowing header buffers.
  - Restrict webMAN MOD port 80 `app-closed` detection to PS3 (`check_webman=(which == "ps3")`), include `x360_is_e` in `SETTING_KEYS`, and disable the 360 E checkbox when Xbox 360 is unticked.
  - Remember that PS3 runs in 64-bit mode while Xbox 360 games rely on 32-bit-mode `CR0` and carry behavior for specific integer/carry instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and record forms ending in `.`), so use `--on x360` when those flags or carries matter.

## 4. Local Patching, Privacy & Release Hygiene

- **Apply remaining patches locally:** Because Google Drive's text reader flattens Python indentation, run `python3 tools/finish_6_patches.py --dry-run` and `python3 tools/finish_6_patches.py` inside your local `garlic-queue-release` folder, then run `python3 tools/check_build.py` and `python3 -m unittest discover -s tests`.
- **Keep personal info & secrets out of tracked files:** Store API keys and launcher paths outside the release tree (`~/.config/garlic-queue/` or `%APPDATA%\garlic-queue\`) and verify no personal paths, usernames, secrets, or non-example LAN IPs appear in tracked docs or scripts.
