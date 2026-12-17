# Console Field Reference: USB Formats, Keypresses, Recovery & Oracle Rules

A quick, beginner-friendly reference for **PS4 (GoldHEN / VUE After Free / Garlic LLM v1.22)**, **PS3 (PS3HEN / webMAN MOD / Math Oracle)**, and **Xbox 360 (Bad Update / XeLL / Instruction Oracle)**—focusing on exact drive formats, controller presses, edge cases, and recovery steps without leaving the console workflows.

## 1. At-a-Glance Comparison by Console

| **Console** | **Target / Version** | **USB Format** | **Key Path / File on USB** | **Resets on Full Power-Off?** |
| --- | --- | --- | --- | --- |
| **PS4** | Firmwares `9.00`–`14.02` + Garlic LLM `v1.22` | `exFAT` | Root `.pkg` (`6.0 GB` / `6.8 GB` / `12.1 GB`) or `payload.bin` | Yes (unless Rest Mode / suspended app keeps session active) |
| **PS3** | Fat, Slim, Super Slim + `HFW` + `PS3HEN` | `FAT32` (`MBR`) | `/PS3/UPDATE/PS3UPDAT.PUP` and root `.pkg` | Yes — click **Game -> Enable HEN** (`X`) after power-off or PS2 exit |
| **Xbox 360** | Dashboard `17559` (all boards, incl. `360 E`) | `FAT32` | `BadUpdatePayload/`, `Content/.../5841122D/...`, `xenon.elf` | Yes — non-persistent; re-run exploit after power-off |

## 2. PS4: API, Multi-Model Safety & Kernel Panic Recovery

- **Local API & Address:** Open **Garlic LLM** (**X**) and press **L3** (click left stick down) to toggle the API server on port `8080`. If the top bar shows `API · :8080` without an IP address, press **PS** -> **Settings** (**X**) -> **Network** (**X**) -> **View Connection Status** (**X**) to check your IP address, then return to Garlic LLM.
- **Auto-Start & Key:** Inside Garlic LLM, press **OPTIONS** -> **API and web chat** (**X**) -> enable **Turn on when Garlic opens** (**X**). Optionally enable **Require a key** and copy the exact key shown.
- **Dual-Model Package (`9B` + `27B`):** Leave **Model name** blank in `garlic-queue` unless you intentionally want to switch models; requesting a model that isn't currently loaded causes the PS4 to restart Garlic LLM (`model_loading` state). For long PS4 prompts, raise `timeout_seconds` (e.g., `1800`) in `settings.toml`.
- **VUE After Free & Browser Exploit Recovery:**
  - Back up saves and captures under **Settings -> System -> Back Up and Restore** before any system backup/restore step because restoring wipes current data.
  - Browser *"not enough free system memory"* popups are normal—press **X** on **OK** and let the retry run.
  - If a kernel panic powers off the PS4, press the physical **Power** button once, wait 3 seconds, press **Power** again, let *"Checking system storage status"* finish without pulling power, wait 30 seconds, clear browser cookies/website data if using a browser host, and retry.

## 3. PS3: `pkg` Installs, webMAN MOD, Math Oracle & Safe Mode

- **Installing `.pkg` Files:** Put `.pkg` files at the top level (root) of a **`FAT32` (`MBR`)** USB drive, plug into the **rightmost** front USB port, activate **Game -> Enable HEN** (**X**), and go to **Game -> Package Manager** (**X**) -> **Install Package Files** (**X**) -> **Standard** (**X**) -> press **X** on the `.pkg`.
- **webMAN MOD (Full vs. Lite):** Under **Game**, highlight **webMAN MOD Installer**, **hold L1**, and press **X** (keeping **L1** held until the screen turns black) to install the Full edition with FTP and temperature monitoring; the PS3 reboots automatically.
- **Oracle TV UI Controls:** Launch **PS3 Math Oracle** (**X**) after **Enable HEN**. Use the **D-pad** to move focus, **X** to press a button, and **Circle** to cancel a *"press again to confirm"* prompt.
- **Safe Mode Recovery (`HFW`):** If **Update via Storage Media** says *"No applicable update data was found"*:
  1. Power off to **solid red**.
  2. Hold **Power** through **3 beeps** (turns on -> 2nd beep -> shuts off to solid red), then release.
  3. Hold **Power** again until **1 beep -> 1 beep -> 2 quick beeps**, then release immediately.
  4. Connect DualShock 3 via USB, press **PS**, select **6. System Update** (**X**), and hold **START + SELECT** together with the `FAT32 (MBR)` USB stick in the rightmost port. *(Never choose* ***5. Restore PS3 System*** *unless you want a full wipe.)*

## 4. Xbox 360: Bad Update Handoff, `360 E` & Flash-File Safety

- **Pre-Run Checklist:** Confirm dashboard `17559` (**Settings -> System -> Console Settings -> System Info**), format the USB stick as **`FAT32`**, unplug Ethernet / forget Wi-Fi networks, sign out of Xbox Live (**Guide** -> **X**), and set **Settings -> System -> Console Settings -> Startup and Shutdown -> Auto-Off** to **Disable** (**A**).
- **Flash-File Guard:** Never leave `updflash.bin` or `updxell.bin` at the root of the USB drive unless intentionally flashing NAND—XeLL checks for `updflash.bin` before `xenon.elf`. Also remove `kboot.conf`, `xenon.z`, and `vmlinux` from the root so `xenon.elf` boots cleanly.
- **Running Bad Update -> XeUnshackle -> XeLL -> `xenon.elf`:** Launch **Rock Band Blitz** (**A**) from **Games -> My Games** with the `FAT32` USB stick plugged in, press **A** / **Start** at the title screen, and wait without touching power while stages run. If it freezes or stalls, power-cycle (off -> 5 seconds -> on) and retry. Once **XeUnshackle** runs, XeLL starts automatically if configured in `launch.ini` (or via **Apps -> XeLL Launch**), finds `xenon.elf` on the USB root, and opens the **Xbox 360 Instruction Oracle** TV screen (**D-pad** to move, **A** to confirm, **B** to cancel).
- **`360 E` (Winchester) vs. Older Boards:** Older `v0.993` XeLL (`xell-2f.bin`) does not boot programs on Winchester (`360 E`) boards—select the **360 E** option when building a stick for a `360 E`, and leave it off for non-E boards.
- **32-Bit vs. 64-Bit Oracle Flag:** PS3 runs in 64-bit mode, whereas Xbox 360 games use 32-bit-mode `CR0` and carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and record forms ending in `.`), so use `--on x360` when those flags or carries matter.
