# PS3 + Xbox 360 PowerPC Instruction Oracle

Run single PowerPC, FPU, AltiVec/VMX and **VMX128** instructions on a real PlayStation 3 or Xbox 360 over your
local network, and get back every register bit they produce. Use it to check a decompilation, a static
recompilation or an emulator against the hardware, instruction by instruction.

It works for any PS3 or Xbox 360 project: the consoles only ever run the instructions in a fixed,
compiled-in table (`oracle/ops_table.py`), never game code.

| Console | CPU | Instructions | Program |
|---|---|---|---|
| PlayStation 3 | Cell PPU | PowerPC integer, FPU, AltiVec (379 entries) | `ps3-math-node.pkg` (PSL1GHT) |
| Xbox 360 | Xenon | the same plus every non-memory VMX128 instruction (59, or 64 counting the compare forms that set CR6), more carry forms, and loads, stores and `dcbz`/`dcbz128` on a scratch buffer (1,152 entries) | `xenon_oracle.elf32` (libxenon, from XeLL) |

Entries include every immediate form (all 256 `vpermwi128` patterns, all `vpkd3d128` type/mode/shift
combinations, and so on).

## Every Xbox 360 model

| Board | Console | CPU generation (as libxenon names it) |
|---|---|---|
| Xenon, Zephyr | original 360 | DD3 or older |
| Falcon, Jasper | original 360 | Loki |
| Trinity, Corona | 360 S (Corona: later units) | Vejle |
| Winchester | 360 E | Oban |

The oracle uses only the CPU, the network and libxenon's video console (which adapts to each board itself),
never NAND or other board-specific hardware, so one `xenon.elf` runs on all of them. Input on the TV uses
libxenon's USB stack; if USB doesn't start on a board, the oracle and its web page still work. It reports its board
and CPU revision (in `/api/status`, `/ops`, on the TV and in every recording), so you can also compare two 360s:
give `--x360` twice (keys in `X360_API_KEY` and `X360_API_KEY_2`) to `compare` or `sweep`, and every instruction,
VMX128 included, is checked between the two CPU generations.

## Why

Emulators such as Unicorn/QEMU can't run VMX128 at all, and they don't always match the consoles on the
estimate instructions (`fres`, `frsqrte`, `vrefp`, `vrsqrtefp`, their 128 forms), denormal handling, NaN bits
or saturation. A decomp or recomp that must be bit-exact needs the hardware's answer, and this gives it on
demand, or as recorded test tables for `cargo test`, a C/C++ test suite, or any other language.

**One thing the PS3 can't stand in for: the processor's mode.** The PS3 runs its app in 64-bit mode, while Xbox 360
games use 32-bit-mode CR0 and carry (Power ISA Book I: in 32-bit mode CR0 compares the low word of the result and the
carry comes out of bit 32; in 64-bit mode both use the whole register). So for an Xbox 360 project the PS3 is not
the reference for CR0 after integer record forms (`add.`, `and.`, `rlwinm.`, ...) or for the carry of `addc`,
`adde`, `subfc`, `subfe`, `addic`, `subfic`, `addme`, `addze`, `subfme` and `subfze`: check those on the Xbox 360.
Every other result (`rd`, float, vector, the shifts' carry) is the same on both. garlic-queue adds a note to a PS3
answer for those instructions.

## What you need

- **PS3:** custom firmware or HEN with webMAN MOD (for the FTP install and the optional temperature readout).
- **Xbox 360, any model:** a way to start **XeLL**: RGH/JTAG, the free Peer Pressure soft mod, or Bad Update
  with XeLL Launch on models Peer Pressure can't use (see "Xbox 360: first time only"). The oracle itself works on every board (see below); on the Xbox 360 E (Winchester),
  use a Winchester-compatible XeLL Reloaded build (upstream XeLL's loader doesn't start programs there).
- **PC:** 64-bit Linux (x86-64 or ARM64). Everything else is downloaded into this folder:
  `.runtime/` (Python, make, build tools), `.ps3dev/` (PS3 toolchain), `.xenondev/` (360 toolchain).
- A wired or wireless **private network**. The consoles answer only RFC 1918 addresses (10.x, 172.16-31.x,
  192.168.x) and only requests that carry the API key. Keep them off the internet.

## Quick start

Start from an empty folder with just these files. Everything else (Python, build tools, the PS3 and 360
toolchains) is downloaded into this folder the first time. Nothing is installed on the rest of your PC, and you
don't need to install compilers or anything else yourself.

What you need before starting:

- **A Linux PC**, 64-bit (Ubuntu, Fedora, Mint, Arch, …). On Windows, install WSL 2 first: in PowerShell, run
  `wsl --install`, restart, open "Ubuntu", and put the folder in your Ubuntu home (e.g. `~/oracle`), not under
  `/mnt/c`. Macs aren't supported (the toolchains are Linux builds).
- **Internet for the first run.**
- **Free space:** about 3 GB for the PS3, plus about 12 GB while the Xbox 360 tools build.
- **The right place for the folder:** your home folder, e.g. `~/oracle`, with no spaces in the path. Don't use
  a USB stick or a Windows-formatted drive: they can't run the tools.
- **Run it as yourself:** don't use `sudo` or run as root.

The launcher checks all of these and says in plain words what to change. Open a terminal in the folder and run:

```sh
bash launch_gui.sh       # the desktop wizard (dark, five steps)
bash launch_webui.sh     # or the same builder as a web page on http://127.0.0.1:8787/
```

The desktop wizard asks you to set a password the first time (the web page uses the same one), then walks
through five steps:

1. **Consoles:** tick PlayStation 3, Xbox 360 or both.
2. **Settings:** the key (**New** makes a strong key), how to connect, and for the 360 the USB stick folder.
   With the oracle app running, **Find my consoles** searches your own home network (not container bridges or
   VPNs; the key is sent only to machines that answer as an oracle) and fills in the addresses. A console busy
   with another program is asked again before it counts as missing.
   *Connect by* picks Network, USB cable (plugged-in adapters are listed), BT adapter (a USB Bluetooth adapter
   in the console: type the address its TV shows) or Bluetooth (PS3 as a keyboard; **Copy start command** gives
   the line to run). **Test connection** says what's wrong, in plain words, if it doesn't work.
   The search asks each address for the oracle's start page, which needs no key, and sends the key only to
   machines that answer as an oracle.
3. **Build:** *Get tools* once (PS3: a few minutes; 360: 30-90 minutes), then *Build*.
4. **Install:** PS3: *Send to PS3* through webMAN MOD, then start the app from the XMB. 360: *Copy to USB stick*,
   then start XeLL with the stick plugged in. Each console's screen shows its address.
5. **Test:** *Self-test* each console, *Compare PS3 vs 360*, open each console's page, or export the MCP tools.

The web page offers the same steps; its first start shows a one-time **setup code** in the terminal, needed to
set the password there.

## Installing on the PS3: what goes where

You don't have to copy anything by hand: **Send to PS3** (or garlic-queue's **Make the PS3 app and install it**)
does all of it. This is what happens, for when you want to do it yourself or check it.

**What the PS3 needs first:** custom firmware or HEN, with webMAN MOD running (it gives the PS3 an FTP server on
port 21 and a web page on port 80). Its FTP login is `anonymous` with no password unless you set one in webMAN's
settings; type the same login on the Settings step.

**What the build makes, in this folder:**

