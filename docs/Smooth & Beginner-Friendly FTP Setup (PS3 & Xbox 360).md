# Smooth & Beginner-Friendly FTP Setup: PS3 & Xbox 360

This guide shows how to use **FTP (File Transfer Protocol)** smoothly and safely with your **PS3** and **Xbox 360**, whether you are transferring `.pkg` installers, `xenon.elf` / Bad Update or XeLL files, or homebrew tools alongside `garlic-queue`.

## 1. Before You Start: Golden Rules for Safe Console Transfers

- **Keep consoles on your private home network (LAN) only:** Avoid exposing console FTP servers or web panels to the public internet, and keep Xbox Live signed out / disconnected when running homebrew or exploits on Xbox 360.
- **Match the USB drive format to the console** *(formatting erases the drive—back up personal files first)*:
  - **PS3 (System Update / `HFW` / `PS3HEN` / `.pkg` installs):** Format as **`FAT32` with `MBR` (Master Boot Record)**. PS3 system menus do not read `exFAT` or `NTFS` for standard updates. *(Once HEN is active, homebrew file managers can read `NTFS` for large game files/ISOs.)*
  - **Xbox 360 (Bad Update / XeLL / `xenon.elf`):** Format as **`FAT32`**.
  - **PS4 (Garlic LLM `.pkg` files):** Format as **`exFAT`** (`FAT32` cannot store single files larger than 4 GB).
- **Never leave flash-hazard files on an Xbox 360 USB root:** Keep `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, and `vmlinux` off the USB root unless you intentionally intend to flash NAND or boot those specific images.
- **Keep passwords and keys out of shared files:** Store console FTP passwords, keys, and personal paths in your private builder/key configuration outside tracked release files.

## 2. PS3: Smooth FTP Setup With PS3HEN & webMAN MOD

On a PS3 (Fat, Slim, or Super Slim), **webMAN MOD (Full edition)** provides the built-in FTP server on the console (typically port `21`) once **PS3HEN** is active.

### Step 2A: Get webMAN MOD Running & Find Your PS3 IP Address

1. Put `webMAN_MOD_Installer.pkg` on the top-level root of a **`FAT32` (`MBR`)** USB drive and plug it into the **rightmost** front PS3 USB port.
2. On the PS3 XMB home screen, go to **Game -> Enable HEN** and press **X** to activate homebrew (required after a full power-off or PS2 game exit).
3. Go to **Game -> Package Manager** (**X**) -> **Install Package Files** (**X**) -> **Standard** (**X**), highlight `webMAN_MOD_Installer.pkg`, and press **X** to install.
4. Highlight **webMAN MOD Installer** under **Game**, **hold `L1`**, and press **X** (keeping `L1` held until the screen turns black) so the **Full** edition (with FTP and temperature monitoring) installs and reboots the PS3 automatically.
5. After reboot, press **X** on **Game -> Enable HEN**.
6. Find your PS3's local IP address under **Settings -> Network Settings -> Settings and Connection Status List** (or by holding **START + SELECT** on the XMB).

### Step 2B: Connect Your PC FTP Client & Transfer Files Smoothly

1. Open your desktop FTP client (such as **FileZilla** or **WinSCP**) on a computer connected to the same home router/network as your PS3.
2. Enter your PS3's **IP address** as the Host and **`21`** as the Port (use your configured FTP credentials or anonymous/default settings as shown in your setup).
3. **Avoid common PS3 FTP pitfalls:**
  - **Queue 1–2 transfers at a time:** PS3's network stack and storage can slow down or time out if you fire dozens of tiny files or huge `.pkg` transfers concurrently. Keep simultaneous transfer threads low (`1` to `2`).
  - **Use common PS3 paths accurately:** `.pkg` files staged for Package Manager go into `/dev_hdd0/packages/`, while installed game/homebrew folders live under `/dev_hdd0/game/` (for example `/dev_hdd0/game/<TITLEID>/`).
  - **Keep HEN active:** If you reboot the PS3, run **Game -> Enable HEN** (**X**) before launching installed homebrew or oracle apps.

## 3. Xbox 360: Smooth Transfer & Setup Workflow (USB-Only & FTP)

On an Xbox 360 running dashboard `17559` (across Xenon, Zephyr, Falcon, Jasper, Trinity, Corona, and Winchester `360 E`), **Bad Update** is a non-persistent software exploit using a **`FAT32`** USB drive—no soldering or modchip required. An FTP server is only available once a dashboard/homebrew environment or plugin that provides FTP is running on the console; for initial Bad Update + XeLL + `xenon.elf` setup, staging via a **`FAT32`** USB drive is the most direct path.

### Step 3A: Prepare the `FAT32` USB Stick Before Booting

1. Confirm dashboard `17559` under **Settings -> System -> Console Settings -> System Info**, and format your USB drive as **`FAT32`**.
2. Verify there are **no** unintended NAND flash files (`updflash.bin` or `updxell.bin`) or conflicting top-level boot files (`kboot.conf`, `xenon.z`, `vmlinux`) on the USB root.
3. Place your Bad Update files (`BadUpdatePayload/`), demo content (`Content/0000000000000000/5841122D/000D0000/...`), XeUnshackle (`launch.ini` / `default.xex`), XeLL Launch, and `xenon.elf` at the root of the `FAT32` USB stick without extra wrapper folders.
  - *`360 E` (Winchester) note:* Older `v0.993` XeLL (`xell-2f.bin`) does not start programs on Winchester (`360 E`) boards—use the **360 E** / Winchester-compatible build on a `360 E` and keep **360 E** off for non-E models.

### Step 3B: Trigger Bad Update & Use FTP Safely After Homebrew Loads

1. Unplug Ethernet / remove saved Wi-Fi networks, sign out of Xbox Live (**Guide** -> **X**), and set **Settings -> System -> Console Settings -> Startup and Shutdown -> Auto-Off** to **Disable** (**A**).
2. Plug in the `FAT32` USB stick, launch **Rock Band Blitz** (**A**) from **Games -> My Games**, press **A** / **Start** at the title screen, and wait while stages complete. If a run freezes or stalls, power-cycle (off -> 5 seconds -> on) and retry.
3. Once **XeUnshackle** / your dashboard or homebrew environment is active and connected to your private local network, check the console's IP address on screen and connect your FTP client on the same local network using `1`–`2` transfer connections so large files do not time out.
4. Remember that **Bad Update is non-persistent**—if you fully power off the console, re-run Bad Update after powering back on.

## 4. Quick Checklist: Smooth Transfers & Oracle Checks

- **PS3 FTP not connecting?** Confirm **Enable HEN** was pressed (`X`) after reboot, **webMAN MOD (Full)** is installed, and both PC and PS3 are on the same local network.
- **Xbox 360 exploit stalls or resets?** Power-cycle cleanly, keep Auto-Off disabled, ensure no `updflash.bin` / `updxell.bin` sits on the USB root, and re-run Bad Update after any full power-off.
- **Verifying 32-bit vs. 64-bit behavior in `garlic-queue`:** Because PS3 runs in 64-bit mode whereas Xbox 360 games depend on 32-bit-mode `CR0` and carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and `.` record forms), pass `--on x360` when those flags or carries matter.
