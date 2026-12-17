# Network Installs & Transfers Guide: PS3 & Xbox 360

This guide covers sending `.pkg` files and Xbox 360 / homebrew files over your local home network safely and reliably, alongside your USB workflows and `garlic-queue`.

## 1. Before You Transfer Over the Network

- **Stay on your private home network (LAN) only:** Never expose console FTP servers or web panels to the public internet, and keep Xbox Live signed out / disconnected when running homebrew or exploits on Xbox 360.
- **Match USB formats when using USB sticks alongside network pushes** *(formatting erases the drive—back up personal files first)*:
  - **PS4 (`Garlic LLM` `.pkg` files):** `exFAT` (FAT32 cannot store single files over 4 GB).
  - **PS3 (`HFW`, `PS3HEN`, and `.pkg` installs):** `FAT32` with `MBR` (Master Boot Record) for system update menus and USB `.pkg` staging; homebrew file managers can also use `NTFS` for large game files/ISOs once HEN is active.
  - **Xbox 360 (`Bad Update`, `XeUnshackle`, `XeLL`, and `xenon.elf`):** `FAT32`.
- **Require confirmation & check LAN targets:** Always confirm the target console IP/folder before writing files, block non-private/accidental targets, and keep passwords or API keys out of tracked files.
- **Remember power-off resets:** Software-only enablers and exploits (`PS3HEN` after full power-off or PS2 exit, and `Xbox 360 Bad Update` after full power-off) reset when power is lost; you re-run the enabler/exploit rather than reinstalling apps.

## 2. PS3: Sending `.pkg` Files & Homebrew Over the Network

On a PS3 (Fat, Slim, or Super Slim), once **PS3HEN** is active and **webMAN MOD (Full edition)** is installed, you can push `.pkg` installers and files over your local network using FTP (port `21`).

### Step 2A: Prepare `PS3HEN` & `webMAN MOD` (Full)

1. Put `webMAN_MOD_Installer.pkg` on the root of a **`FAT32` (`MBR`)** USB stick, plug it into the **rightmost** front PS3 USB port, select **Game -> Enable HEN** (**X**), and install the `.pkg` via **Game -> Package Manager -> Install Package Files -> Standard** (**X**).
2. Under **Game**, highlight **webMAN MOD Installer**, **hold `L1`**, and press **X** (keeping `L1` held until the screen turns black) to install the **Full** edition with FTP and temperature monitoring; the PS3 reboots automatically.
3. After reboot, press **X** on **Game -> Enable HEN**, then check your PS3's local IP address under **Settings -> Network Settings -> Settings and Connection Status List** (or by holding **START + SELECT** on the XMB).

### Step 2B: Push `.pkg` Files Over FTP & Install on the PS3

1. Connect your PC FTP client (such as FileZilla or WinSCP) on the same home network to your PS3's IP address on port `21`.
2. Limit simultaneous transfer streams to **`1` or `2`** so the PS3 network and storage stack do not time out.
3. Upload `.pkg` files (such as `ps3-math-node.pkg` or homebrew packages) into `/dev_hdd0/packages/`.
4. On the PS3 XMB (with **Enable HEN** active), go to **Game -> Package Manager** (**X**) -> **Install Package Files** (**X**) -> **PS3 System Storage** (**X**), highlight your uploaded `.pkg`, and press **X** to install.

## 3. Xbox 360: USB First for Bad Update, Then Safe Network Transfers

On an Xbox 360 running dashboard `17559` (across Xenon, Zephyr, Falcon, Jasper, Trinity, Corona, and Winchester `360 E`), **Bad Update** is a non-persistent software exploit using a **`FAT32`** USB drive with zero hardware mods. Network/FTP transfer only works once an active dashboard, homebrew environment, or plugin providing FTP is running on the console—so stage **Bad Update**, **XeUnshackle**, **XeLL**, and `xenon.elf` via a **`FAT32`** USB drive first.

### Step 3A: Stage the `FAT32` USB Drive Safely (No Flash-Hazard Files)

1. Confirm dashboard `17559` (**Settings -> System -> Console Settings -> System Info**) and format your USB drive as **`FAT32`**.
2. Make sure `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, and `vmlinux` are **not** sitting at the root of the USB drive unless intentionally flashing NAND or booting those specific images (XeLL checks for `updflash.bin` before `xenon.elf`).
3. Stage `BadUpdatePayload/`, demo content (`Content/0000000000000000/5841122D/000D0000/...`), XeUnshackle (`launch.ini` / `default.xex`), XeLL Launch, and `xenon.elf` at the root of the `FAT32` USB stick without extra wrapper folders. On **360 E (Winchester)** consoles, use the **360 E** / Winchester-compatible build rather than older `v0.993` (`xell-2f.bin`).

### Step 3B: Trigger Bad Update & Transfer Files Over Private LAN

1. Unplug Ethernet / forget Wi-Fi networks, sign out of Xbox Live (**Guide** -> **X**), and disable Auto Power-Off (**Settings -> System -> Console Settings -> Startup and Shutdown -> Auto-Off -> Disable**).
2. Plug in the `FAT32` USB stick, launch **Rock Band Blitz** (**A**) from **Games -> My Games**, press **A** / **Start** at the title screen, and wait while stages run. If it freezes or stalls, power-cycle (off -> 5 seconds -> on) and retry.
3. Once **XeUnshackle** / your active dashboard or homebrew environment is running on your private LAN, check its IP address on screen and transfer files over your local network using **`1`–`2` concurrent connections**.
4. Because **Bad Update is non-persistent**, re-run it after any full power-off.

## 4. Oracle & Tool Reminder (`--on x360` vs. PS3)

- When checking 32-bit `CR0` or carry behavior for carry/integer instructions (`addc`, `adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and `.` record forms) in `garlic-queue`, use `--on x360` rather than relying on PS3's 64-bit mode.