| File | What it is |
|---|---|
| `ps3-math-node.gnpdrm.pkg` | the package to install (finalized; this is the one that is sent) |
| `ps3-math-node.pkg` | the same package before finalizing (used only if finalizing isn't possible) |

**How it gets onto the PS3:**

1. FTP upload to `/dev_hdd0/packages/ps3-math-node.pkg`. That is the folder the XMB's Package Manager looks in
   under *PS3 System Storage*.
2. A web request to webMAN MOD, `http://<PS3 address>/install_ps3/dev_hdd0/packages/ps3-math-node.pkg`, which
   installs it. (`install_ps3` keeps the `.pkg` afterwards; webMAN's `install.ps3` would delete it.)

**Where the installed app lives on the PS3:**

```
/dev_hdd0/game/MATHV0001/          the app's folder (MATHV0001 is the App ID from the Settings step)
├── PARAM.SFO                      the name and ID the XMB shows ("PS3 Math Oracle")
├── ICON0.PNG                      the icon
└── USRDIR/
    ├── EBOOT.BIN                  the program itself; the key is built into it
    └── config.txt                 the port, written by the app if you change it on the TV panel
```

The package's Content ID is `UP0001-MATHV0001_00-0000111122223333` (the App ID sits in the middle). Building
again with the same App ID installs over the old copy.

### First time only: get the PS3 ready for homemade apps

A normal PS3 only runs Sony's games. To run this app it needs **PS3HEN** ("HEN"), a free, well-known add-on, and
**webMAN MOD**, a helper that lets your PC send files to it. Already have both? Skip to the next section.

This takes about 45 minutes, once. You need a USB stick, the controller's USB cable, and the PS3 connected to
the internet for step D.

**Is it safe?** HEN is the safest way there is: it doesn't change the PS3's protected chips, and if anything goes
wrong, restarting the PS3 makes it a normal PS3 again. These rules keep it that way:

- **Never turn off or unplug the PS3 while it is updating or installing.** Wait for it to finish, even if it
  seems slow. This is the only step that can really break a PS3.
- **Use only HEN.** Guides for "CFW", "downgrading", "flash writer" or "NOR/NAND" are for experts and can break
  a PS3 that doesn't support them. You don't need them for this app.
- **Don't install CCAPI and don't turn on "Factory Service Mode"** while using HEN.
- **Don't sign in to PlayStation Network while HEN is on.** Sign out, or simply restart the PS3 (HEN switches off)
  before playing online.
- **Get files only from the links below**, never from video descriptions or unknown sites.
- **Check the HFW file's MD5** (step B) before installing it. A damaged update file is the one real risk.
- **Use the normal "CEX" HFW** for your version, from http://ps3xploit.me only. Never a file marked **DEX**,
  "debug", "downgrade" or "CFW": those are for special consoles and can break a normal one.
- **Don't update when the power might cut** (storms, loose plugs). A power cut during an update is what breaks
  PS3s.
- **In Safe Mode, pick only System Update.** Never "Restore PS3 System", "Restore File System" or "Rebuild
  Database": they erase or change your games and saves.
- **When formatting the USB stick, check you picked the stick,** not another drive. Rufus and Disks erase
  whatever you pick.
- If the PS3 freezes while installing HEN (step D), that's normal. Hold the power button until it turns off, turn
  it on, and try again.

**Stuck? Get help:** MrMario2011 (https://www.youtube.com/@MrMario2011) has clear, beginner-friendly video
guides. His PS3HEN install guide, https://youtu.be/Ze3UMdMakvk, shows steps A to D below on screen (this guide
follows it). Watching it next to these steps helps a lot. Get the files themselves from the official pages linked here, not from video descriptions, and if a
video and this guide disagree, the official project page is right. The ConsoleMods wiki (https://consolemods.org)
has written guides too.

#### Already on custom firmware (CFW)? Read this instead

If the XMB has no **Enable HEN** but a **PlayStation 3** folder or **CFW tools** menu, your PS3 runs custom firmware.
You don't need HEN or HFW: only webMAN MOD (step E below; skip the Enable HEN parts). Two safety rules for you:

- **Never use Settings > System Update > Update via Internet** unless you're on Evilnat CFW 4.92.2 or newer. On
  older CFW it installs Sony's normal firmware and removes your custom firmware.
- **To update your CFW,** use Evilnat's CEX version (DEX only if you converted the console to debug) from its
  official psx-place thread, check its MD5, put it on an MBR + FAT32 stick as `PS3/UPDATE/PS3UPDAT.PUP`, and
  install it with **Update via Storage Media**, just like step C's first time. From Evilnat 4.92.2 on, **Update
  via Internet** offers only Evilnat versions, so it's safe there. MrMario2011 shows all of it:
  https://youtu.be/vQNa3nubBUg

#### Part 0, step A: check your PS3 and get the files

1. On the PS3: **Settings > System Settings > System Information**. Note the **System Software** number (like
   `4.92`). Press O.
2. On your PC, open **http://ps3xploit.me** (careful: "xploit", no "e"). Its *Recommended firmware* part says
   which versions PS3HEN supports. Any PS3 model works, as long as its version is listed or lower.
3. On the same site, download the newest **HFW** ("Hybrid Firmware"): Sony's system software with one small change
   that lets HEN work. Pick the normal **CEX** one (that's every PS3 bought in a shop), never **DEX**. Keep the page open: next to the download is its **MD5**, a long code of letters and
   numbers. You need it in step B.
   - If the download is a `.zip` or `.7z`, unzip it (7-Zip is free and does this). You want the `.PUP` file.
4. Download the **webMAN MOD** installer from https://github.com/aldostools/webMAN-MOD/releases (the newest file
   ending in `.pkg`).

#### Part 0, step B: make the USB stick

1. Plug a USB stick you can erase into the PC.
2. Format it so the PS3 can read it (this erases it):
   - *Windows:* use **Rufus** (free, https://rufus.ie). Pick the stick. Set **Boot selection: Non bootable**,
     **Partition scheme: MBR**, **File system: FAT32**. Click **Start**, then **OK**.
   - *Linux:* open **Disks**, pick the stick, click the gear icon, **Format Partition**, type **FAT**.

   The two things that matter: **MBR** and **FAT32**. Anything else won't work on a PS3. Before clicking Start,
   check the name and size shown are your USB stick: formatting erases the drive you pick.
3. On the stick, make a folder called `PS3` (capital letters). Inside it, make a folder called `UPDATE`.
4. Copy the HFW `.PUP` file into `PS3/UPDATE/`. Rename it to exactly **`PS3UPDAT.PUP`**. (On Windows, turn on
   **View > File name extensions** first, so you can see the `.PUP` ending.)
5. Check that the file isn't damaged. Get its MD5:
   - *Windows:* open PowerShell and type `Get-FileHash E:\PS3\UPDATE\PS3UPDAT.PUP -Algorithm MD5` (change `E:` to
     your stick's letter).
   - *Linux:* in a terminal in that folder, type `md5sum PS3UPDAT.PUP`.

   It must match the MD5 on the site (capital or small letters don't matter). Doesn't match? Download it again.
6. Copy the webMAN MOD `.pkg` straight onto the stick, next to the `PS3` folder (not inside it).
7. Eject the stick safely.

#### Part 0, step C: install HFW (two times)

You install HFW twice. That's normal and recommended: it makes the PS3's two copies of its system software match.
It's needed even if the PS3 already has the same version number.

1. Plug the stick into the PS3. Check that it shows up (for example in the **Video** column).
2. **First time, from the menu:** **Settings > System Update > Update via Storage Media**. Press X, accept, pick
   **Start**. The PS3 copies it, restarts, and asks you to press the **PS button**. Press it, then wait.
   **Don't turn it off.** If the bar jumps to 100% and it restarts, that's normal: it worked.
   - It says it can't update, or that it's the same version? That's fine: do the Safe Mode way below twice.
3. **Second time, through Safe Mode:**
   1. Connect the controller to the PS3 with its USB cable.
   2. Turn the PS3 off.
   3. On the console, hold the **power button**. It turns on, then turns off again. Let go.
   4. Hold the **power button** again. Keep holding until you hear **two quick beeps**. Let go.
   5. The Safe Mode screen asks you to press the PS button. Press it.
   6. Pick **System Update**, press X. Press **Start and Select together**. Accept, press X. Wait until it
      restarts by itself. **Don't turn it off.**
4. If it asks to set up the picture again, press X / pick **Yes**. The PS3 looks the same as before: that's right.

#### Part 0, step D: install HEN

The PS3 must be connected to the internet for this step (only this once).

1. Open **Network > Internet Browser**.
2. Clean the browser first. Press **Triangle**, then:
   - **Tools > Confirm Browser Close: Off**
   - **Tools > Home Page: Use Blank Page**
   - **Tools > Delete Cookies**, **Delete History**, **Delete Cache** and **Delete Authentication Information**
3. Press O to close the browser. Open it again.
4. Press **Start**, type **`http://ps3xploit.me`**, press Start again.
5. Press **Select** to bookmark the page.
6. Pick **PS3HEN > HEN Auto Installer**. A file downloads. Press **Select** to bookmark this page too.
7. Close the browser. Open it again. Press **Select** and open the **HEN Auto Installer** bookmark.
8. Press X on **Auto install HEN**. **Don't touch the controller.** It downloads and installs a package, then the
   PS3 restarts by itself.
   - An error, or it freezes? Restart the PS3 (hold the power button if needed) and do steps 7 and 8 again.
9. The **Game** column now has **Enable HEN**. Press X on it and wait. When **Package Manager** shows up in the
   Game column, HEN is on.

**Every time you turn the PS3 on** (or after playing a PS2 game), select **Enable HEN** again. No Package Manager
means HEN isn't on: select Enable HEN again, or restart and try again. Error **80010017** when opening an app means
the same thing. After this step, HEN doesn't need the internet anymore.

#### Part 0, step E: install webMAN MOD

1. Make sure HEN is on (Package Manager is in the Game column). Plug in the stick.
2. **Game > Package Manager > Install Package Files > Standard**. Pick the webMAN MOD installer. Press X.
3. In the **Game** column, highlight the **webMAN MOD** installer you just installed. **Hold the L1 button** and,
   while holding it, press **X**. (Holding L1 installs the full version.) It installs and restarts the PS3.
4. Select **Enable HEN** again. A few seconds later, a message says webMAN MOD is loaded and shows the PS3's
   address. Done: the PS3 is ready for the oracle.
5. **Is the fan suddenly loud?** webMAN MOD controls the fan. In the **Game** column, open **webMAN Games >
   webMAN Setup**. Set the fan to **Dynamic fan control (Auto)** at about **68 °C**, choose **Save**, and restart.
   This matters here, because the oracle keeps the PS3 busy for a long time.

### Step by step: installing it on the PS3 (no experience needed)

Do one step at a time. Don't skip any. Each step is one thing to do.

**Words you'll see:**

- *XMB* is the PS3's main menu, the one with the row of icons (Settings, Game, and so on).
- *HEN* and *custom firmware (CFW)* are what let a PS3 run homemade apps. Don't have one yet? Do the "First time
  only" section above first.
- *webMAN MOD* is a helper that runs on the PS3. It lets your PC send files to the PS3.
- *The PS3's address* (its IP address) is a number like `192.168.1.50`. Your PC uses it to find the PS3.
- *The package* is the file `ps3-math-node.gnpdrm.pkg`. The builder makes it in the oracle folder. It is the app,
  packed into one file.

#### Part A: get the PS3 ready (every time)

1. Turn on the PS3.
2. Do you use HEN? If you don't know, you probably do.
   - **Yes, HEN:** On the XMB, go to the **Game** column. Find the entry called **PS3HEN** (or **Enable HEN**).
     Press X. Wait until the screen says **"Welcome to PS3HEN"**. You must do this every time you turn on the PS3.
   - **No, custom firmware:** skip this step.
3. Wait 10 seconds. A small message appears in the top corner. It is from webMAN MOD and shows a number like
   `192.168.1.50`. Write this number down. It is the PS3's address.
4. Missed the message? Find the address this way:
   1. On the XMB, go to **Settings**.
   2. Pick **Network Settings**. Press X.
   3. Pick **Settings and Connection Status List**. Press X.
   4. Find the line **IP Address**. Write that number down.
   5. Press O to go back.
5. Is **PS3 Math Oracle** open on the TV? Then close it: on its screen, pick **Exit** and press X. Then do it a
   second time.
6. Check that your PC and your PS3 use the same internet box (router). They must be on the same home network.
   Guest Wi-Fi won't work. A VPN on the PC won't work; turn it off.

Now pick **one** of the three ways below. Start with Way 1. Only try the next way if the one before didn't work.

#### Way 1: let the builder send it (easiest)

1. Open the builder on your PC. Its steps are along the top: **Consoles, Settings, Build, Install, Test**.
2. Click **Settings**.
3. In the **PlayStation 3** box, find **Connect by**. Make sure it says **Network**.
4. Click the address box next to it. Type the number you wrote down, like `192.168.1.50`.
5. Click **Build** at the top.
6. Press **1. Get PS3 tools**. Wait until it says it's done. (Only needed the first time. It takes a few minutes.)
7. Press **2. Build PS3 package**. Wait until it says it's done.
8. Click **Install** at the top.
9. Press **Send to PS3**. A window asks if you're sure. Click **Yes**.
10. Look at the TV. A message says it is installing. Wait until it disappears.
11. On the PS3, go to the **Game** column. Find **PS3 Math Oracle**. Press X to open it.
12. Done. The app's screen shows the address your PC will use.

(Using garlic-queue instead of the builder? Press **Make the PS3 app and install it**. It does steps 5 to 10.)

If the builder says it can't reach the PS3, go back to Part A and check every step. Still not working? Try Way 2.

#### Way 2: send it yourself with FileZilla

FileZilla is a free program that copies files from your PC to the PS3 over your home network. Get it from
filezilla-project.org (pick *FileZilla Client*, not *Server*) and install it.

1. Open FileZilla.
2. At the top there are four boxes. Fill them in like this:
   - **Host:** the PS3's address, like `192.168.1.50`
   - **Username:** `anonymous`
   - **Password:** leave it empty
   - **Port:** `21`
3. Click **Quickconnect**.
4. A window may ask about an "insecure" or "unencrypted" connection. That's normal for a PS3. Click **OK**.
   (A network cable on the PS3 is faster and more reliable than Wi-Fi for this.)
5. The right half of FileZilla now shows the PS3's folders. Double-click **dev_hdd0**.
6. Look for a folder called **packages**.
   - **It's there:** double-click it.
   - **It's not there:** right-click an empty spot, pick **Create directory**, type `packages`, click **OK**.
     Then double-click **packages**.
7. The left half of FileZilla shows your PC's folders. Find the oracle folder. Find the file
   **ps3-math-node.gnpdrm.pkg** in it.
8. Drag that file from the left half to the right half.
9. Wait. At the bottom, the copy shows as finished under **Successful transfers**.
10. Close FileZilla.
11. On the PS3, go to the **Game** column.
12. Pick **Package Manager**. Press X.
13. Pick **Install Package Files**. Press X.
14. Pick **PS3 System Storage**. Press X.
15. Pick **ps3-math-node.gnpdrm.pkg**. Press X. Wait until it says it's done. Press X.
16. In the **Game** column, find **PS3 Math Oracle**. Press X to open it.

If FileZilla says it can't connect, go back to Part A. If the PS3 says the file is broken, do steps 1 to 15 again.

#### Way 3: use a USB stick (no network needed)

You need a USB stick. Most sticks of 32 GB or smaller work as they are. If yours doesn't show up on the PS3,
it needs formatting as **FAT32** on a PC first (that erases the stick).

1. Plug the USB stick into your PC.
2. Copy the file **ps3-math-node.gnpdrm.pkg** onto the stick. Put it straight on the stick, not inside a folder.
   (garlic-queue's **Copy the .pkg to a USB stick** button does this for you.)
3. Take the stick out of the PC safely (eject it first).
4. Plug the stick into the PS3. If the PS3 has more than one USB port, use the one on the far right.
5. On the PS3, go to the **Game** column.
6. Pick **Package Manager**. Press X.
7. Pick **Install Package Files**. Press X.
8. Pick **Standard**. Press X.
9. Pick **ps3-math-node.gnpdrm.pkg**. Press X. Wait until it says it's done. Press X.
10. In the **Game** column, find **PS3 Math Oracle**. Press X to open it.

#### Something went wrong?

| What happened | What to do |
|---|---|
| The builder or FileZilla can't connect | Check the address again (Part A, step 4). On HEN, do Part A step 2 again. Turn off any VPN on the PC. |
| There's no **Install Package Files** in the menu | On HEN: do Part A step 2, then look again. On CFW: restart the PS3. |
| The package isn't in the list | On a stick: the file must be straight on the stick, not in a folder. The stick must be FAT32. |
| The PS3 says the data is broken or corrupted | The copy got cut off. Send it again. |
| **PS3 Math Oracle** isn't in the Game column | Restart the PS3 once and look again. |
| The app freezes or the screen stops changing | Hold the power button to turn the PS3 off, turn it on (and run Enable HEN). Then open `http://<PS3 address>/dev_hdd0/game/MATHV0001/USRDIR/boot.log` in a browser on the PC: it lists each startup step, and a "STUCK" line says where the app stopped. Send that file along when you ask for help. |

**Updating later:** build again and install the same way. The new version replaces the old one by itself.

**For advanced users:** webMAN MOD can also install a package that is already on the PS3 from any browser. Open
`http://<PS3 address>/install_ps3/dev_hdd0/packages/ps3-math-node.gnpdrm.pkg` (or
`.../install_ps3/dev_usb000/ps3-math-node.gnpdrm.pkg` for a USB stick). If FTP hangs while listing folders,
switch FileZilla to passive mode.

## Xbox 360: first time only (Peer Pressure soft mod)

A normal Xbox 360 only runs Microsoft's games. To start the oracle it needs a way to start **XeLL**, a small
loader. On a 360 that isn't modded, the easiest and safest way is **Peer Pressure**, a free soft mod by grimdoomer.
It isn't included with this project: you download it yourself in step C (one file, free). Already have RGH, JTAG
or Peer Pressure with XeLL? Skip to the next section.

This takes about an hour, once. Do one step at a time. Don't skip any.

**Words you'll see:**

- *XeLL* is a tiny program that starts homemade programs, like the oracle, from a USB stick.
- *Soft mod* means no opening the console and no soldering. Everything is done with a USB stick.
- *Guide button* is the big round X button in the middle of the controller.
- *Sync button* is the small button on the front of the console you press to connect a controller.

**Stuck? Get help:** MrMario2011 (https://www.youtube.com/@MrMario2011) has clear, beginner-friendly Xbox 360
modding videos. His Peer Pressure beginner guide, https://youtu.be/G8ceM_xXlO8, shows every step below on screen
(this guide follows it). Watching it next to these steps helps a lot. Get the files themselves from the official Peer Pressure page, not from video descriptions, and if a
video and this guide disagree, Peer Pressure's own install guide
(https://github.com/grimdoomer/Xbox360PeerPressure/wiki/Installation) is right.

#### Step A: check that your 360 can use Peer Pressure

1. **The original big Xbox 360 (white or black, with a curved front):** yes, all of them work.
2. **The Xbox 360 S (slim, black):** look at the sticker on the back of the console. Find the power numbers.
   - **12V 10.83A:** yes, it works.
   - **12V 9.6A:** no, Peer Pressure can't work on it. Use Bad Update instead (next section).
3. **The Xbox 360 E (the last model, flat and two-tone gray):** no, Peer Pressure can't work on it. Use Bad
   Update instead (next section).

Not sure? Don't worry: on a 360 that can't use it, the installer shows red text, greys out its options and
changes nothing.

**You also need:**

- A **hard drive** inside the 360 (in the slot on the top of the big model, or the side of the slim one). It must
  be a real spinning hard drive, 2 TB or smaller. A normal Microsoft one is fine, and so is any 2.5-inch laptop
  hard drive. **Not an SSD** (solid state drive): Peer Pressure doesn't work with those.
- A USB stick you can erase (2 TB or smaller; any normal stick).
- A PC with internet, to download the files.

#### Step B: safety rules (read them all)

- **Make the backup in step E. Never skip it.** Peer Pressure changes the console's own system memory. The backup
  is what can fix the console if anything ever goes wrong.
- **Keep the backup forever,** in two places: the `SystemBackups` folder from the stick, on your PC and somewhere
  else (another stick, cloud storage). Never share it: it holds your console's private key.
- **Never turn off or unplug the 360 while the installer is working.** Put the controller down and wait.
- **Download Peer Pressure only from its official page,** https://github.com/grimdoomer/Xbox360PeerPressure.
  Never from video descriptions or other sites.
- **"Format HDD"** in the installer erases everything on the hard drive. Use it only for an empty or new drive.
- **In the installer, use only the options this guide names.** Never "Uninstall Without Backup", and never untick
  "Create System Backup".
- **Don't do it when the power might cut** (storms, loose plugs), and don't pull the USB stick out while the
  installer runs.
- **Keep the console off Xbox Live while the mod is on.** Tick "Disable XBL In Retail Mode" (step E), and use an
  offline profile. Going online with a modded console can get it banned.
- **The Rock Band Blitz demo download is just a folder of game files.** If what you downloaded has a `.exe` or
  asks you to run anything on your PC, delete it and don't open it.
- **When formatting anything, check you picked the right drive.** Formatting erases it.
- **Don't install Dashlaunch** or its plugins: Peer Pressure doesn't support them.
- **Use an offline profile** (one that isn't on Xbox Live) when you use homemade programs.
- If anything acts strange later, turn the 360 off, then **hold the sync button and press the power button**.
  Keep holding sync until the normal dashboard appears. That starts the 360 completely normally (no mod at all).

#### Step C: update the 360 to dashboard 17559

Peer Pressure needs exactly dashboard version **17559** (the last one Microsoft made).

1. On the 360: **Settings > System > Console Settings > System Info**. Look at the dashboard number.
2. It says **17559**? Good. Still do step 3, because the installer needs the file too, then skip steps 4 to 7.
3. On your PC, open https://www.xbox.com/system-update-usb and download the **USB update** for the console. Unzip
   it. You get a folder called **`$SystemUpdate`**.
4. Plug the USB stick into the 360. **Settings > System > Storage**, pick the stick, press **Y**, pick **Format**,
   **Yes**. (This erases the stick.)
5. Plug the stick into your PC. Copy the **`$SystemUpdate`** folder onto the top of the stick.
6. Plug the stick into the 360. It asks to update: pick **Yes**. Wait. **Don't turn it off.** It restarts by
   itself.
7. Check step 1 again: it now says 17559.

#### Step D: make the USB stick

1. Plug the stick into the 360. **Settings > System > Storage**, pick the stick, press **Y**, pick **Format**,
   **Yes**. (Already did this in step C? Skip it.)
2. Plug the stick into your PC. Copy the **`$SystemUpdate`** folder from step C onto the top of the stick (if it
   isn't there already).
3. **Download Peer Pressure:**
   1. Open https://github.com/grimdoomer/Xbox360PeerPressure/releases.
   2. Under the newest release, click **SoftmodInstaller.zip** (click **Assets** first if the list is closed).
      Your browser saves it, usually in Downloads.
   3. Move that file into the oracle folder's `x360/peer-pressure/` folder. Don't unzip it.
4. In the builder, go to **Settings**. In the **Xbox 360** box, find **USB stick folder**. Click **Browse** and
   pick the stick.
5. Click **Install** at the top. Press **Put Peer Pressure on the stick (first time only)**. Wait for **[OK]**.
   It checks that the file really is Peer Pressure's installer first. (By hand instead: unzip
   `SoftmodInstaller.zip` and copy its `BadUpdatePayload` and `Content` folders onto the stick; say **yes** to
   merge.)
6. You also need the free **Rock Band Blitz demo**: Peer Pressure starts from it. The official Peer Pressure
   install guide, https://github.com/grimdoomer/Xbox360PeerPressure/wiki/Installation, links where to get it.
   Unzip it. Copy its **Content** folder onto the top of the stick. When your PC asks, say **yes** to merge
   (both folders are called Content; that's fine).
7. The stick now has three folders at the top: **$SystemUpdate**, **BadUpdatePayload** and **Content**. Nothing
   else should be at the top, especially no `updflash.bin` or `updxell.bin` (those rewrite the 360's memory; the
   builder refuses a stick that has them). Eject it safely.

#### Step E: install Peer Pressure on the 360

1. Make sure the hard drive is in the 360.
2. **Sign out** of your profile: press the **Guide button**, go to **Settings > Profile > Sign-In Preferences**,
   set auto sign-in **off**, then sign out (press **X** in the Guide).
3. **Disconnect the internet:** unplug the network cable from the 360, or forget the Wi-Fi in **Settings >
   System > Network Settings**. You can connect again afterwards.
4. Plug the stick into the 360.
5. Go to **Games > My games** (or **My games & apps**). Find **Rock Band Blitz**. Open it.
6. At its title screen, press **A**. If it asks where to save, pick the USB stick.
7. The screen says **"Running exploit..."**, goes black, then the Peer Pressure installer appears. (Nothing
   happens? The files aren't in the right place on the stick: do step D again.)
8. Read the warning. Accept it if you want to continue.
9. Check two things on the screen:
   - The **hard drive** is found. (Not found? Turn the 360 off and push the drive in firmly.)
   - **Install Softmod** isn't greyed out, and there's no red text about the console. (Greyed out or red text
     about Corona or Winchester? Your 360 can't use Peer Pressure. Turn it off; nothing was changed.)
10. Red text saying the hard drive is **unformatted**? Only then: go to **Format HDD**, pick **Format FATX**, **Yes**.
    This erases the hard drive. Then go back.
11. Pick **Install Softmod**. Press A.
12. Make sure these are ticked:
    - **Create System Backup**: must be ticked. **This is the most important part.**
    - **Disable XBL In Retail Mode**: recommended. It keeps the console off Xbox Live when the mod is off, to keep
      it from being banned.
    - **Install Extras**: tick it, then pick **Xell**. (This lets the eject button start XeLL, and so the oracle.)
13. Pick **Full Install**. Press A. **Put the controller down.** It makes the backup, then installs. Don't touch
    anything until it says it's done. Press **OK**.
14. It says the console needs to restart. Press **A**. The 360 turns itself off.
15. **Before turning it on again:** take the stick to your PC. Open **BadUpdatePayload > SystemBackups**. Copy the
    whole **SystemBackups** folder to your PC and to a second place (see step B). This is your backup.
16. Put the stick back in the 360 and turn it on with the **power button**. It takes a few seconds longer than
    before, and the ring lights may flash **red**: that's normal, it means Peer Pressure is working.
17. The dashboard appears. Check: press the **Guide button**, go to **Settings**. You see **Softmod Settings**.
    Done. You can reconnect the internet now.

**Three ways to turn the 360 on from now on:**

| How | What starts |
|---|---|
| The **power button** (or controller) | The 360 with Peer Pressure (normal use) |
| The **eject button** | XeLL, which starts the oracle from the stick (step F) |
| Hold **sync**, press the **power button**, keep holding sync | The 360 completely without the mod |

(Holding **sync** while turning it on with the eject button or the controller starts Peer Pressure's safe mode:
the mod runs, but your softmod settings are ignored.) If you ticked *Disable XBL In Retail Mode* and want Xbox
Live in the no-mod mode: **Settings > Family Settings**, password **0000** (or press Y four times), allow Xbox Live
access.

#### Step F: start the oracle

1. Do the next section, "Starting it on the Xbox 360": it puts the oracle (`xenon.elf`) on the stick.
2. Plug the stick and a network cable into the 360.
3. With the 360 off, **press the eject button** instead of the power button. XeLL starts the oracle. The TV shows
   its address.
4. To use the 360 normally, turn it off and on with the power button.

**Updating Peer Pressure later:** it checks for updates by itself when the 360 is online. Without internet:
download **UpdateData.zip** from the same releases page, make a folder called `$SoftmodUpdate` at the top of a
FAT32 stick, put `UpdateData.zip` in it (don't unzip it), plug it in and turn the 360 on. It asks if you want to
update.

**Removing Peer Pressure:** start the installer again (step E, 4 to 8), pick **Uninstall Softmod > Restore
System Backup**. That puts the console back exactly as it was.

### Xbox 360 that can't use Peer Pressure: Bad Update (every model)

For a 360 S with the **12V 9.6A** sticker or a **360 E**, use **Bad Update** instead. It works on every 360 and
changes nothing permanently: it runs from the USB stick, and the 360 is completely normal again when you turn it
off. The catch: you start it again after every power-on, and it can take a few tries each time.

**Stuck? Get help:** MrMario2011's Bad Update guide, https://youtu.be/S4xyqbkK51w, and his "XeLL on Bad Update"
guide, https://youtu.be/KYuODJZGfuw, show every step below on screen (this guide follows them).

**Safety rules:** the same as Peer Pressure's step B (official downloads only, check the drive before formatting,
stay off Xbox Live, use an offline profile). Bad Update installs nothing, so it can't break the console.

#### Step 1: get the 360 ready

1. The dashboard must be **17559**: do Peer Pressure's step C.
2. Only **one** USB stick plugged in while starting Bad Update.
3. **No Rock Band content on the console:** **Settings > System > Storage**, open the hard drive, **Games and
   Apps**, look under **R**. Move any Rock Band games or songs to another stick (press **Y > Move**) or delete
   them.
4. Disconnect the internet (unplug the network cable, or forget the Wi-Fi).
5. Make an **offline profile** just for this: press the **Guide button**, **Create Profile**, don't link it to
   Xbox Live.

#### Step 2: make the USB stick

1. Format the stick on the 360: **Settings > System > Storage**, pick the stick, press **Y**, **Format**, **Yes**.
2. On your PC, download (unzip each with 7-Zip, https://www.7-zip.org):
   - **Bad Update:** https://github.com/grimdoomer/Xbox360BadUpdate (newest release).
   - **XeUnshackle:** https://github.com/Byrom90/XeUnshackle (newest release).
   - **Rock Band Blitz demo:** https://archive.org/download/rbblitz-trial
   - **XeLL Launch** (starts XeLL from Bad Update): https://github.com/alex-free/xell-reloaded/releases (newest).
   - **Only if your 360 isn't a 360 E:** the older XeLL,
     https://github.com/Free60Project/Xell-reloaded/releases/download/v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz
     (unzip it twice: first the `.gz`, then the `.tar`).
3. Copy onto the top of the stick:
   1. From Bad Update's **Rock Band Blitz** folder: the **BadUpdatePayload** and **Content** folders.
   2. Everything from the XeUnshackle folder except its readme. Say **yes** to merge.
   3. The **Content** folder from the Rock Band Blitz demo. Say **yes** to merge.
4. Make a folder called **Apps** on the stick. Copy the **XeLL Launch** folder into it.
5. **Only if your 360 isn't a 360 E:** in that XeLL Launch folder, delete **xell.bin**. From the older XeLL, copy
   **xell-2f.bin** (the version for Bad Update) into the folder and rename it to **xell.bin**. (The new xell.bin
   only works on the 360 E; the old one works on every other model.)
6. Check the top of the stick has no `updflash.bin` or `updxell.bin` (they rewrite the 360's memory). Eject it.

#### Shortcut for step 2: BadBuilder (Windows)

BadBuilder (https://github.com/Pdawg-bytes/BadBuilder, newest release) does most of step 2 for you: it formats
the stick and puts Bad Update, XeUnshackle, Aurora and XeXMenu on it, and the 17559 dashboard update if you ask.
Its releases are Windows programs that need **Run as administrator**. On Linux (or anywhere), the builder's own **Make the Bad Update stick** button does the same from your downloads: see `x360/badupdate/ABOUT.md`.

1. Download the **XeLL Launch** zip (step 2's list) first, and on a 360 that isn't a 360 E do step 2's point 5 to
   its folder before zipping it again.
2. Start BadBuilder. Pick **BadUpdate** as the exploit and **XeUnshackle** as the bootstrap. Pick the stick
   carefully: BadBuilder **erases** the drive you choose.
3. In its homebrew menu, add the XeLL Launch zip as custom homebrew and make it the **default launch**, so
   XeUnshackle starts XeLL (and so the oracle) by itself after Bad Update.
4. Let it build the stick. Then check: the stick has XeLL Launch's folder with its **xell.bin** next to its `.xex`,
   and no `updflash.bin` or `updxell.bin` at the top.
5. Go on with step 3, then step 4. (With XeLL Launch as the default launch, step 4's point 3 happens by itself.)

#### Step 3: start Bad Update (every time you turn the 360 on)

1. Plug in the stick. Sign in to the offline profile.
2. **Games > My games**, open **Rock Band Blitz**, press **A** at its title screen.
3. It says **"Running exploit..."**. Put the controller down and wait. Red or moving lights are normal.
4. **Frozen** (nothing moves, no music)? Or nothing after **20 minutes**? Turn the 360 off and on, and try again.
   A few tries is normal.
5. It worked when the screen says you're running **XeUnshackle**.

#### Step 4: start the oracle

1. Do the next section, "Starting it on the Xbox 360": it puts the oracle (`xenon.elf`) on the top of the stick.
2. Plug the stick and a network cable into the 360. Start Bad Update (step 3).
3. Open **Apps > XeLL Launch** on the stick (from Aurora, or any file manager such as XeXMenu) and start it.
4. The screen turns blue (XeLL), then XeLL starts the oracle. The TV shows its address.

While XeLL itself is on screen, it shows the console's private keys and serves them on your home network. That's
fine at home; don't do this on a shared or public network. The oracle replaces XeLL as soon as it starts.

## Starting it on the Xbox 360: what goes where

Nothing is installed on the 360. XeLL (a small loader that runs instead of the dashboard) starts the oracle from
a USB stick each time, and the 360 is back to normal when you turn it off. **Copy to USB stick** (or garlic-queue's
**Make the 360 program and put it on the stick**) does the PC side.

**What the 360 needs first:** a way to start XeLL. RGH or JTAG consoles usually have it built in. A 360 that
isn't modded gets it from Peer Pressure (then the eject button starts XeLL) or, on models Peer Pressure can't
use, from Bad Update with XeLL Launch (sections above). The Xbox 360 E (Winchester) needs a
Winchester-compatible XeLL Reloaded build. A **network cable** goes in too (the oracle has no Wi-Fi), unless you
use the USB link cable below.

**What the build makes, in this folder:** `x360/xenon_oracle.elf32`, the program.

**The USB stick** (FAT32):

```
<USB stick>/
└── xenon.elf          the program, copied from x360/xenon_oracle.elf32 (XeLL looks for exactly this name)
```

Other files and folders on the stick don't matter: one stick can hold both the PS3's `.pkg` and the 360's
`xenon.elf` (the PS3 lists only `.pkg` files, and XeLL looks only for the names below). Keep these files off the
top of the stick: XeLL Reloaded looks for `updflash.bin`, `updxell.bin`, `kboot.conf`,
`xenon.z` and `vmlinux` before `xenon.elf` and starts the first one it finds. `updflash.bin` even rewrites the
console's flash memory. garlic-queue's copy refuses a stick that has any of them.

**On the 360:**

1. Plug the stick into any USB port, and the network cable into the 360.
2. Start XeLL: Peer Pressure, turn the 360 on with the eject button; Bad Update, start it, then open XeLL Launch;
   RGH/JTAG, power on the way your XeLL setup says (often with the eject button too).
3. XeLL finds `xenon.elf` and starts it. The TV shows the oracle's address, the board and the USB link state.

To run it again later, start XeLL again with the stick in. After building a new version, copy it to the stick
again (it replaces the old `xenon.elf`).

## On the console: TV panel, keyboard, mouse and pad

Both programs show the same control panel on the TV: the address to open on your PC, the server state, the key
(hidden until you ask), the board, request counts, and a row of buttons. Use whichever you have plugged in:

| | PS3 | Xbox 360 |
|---|---|---|
| Move between buttons | D-pad or arrow keys | D-pad or arrow keys (LB/RB too) |
| Press | Cross, Enter or Space | A, Enter or Space |
| Cancel a confirm | Circle or Esc | B or Esc |
| Shortcut | the key shown in ( ), e.g. **T** self-test | the same |
| Mouse | point and click | point and click |

Buttons: start/stop the server, show/hide the key, **Self-test** (known exact results on the console's own
CPU, plus a repeatability check of the sweep generator) and **Speed test** (cases per second). PS3 also has
port -/+ (also L1/R1), save port and Exit; the 360 has Reboot and Power off. Exit, Reboot and Power off ask
for a second press.

USB keyboards and mice work on the PS3 as they are. On the 360, gamepads work with any libxenon; keyboards and
mice need two small hooks in libxenon's USB HID driver, which the builder adds when it builds the 360 tools
(*Get 360 tools*; if you built them before this, press it again and it rebuilds libxenon only). The patch also
caps the driver's report buffer, which upstream sizes for keyboards only.

## The web page on each console

Open the address shown on the TV. The page asks for the key, then offers:

- **Run an instruction:** search the console's instruction list (with each one's formula), pick an immediate
  from the allowed values, and fill only the registers that instruction uses. Vectors take 32 hex digits or
  four numbers (`1, 2.5, -3, 0`); floats take a number or the raw bits. The result is decoded: vector lanes as
  float and int, doubles, signed/unsigned integers, CR fields, XER and FPSCR/VSCR flags, plus the raw reply.
- **Sweep:** run up to 67 million generated cases through one instruction and get one hash, with the timing and
  the matching `oracle_client.py` command.
- **Math & bytes** (PS3): the expression solver and big-endian decoders.

Everything works from the keyboard: **/** jumps to the instruction box, **Enter** runs, arrow keys move between
tabs. The page is the same file (`oracle/page.html`) on both consoles.

## USB link: console to PC by cable (no network)

Either console can talk to the PC over a USB cable instead of the network, so nothing has to be on a network
at all. Consoles and PCs are all USB *hosts*, so a plain USB cable can't join them; the link uses two cheap
USB-to-serial adapters wired back to back:

| Part | What to buy |
|---|---|
| Console end | a USB-to-TTL serial adapter with a **Prolific PL2303** chip (USB id `067b:2303`, often listed as "PL2303HX" or "PL2303TA"), set to 3.3 V |
| PC end | any USB-to-TTL serial adapter Linux supports (PL2303, CH340, CP2102 or FTDI), set to 3.3 V |
| Wires | three jumper wires and two 1 kΩ resistors (see *Wiring safely* below) |

These are the small USB-stick boards sold for Arduino and Raspberry Pi projects. Wire **TX to RX, RX to TX,
GND to GND**, and leave the power pins (5V / 3.3V / VCC) unconnected.

> **Warning: no USB cable works on its own.** Never join the console and the PC with a plain USB cable of any
> kind: USB-A to USB-A, USB-A to USB-C, USB-C to USB-C, or any of these with an adapter that changes the plug.
> The console and the PC are both USB *hosts* and each puts 5 V on the cable, so such a cable ties two power
> supplies together. It can damage the console's or the PC's USB port, and it can't carry data anyway.

**Check the console-end adapter before plugging it into a console.** Plug it into the PC and run `lsusb`; it
must show `067b:2303 Prolific Technology, Inc. PL2303 Serial Port`. Shop listings often name the chip wrongly.

**These don't work for the link:**

| Cable or adapter | Why |
|---|---|
| Any plain USB cable (A-A, A-C, C-C, with or without plug adapters) | two hosts and two 5 V supplies joined: can damage the ports (see the warning above) |
| "USB data transfer" / "PC-to-PC link" / Easy Transfer cables | a bridge chip (e.g. PL25A1, PL27A1) the consoles have no driver for |
| FTDI "USB null-modem" cables | the console end would be an FTDI chip; the consoles drive only the PL2303 |
| CH340, CP2102, FTDI or newer Prolific chips (ids such as `067b:23a3`) at the **console** end | not the PL2303 HX/TA the console drivers support (fine at the PC end) |
| USB-to-RS-232 adapters (9-pin DB9 plug) | RS-232 is reliable only to about 115,200-230,400 baud and the link runs at 921,600; and never wire an RS-232 plug's ±12 V pins to TTL pins |

**PlayStation 3 cable**

- **What goes in the PS3:** the PL2303 USB-to-TTL adapter (console end), in any of the PS3's USB ports (front ports on
  every model). Check it shows `067b:2303` in `lsusb` on the PC first. The PS3 needs nothing else: its own system
  USB driver interface runs the adapter.
- **What goes in the PC:** the second USB-to-TTL adapter, wired to the first as in *Wiring safely* below.
- **Order:** start the oracle app on the PS3, then plug in the adapter (or plug it in first; either works). The TV
  panel shows "USB link: PL2303 cable connected". The link only works while the oracle app is running.
- **In the builder:** set *PS3 USB link cable* to the PC end (for example `/dev/ttyUSB0`). Installing the `.pkg`
  still uses the network (webMAN MOD FTP); without a network, copy the `.pkg` to a FAT32 USB stick and install it
  from the XMB with Package Manager, then use the cable for everything else.
- **Don't** plug a USB cable from the PS3 straight into the PC, including the PS3 controller's charging cable: it
  doesn't connect the two, and a USB-A to USB-A cable (or A-to-C with a C-to-A adapter) can damage both ports.
- **Bluetooth instead of the cable:** see *Bluetooth adapter link* below (a USB Bluetooth adapter in the PS3).

**Xbox 360 cable**

- **What goes in the 360:** the PL2303 USB-to-TTL adapter, in any USB port the XeLL USB stick isn't using (front
  or back), on any model. Check `067b:2303` first.
- **Needs** the builder's libxenon patch (*Get 360 tools*; press it again if you built the tools before).
- **Order:** start the oracle from XeLL, then the TV panel shows "USB link: PL2303 cable connected".
- **Don't** use a USB cable between the 360 and the PC (same reason as above), and don't use the 360's Play & Charge
  or controller cables for this.
- **Bluetooth instead of the cable:** see *Bluetooth adapter link* below (a USB Bluetooth adapter in the 360).

**Wiring safely (no short circuits):**

```
 console PL2303                         PC adapter
   TXD ----[ 1 kΩ ]-------------------- RXD
   RXD -------------------[ 1 kΩ ]----- TXD
   GND -------------------------------- GND
   5V / 3V3 / VCC   (not connected)      5V / 3V3 / VCC   (not connected)
```

- **Put a 1 kΩ resistor in each TX wire** (any 1/8 W or 1/4 W resistor). Then even a wiring mistake (TX to TX,
  TX to GND, a loose wire touching a pin) lets through at most about 3 mA, which can't damage either adapter, the
  console or the PC. At 921,600 baud the resistors don't affect the signal.
- **Never connect the power pins** (5V, 3V3, VCC) between the adapters: two supplies wired together can fight and
  overheat. Each adapter is powered by its own USB port.
- **Same voltage on both:** set both adapters' voltage jumpers to 3.3 V. A 5 V output into a 3.3 V-only input can
  damage it (the resistors limit this too, but don't rely on them for it).
- **Insulate the joints** (heat-shrink or the jumper wires' own housings) so no bare metal can touch anything,
  and make the wiring with both ends unplugged.
- **Nothing inside the consoles is touched:** the cable goes into a normal USB port, which supplies the adapter
  and is current-limited by the console. Keep the console and the PC on the same power strip so their grounds
  match (the GND wire then carries no current).
- If a port or adapter ever gets warm, unplug it and check the wiring. Plug the PL2303 into
any USB port on the console and the other end into the PC. The TV panel shows "USB link: PL2303 cable connected".

On the PC, either set **USB link cable** (desktop: *Advanced settings*; web: the console's settings) to the PC
end, for example `/dev/ttyUSB0`, and the builder's tests, status and compare use the cable; or run the bridge
yourself:

```sh
python3 tools/usb_bridge.py --serial /dev/ttyUSB0 --port 8095
python3 tools/oracle_client.py selftest --x360 http://127.0.0.1:8095
```

The bridge listens on 127.0.0.1 only and passes each request over the cable, so the web page, the client and
the MCP tools work unchanged at `http://127.0.0.1:8095/`. Your user needs access to the device (on most systems:
`sudo usermod -aG dialout $USER`, then log in again).

- **Speed:** 921,600 baud, about 90 KB/s each way: an `/exec` takes tens of milliseconds, a 400-record batch one
  to two seconds, and sweeps stay fast because only the hash comes back. The network is faster for big batches.
- **Reliability:** every frame has a CRC, every frame the PC sends is acknowledged, and damaged reply frames are
  sent again one by one, so a bad wire gives an error or a slow answer, never a wrong one. (Tested with up to
  0.3% of bytes dropped or corrupted.)
- **Security:** the key and the same checks apply as over the network, and *Stop server* on the TV stops the
  cable too. The cable reaches only the PC it is plugged into. The builder only opens serial ports
  (`/dev/tty*` or `/dev/serial/by-id/...`), one per console and never shared with another bridge, and reopens
  the port by itself after a replug. Each request carries its own tag, so a late reply to a request that timed
  out is never taken for the next one.
- **Requirements:** PS3: nothing extra (the system's USB driver interface). 360: the builder's libxenon patch,
  which turns on libxenon's PL2303 driver (*Get 360 tools*; press it again if you built the tools before).
- **Not yet run on hardware**, like the rest: the PL2303 set-up follows the Linux driver, but if the TV panel
  says the set-up failed, replug the adapter and tell us which PL2303 version it is.

## Bluetooth adapter link: PS3 or 360 to PC without cables

Plug a USB Bluetooth adapter into the console and the PC connects to it as an ordinary Bluetooth serial port. It
carries the same requests as the USB link cable, much faster than the keyboard link below, on both consoles, and
the PC side works on Linux and Windows with the PC's own Bluetooth.

- **What goes in the console:** any plain, standard USB Bluetooth adapter, the generic kind that needs no driver
  of its own. Both consoles take any adapter that reports the standard Bluetooth class. The cheap "Bluetooth 4.0"
  / "CSR 4.0" dongles (CSR8510 chip, USB id `0a12:0001`) are the safe pick. Broadcom BCM20702 ones (`0a5c:21e8`,
  ASUS USB-BT400 `0b05:17cb`) work too. Adapters that need a firmware download (most newer Realtek and Intel
  ones, often sold as "Bluetooth 5.x") don't; the TV then says the adapter didn't answer. Any USB port; on the 360, not the XeLL stick's port.
  The PS3's own Bluetooth (controllers, headsets) is never touched.
- **360:** needs the builder's libxenon patch (*Get 360 tools*; press it again if you built the tools before).
- **Order:** start the oracle app, plug in the adapter (or plug it in first). The TV's *BT adapter* line shows
  "ready at 00:1A:7D:DA:71:13 (PIN 1234)" with that adapter's address.
- **On the PC:** in the builder pick *Connect by: BT adapter* and type that address, or run
  `python3 tools/usb_bridge.py --bluetooth 00:1A:7D:DA:71:13 --port 8095` and use `http://127.0.0.1:8095`.
  No pairing is needed. If the PC asks for a PIN anyway, it's the one on the TV (it changes each time the app
  starts; remove the console from the PC's Bluetooth list if the PC then refuses to connect).
- **One PC at a time.** The TV says "linked to PC ..." while it is connected.
- **Security:** the API key is checked on every request, as over the network. Like the network link, the radio
  traffic isn't encrypted unless the PC pairs, so use it where you'd use the network link.
- **How:** `oracle/btadapter.c` is a small answering-only Bluetooth host shared by both consoles (HCI, L2CAP
  basic mode, RFCOMM with credit-based flow control, written from the Bluetooth Core and RFCOMM specifications);
  `oracle/ps3_btusb.c` and `oracle/x360_usbbt.c` drive the adapter's USB endpoints. `tools/test_btadapter.py`
  checks the host against a simulated adapter and PC stack, including lost credits, split USB packets, small PC
  buffers and refused requests.
- **Limits:** not tested on hardware yet. If the TV says the adapter didn't answer, try a CSR8510 adapter.

## Bluetooth link: PS3 to PC as a keyboard (PS3 only)

`tools/bt_bridge.py` pairs a Linux PC with the PS3 as a Bluetooth **keyboard**. Requests travel as key presses, and answers come back through the keyboard's indicator lights. Nothing is installed on the PS3 besides the oracle app, and no network is used. The script then serves the usual endpoints on `http://127.0.0.1:8097`, so the client, builder and MCP tools work with it unchanged. You still need the API key.

Setup (BlueZ):

1. In the builder, pick *Connect by: Bluetooth* for the PS3 and press **Copy start command**. That also installs the one extra library (dbus-next) into `.runtime/`.
2. While the script runs, stop bluetoothd from claiming keyboard connections: `sudo systemctl stop bluetooth`, then `sudo /usr/libexec/bluetooth/bluetoothd -n -P input &` (on some systems the path is `/usr/lib/bluetooth/bluetoothd`). To undo this afterwards: `sudo kill %1; sudo systemctl start bluetooth`.
3. The first time, run `sudo -E .runtime/env/bin/python tools/bt_bridge.py --pair`. On the PS3, go to Settings > Accessory Settings > Manage Bluetooth Devices > Register New Device and pick "Oracle Link Keyboard".
4. Start the oracle app, then run the command the builder's **Copy start command** button gives you. The TV shows "Bluetooth link : keyboard N".

How it works:

- **Requests:** each report presses 6 of 48 letter, digit and punctuation keys plus modifiers, which carries 29 bits. Messages carry a CRC-32. If a message arrives cut short, the PS3 reports how much arrived and the PC resumes from that point.
- **Answers:** 4 bits per light update. They go out in 8-byte blocks, each with its own check, so a missed update costs only the blocks after it. Every answer is tagged with its request's CRC, so an old answer is never taken for a new one.
- **Pacing:** the PC slows down when updates get lost and speeds back up when they stop.
- **Speed:** answers are much slower than requests. One instruction's result takes well under a second on a clean link. Prefer sweeps to big `/exec-bin` batches.

Safety and security:

- Only letters, digits and punctuation are pressed, plus F24 once, with all modifiers held, to announce the link. Enter, Esc, arrows, lock keys and anything else the system reacts to are never sent.
- After the announcement, the app takes that keyboard over completely, so its presses never reach the TV panel or the XMB.
- Pairing happens on the XMB, and the PS3 still checks the API key.
- Bluetooth is a radio link, but it only reaches the PS3 you paired with.

**Limits:** this works on the PS3 only. It hasn't been tested on hardware yet: the PS3's light-update path is untested, and the link is only checked in simulation, including with lost reports and lost light updates.

## Using it from your project

```sh
export PS3_API_KEY=...  X360_API_KEY=...     # keeps the keys out of shell history
python3 tools/oracle_client.py selftest --x360 http://192.168.1.60:8080   # always the IP address, not a name
python3 tools/oracle_client.py record   --x360 http://192.168.1.60:8080 --op 'vrsqrtefp128' --cases 5000 --out rsqrte.jsonl
python3 tools/oracle_client.py record   --x360 http://192.168.1.60:8080 --op 'v*128' --cases 100 --out vmx128.jsonl
python3 tools/oracle_client.py compare  --ps3 http://192.168.1.50:8080 --x360 http://192.168.1.60:8080 --op 'f*'
python3 tools/oracle_client.py rust     --in rsqrte.jsonl --out vmx128_cases.rs     # Rust test table
python3 tools/oracle_client.py c        --in rsqrte.jsonl --out vmx128_cases.h      # C/C++ header
python3 tools/oracle_client.py verify   --in rsqrte.jsonl --cmd "./my_model"        # check your model
```

### Sweeps: millions of cases per request

```sh
python3 tools/oracle_client.py sweep --x360 http://192.168.1.60:8080 --op vrsqrtefp128 --mode counter --field vb --count 1073741824
python3 tools/oracle_client.py sweep --ps3 http://192.168.1.50:8080 --x360 http://192.168.1.60:8080 --op 'f*' --count 10000000
```

In a sweep the console makes the inputs itself and sends back only a 64-bit hash of the results, so a request
covers up to 67 million cases instead of 400. `--mode random` uses seeded random and edge-case inputs;
`--mode counter --field vb` counts through every value (vector lanes take 4 values per case, so
`--count 1073741824` covers all 2^32 inputs of a vector estimate instruction). With both consoles, chunks whose
hashes differ are split until the exact differing inputs are found and printed. Request sizes adapt to about
1-2 s each.

To check your own emulator or recompiler over the same billions of cases, save the hashes with
`--hashes-out hashes.jsonl` and recompute them with your model: `oracle/sweep.py` defines the inputs of every
case (`gen_case`) and the hash (`hash_case`) exactly as the consoles compute them (the C code is in
`oracle/oracle_common.c` if your model is in C or C++).

**Masks: hash only the bits you model.** A model often leaves some output bits alone on purpose (the FPSCR's
sticky flags, CR0's summary bit, the high word of a 32-bit result). Without masks one such bit makes every chunk's
hash differ, and the real differences are lost in the noise. `--masks` names the bits that count, per output:
`vd`, `vscr`, `fd`, `fpscr`, `rd`, `xer`, `cr` (a name left out counts all its bits):

```sh
python3 tools/oracle_client.py sweep --ps3 http://192.168.1.50:8080 --op fadd --masks fpscr=0 --hashes-out h.jsonl
python3 tools/oracle_client.py sweep --ps3 http://192.168.1.50:8080 --op 'fcmp*' --masks fpscr=0,cr=0x0f000000
```

The console ANDs each output with its mask before hashing (`vd`'s mask applies to both 64-bit halves), and echoes
the masks back. Masks need the app built with this feature (`GET /api/status` says `"sweep_masks": true`); an older
app ignores them, so the client refuses rather than hash the wrong bits. All-ones masks give the same hash as no
masks. `oracle/sweep.py`'s `hash_case(..., masks=...)` computes the same masked hash on the PC.

**Replay: see the cases behind a hash.** Once a chunk's hash differs from your model's, `replay` runs that chunk's
cases one by one and writes them like `record` does (inputs and the console's outputs), so you can find the exact
case:

```sh
python3 tools/oracle_client.py replay --ps3 http://192.168.1.50:8080 --op fadd --seed 1 --start 65536 --count 256 --out c.jsonl
```

Use the same `--mode`, `--seed` and `--field` as the sweep. A replay is slow (about 400 cases per request), so
narrow the chunk first with smaller `--start`/`--count` sweeps, which are fast.

`verify` works with a model in any language: your program reads one JSON line per case on stdin
(`{"op", "imm", "word", "in": {...}}`) and prints one JSON line with the outputs it computes
(`{"vd": "0x...", "fd": "0x...", ...}`). `tools/example_model.py` is a 60-line example.

`record` options: `--fpscr` (rounding mode and exception enables going in; default 0, round to nearest) and
`--vscr` (default `0x00010000`, NJ set). Single-precision ops get single-representable inputs, as the Power ISA
requires.

**MCP:** **4. Export Portable MCP** writes `ps3_math_mcp.py`, `run_mcp.sh` and `mcp_config.json` for an AI
assistant, with `oracle_exec` (either console), `oracle_compare` (both) and `oracle_sweep` besides the PS3's
math tools.
These three files contain your keys and are ignored by git.

## The protocol

All requests except the page itself (`GET /`) need `X-API-Key`. Both consoles serve:

| Request | Answer |
|---|---|
| `GET /ops` | `{"target", "hash", "count", "record_size", "max_batch"}`; the client checks `hash` against its own table |
| `GET /ops-list` | every instruction name with its formula and allowed immediates (the web page's list) |
| `POST /exec` | one instruction as JSON, e.g. `{"op": "vrlimi128", "imm": [8, 0], "vd": "...", "vb": "..."}` |
| `POST /exec-bin` | 1-400 binary records of 160 bytes (layout in `oracle/oracle_common.h`), answered in place |
| `POST /exec-mem` | 360 memory instructions: 1-150 records of 416 bytes (a 160-byte record, then the 256-byte scratch buffer before; answered with it after) |
| `POST /sweep` | `{"op", "imm", "mode", "seed", "start", "count", "field"}` plus fixed operands and optional `"masks": {"vd": "0x...", ...}`; answers `{"hash", "ms", "masked"}` (and the masks it used) |
| `GET /api/status` | address, counters, table hash; `"sweep_masks": true` when `/sweep` takes masks |

Registers are fixed: **vD=v1 vA=v2 vB=v3 vC=v4, fD=f1 fA=f2 fB=f3 fC=f4, rD=r5 rA=r6 rB=r7 rC=r8.** Operands
keep the PowerPC's order: `fmadd` is fD = fA×fC + fB, `vmaddfp` is vD = vA×vC + vB, and `vmaddfp128` is
vD = vA×vB + vD (VMX128's multiply-adds read vD). Vectors are 32 hex digits, floats are numbers or IEEE bits
(`0x` + 8 or 16 hex digits), integers are unsigned or hex. Every reply carries all four registers of each
kind, CR, XER, FPSCR and VSCR after the instruction. The FPSCR's five exception-enable bits (`0xF8`) are always
cleared on the way in, so an enabled exception can't trap and stop the console program; everything else
(rounding mode, NI, sticky bits) goes in as sent.

**Memory instructions (Xbox 360 only).** Loads, stores (integer, byte-reversed, float, AltiVec element, `lvx`, `lvlx`/`lvrx`, their `stv*` and VMX128 forms, `lvsl`/`lvsr`) and `dcbz`/`dcbz128` run on the console's own 256-byte scratch buffer, never anywhere else: the console always sets rA (r6) to the buffer and treats rB (r7) as the offset into it, clamped so the access stays inside and rounded down to the access size. With `"unaligned": 1` (in `/exec`; bit 0 of the record's word at offset 92 in `/exec-bin` and `/exec-mem`) an integer access keeps an unaligned offset. `/exec` takes `"mem"` (up to 512 hex digits for the start of the buffer; the rest is the bytes 00 01 02 .. FF) and answers with `offset` and the whole buffer as `mem`; `/exec-bin` starts from 00 01 .. FF and answers with the buffer's CRC-32 at offset 92. Replies report rA as 0. Memory instructions don't sweep. The buffer is 256-byte aligned, so an address's low bits equal the offset's (what `lvsl`, `lvlx` and `dcbz` depend on).

**Adding an instruction:** add a line to `oracle/ops_table.py`, rebuild both programs, redeploy. The table hash
changes, so a client with a different table refuses to run until both sides match.

## How it's built (and why it's safe)

- Each table entry is two compiled-in words, the instruction and `blr`, called from one runner
  (`oracle_run` in `oracle/oracle_common.c`). It loads the register state, calls the entry, stores everything,
  and puts the caller's FPSCR and VSCR back. Nothing is generated or patched at run time.
- The encodings are checked: the 379 PowerPC/AltiVec words against LLVM's assembler, and the 693 VMX128 words
  against two independent decoders (Xenia's and libxenon's binutils VMX128 patch).
- The 360 program writes nothing to the console's storage. The PS3 program writes only its own port setting.
- The TV panel (`oracle/tvui.c`) and the web page (`oracle/page.html`) are shared by both programs; the page is
  compiled in as a string and needs no outside files, so it works with the console off the internet.

## Safe to run on the consoles

- The table holds register-to-register instructions and, on the 360 only, a fixed list of loads, stores and
  `dcbz`/`dcbz128` that always run on the console's own 256-byte scratch buffer (rA and rB are set by the console,
  not the request). No branches, traps, system calls, other cache, sync, reservation or SPR/MSR instructions, and
  no update forms. `ops_table.py` checks every entry's opcode against these lists before it writes a header, so an
  entry can't reach other memory, jump anywhere or reach privileged state. Encodings are checked against LLVM (PowerPC/AltiVec) and two VMX128
  decoders. The PS3 table has no VMX128 entries, so it never meets an instruction the Cell can't run.
- The runner saves and restores everything it changes (registers, FPSCR, VSCR) and clears the FPSCR
  exception-enable bits, so no instruction can raise an exception. Integer divide by zero doesn't trap on
  PowerPC; it only gives an undefined result, which the oracle reports as the hardware gave it.
- Requests are size-checked before parsing, every buffer is bounded (the USB link parser was fuzzed with
  3 million damaged frames under a memory checker), and the programs write nothing to the consoles' storage
  except the PS3's own port setting.
- Reboot and Power off (360) and Exit (PS3) need two presses on the TV.

## Status

The PC side is tested: the builder, client, record, compare, verify, and the Rust and C exports (against
mock consoles), the shared C code (self-test, sweeps, routes) on the PC against Python models, the TV panel's
drawing and input handling, and the web page in a headless browser. Both console programs pass a clang `-Wall` compile check against the real PSL1GHT and libxenon headers (with stand-in C library headers); the real compilers first run on your PC when you build. **The console programs
haven't run on hardware yet.** Start with `selftest`; it checks results the architecture defines (fused
rounding, saturation, carry, AltiVec arithmetic) before you record anything. The VMX128 self-checks follow
Xenia's and binutils' reading, since there's no public specification: a VMX128 mismatch there is a finding
about the hardware, not necessarily a bug here.

## Security

- **Builder page:** password login. The password is stored only as a salted scrypt hash
  (`.local_state/builder_auth.json`, readable by you only). The desktop wizard sets the first password directly (only you see
  its window); the web page needs the one-time setup code from the terminal for that. Sessions use an HttpOnly, SameSite=Strict cookie plus a per-session token on every request. Requests
  from other sites or host names are refused. After 5 wrong attempts, logins pause for 30 s, doubling up to
  15 minutes. Use **Change password** on the page; if you forgot it, stop the builder and run
  `bash launch_webui.sh --reset-password`. The page only listens on 127.0.0.1.
- **Consoles:** every request except the start page needs the API key (16+ characters; **Random** makes a
  24-character one). Only private (RFC 1918) addresses **on the console's own subnet** may connect, so even a
  forwarded port or a routed VPN can't reach it. After 8 wrong keys from an address, that address gets HTTP 429
  for 30 s, doubling up to 15 minutes.
- **Other websites:** a page from the internet open in a browser on your network can't use the console: requests
  must name the console by IP address (`Host`), which stops DNS-rebinding tricks, and requests started by
  another site (`Origin`, `Sec-Fetch-Site`) get 403. The console page itself loads nothing from outside
  (`Content-Security-Policy: default-src 'none'; connect-src 'self'`) and keeps the key in the tab only.
- **USB link:** the bridge on the PC listens on 127.0.0.1 only, and requests over the cable carry the same key
  and pass the same checks as network ones.
- **Nothing goes out:** the console programs never open a connection; they only answer (the 360 program's
  only own traffic is asking your router for an address over DHCP; the PS3's system software does its own
  networking as usual). On the PC, every
  request that carries a key (builder, `oracle_client.py`, MCP bridge, webMAN) goes only to a private IP
  address, ignores proxy settings (a proxy could be outside your network) and refuses redirects (which would
  resend the key elsewhere). The only internet traffic is the builder's tool downloads, which carry no keys.
- **What code can't fix:**
  - The consoles speak plain HTTP, so anyone who can watch your network traffic can read the key. Use them
    on a network you trust, and never forward their ports to the internet.
  - The `.pkg` and `xenon.elf` you build contain the key: don't share them. Rebuild with a new key if one
    gets out.
  - webMAN MOD's FTP and HTTP logins are plain text as well.
- **Files with secrets:** `builder_config.json`, the generated `build_config.h` files and the MCP export
  are written readable by you only, and are in `.gitignore`. The MCP bridge only sends a key to private LAN
  addresses.
- **Downloads:** tinyexpr and font8x8 (the TV font, used by both programs) are pinned to exact commits and checked by SHA-256. The PS3 toolchain is
  checked against GitHub's SHA-256 digest when GitHub provides one. libxenon is pinned to a commit. Archives
  are unpacked only after every path and link is checked to stay inside the target folder.
  - Not covered: libxenon's own toolchain script downloads binutils, GCC and newlib without checksums
    (upstream TODO), and micromamba is fetched as the latest release (conda then checks its packages).

## Before you publish a fork

`python3 tools/check_publish.py` fails if a home-folder path, a real LAN address, an e-mail address, a saved
key or a private file would be published. Your settings (`builder_config.json`), generated sources (which
contain the API key) and toolchains are in `.gitignore`.

## Credits

Reference only, nothing copied unless noted:

- [Xenia](https://github.com/xenia-project/xenia) (BSD): VMX128 encodings and semantics (`src/xenia/cpu/ppc`).
- [libxenon](https://github.com/Free60Project/libxenon) (BSD; devkitxenon makefile parts GPL, from devkitPro):
  the 360 runtime, lwIP networking, the toolchain script, the VMX128 binutils patch.
  The 360 Makefile (`X360_MAKEFILE` in `ps3_oracle_core.py`) is adapted from its example Makefile.
- [PSL1GHT](https://github.com/ps3dev/PSL1GHT) and [ps3dev](https://github.com/ps3dev/ps3dev): the PS3 SDK.
- [tinyexpr](https://github.com/codeplea/tinyexpr) (zlib) and [font8x8](https://github.com/dhepper/font8x8)
  (public domain), downloaded at build time for the PS3 program.
- [webMAN MOD](https://github.com/aldostools/webMAN-MOD): PS3 install and telemetry endpoints.
- [Bad Update](https://github.com/grimdoomer/Xbox360BadUpdate), [XeUnshackle](https://github.com/Byrom90/XeUnshackle)
  and [XeLL Reloaded](https://github.com/alex-free/xell-reloaded) (with XeLL Launch): starting XeLL on any 360.
- [Peer Pressure](https://github.com/grimdoomer/Xbox360PeerPressure) by grimdoomer: the 360 soft mod the guide
  uses. Not included; users download it from its releases page.
- [MrMario2011](https://www.youtube.com/@MrMario2011): video guides for PS3 and Xbox 360 modding, recommended
  for help with the first-time steps.

Choose a license for this repository before publishing (MIT is a common choice; the files from devkitxenon's
Makefile stay GPL).
