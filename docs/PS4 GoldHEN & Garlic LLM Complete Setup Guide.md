# PS4 GoldHEN & Garlic LLM: Complete Beginner's Guide

# What This Guide Does (In Plain English)

This guide turns a regular, unmodified PlayStation 4 into a completely **private, offline AI assistant** using **Garlic LLM** (version 1.22). Once set up, it runs entirely on your PS4—no monthly fee, no internet required while chatting, and nothing you type leaves your home.

Because a normal PS4 only lets you install apps from the official PlayStation Store, you first have to temporarily unlock it with a free software tool called **GoldHEN**. Think of GoldHEN like a temporary key: it does not permanently modify your PS4, and it simply turns off if you completely power down the console.

## IMPORTANT: Do NOT Update Your PS4!

If your PS4 ever pops up a message asking to install a **System Software Update**, always choose **Cancel** or **Do Not Update**.

- **Supported PS4 Software Versions:** `9.00`, `9.04`, `11.00`, `11.52`, `12.00`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02` (e.g. **VUE After Free -> GoldHEN** on `12.00` / `12.02+`).
- **Unsupported Versions:** Anything newer than `14.02` will block this setup.
- **Already on a lower supported version?** Stay right where you are! For example, if your PS4 is on `9.00` or `11.00`, do **not** update it to `14.02`.

# What You Need Before You Start

1. **A PS4, PS4 Slim, or PS4 Pro** on one of the supported software versions listed above (`14.02` or lower).
2. **A USB flash drive** (at least **16 GB** recommended). Everything currently on this USB stick will be erased when you format it.
3. **Any computer** (Windows, Mac, or Linux) to download the files onto the USB drive.
4. **Home Wi-Fi or an Ethernet cable** (needed briefly during setup, and optionally later if you want to type from your phone or connect to `garlic-queue`).

# Step 0: Pick Which Garlic LLM File to Download

Garlic LLM v1.22 comes from [Hugging Face](https://huggingface.co/garlic-llm/garlic-llm-ps4) (official site: [garlicllm.dev](https://garlicllm.dev)) as three ready-to-install `.pkg` files. The AI brain is already packed inside each file—you only need to download **one** of them.

| File to Download | Size | Speed (Normal PS4 / PS4 Pro) | Features | Who Should Pick It |
| --- | --- | --- | --- | --- |
| `Garlic-LLM-9B-27B-1.22.pkg` | 12.1 GB | Switch between fast (9B) and smart (27B) anytime | Includes BOTH AI models in one app. You can switch between them in Settings. | **Best choice for most people** (if you have a 16 GB+ USB drive and 15 GB free on your PS4). |
| `Garlic-LLM-9B-1.22.pkg` | 6.0 GB | Fast: up to 41 words/tokens per sec (up to 60 on PS4 Pro) | Everyday chat, **Voice replies** (talks out loud in 9 languages), voice-to-text dictation, and runs Python code. | Pick this if you want the fastest chat and voice features while saving hard drive space. |
| `Garlic-LLM-27B-1.22.pkg` | 6.8 GB | Slower: up to 17 tokens/sec (~20 on PS4 Pro) | Stronger at harder math, coding, and reasoning (especially with Think mode on). Supports dictation, but **no** voice replies and **no** Python. | Pick this if you care more about smarter answers on tough questions than speed. |

# Part 1: Prepare Your PS4 & Block Automatic Updates

Before doing anything else, make sure your PS4 cannot accidentally update itself.

1. **Check your PS4 software version**
  - On the PS4 home screen, go to **Settings → System → System Information**.
  - Look at **System Software** and confirm it matches one of the supported versions (`9.00`, `9.04`, `11.00`, `11.52`, `12.00`, `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, or `14.02`).
  - *If your PS4 is on `12.00` using **VUE After Free -> GoldHEN**, stay on `12.00` and launch PlayStation Vue to load GoldHEN before installing or running Garlic LLM / Custom Garlic LLM (`GRLCCST01`).*
  - *If your number is higher than 14.02, stop here—your PS4 cannot run GoldHEN right now.*
2. **Turn off automatic downloads**
  - Go to **Settings → System → Automatic Downloads**.
  - Uncheck **every box** on this screen (especially **System Software Update Files**).
3. **Block Sony's update servers (Custom DNS)**
  - Go to **Settings → Network → Set Up Internet Connection**.
  - Choose **Use Wi-Fi** or **Use a LAN Cable**, then pick **Custom**.
  - Use these exact settings as you click through:
    - **IP Address Settings:** Automatic
    - **DHCP Host Name:** Do Not Specify
    - **DNS Settings:** **Manual**
      - **Primary DNS:** `62.210.38.117`
      - **Secondary DNS:** `0.0.0.0`
    - **MTU Settings:** Automatic
    - **Proxy Server:** Do Not Use
  - Run the connection test at the end.
  - **Important:** "PlayStation Network Sign-In" will say **Failed**. That is **good**—it means Sony's update servers are successfully blocked!
  - **Quick check:** Try opening the **PlayStation Store** from the home screen. If it fails to connect, your block is working.

# Part 2: Format Your USB Drive (On Your Computer)

The PS4 needs your USB drive formatted as **exFAT** (standard FAT32 drives cannot hold files bigger than 4 GB, and Garlic LLM is 6–12 GB). *Warning: This erases everything on the USB stick.*

- **Windows:** Plug in the USB stick → open **File Explorer** → right-click the USB drive → click **Format...** → set **File system** to **exFAT** → check **Quick Format** → click **Start**.
- **Mac:** Open **Disk Utility** → click your USB drive on the left → click **Erase** → set **Format** to **ExFAT** and **Scheme** to **Master Boot Record** → click **Erase**.
- **Linux:** Open **Disks** (or use `mkfs.exfat`) and format the USB stick as **exFAT**.

# Part 3: Download & Turn On GoldHEN

**GoldHEN** is created by the developer **SiSTRo** and is what lets your PS4 install homebrew apps like Garlic LLM.

## Where to Get GoldHEN (Free / Optional Donation)

- Official download page: https://ko-fi.com/sistro/shop
- **Paying is completely optional:** You can enter **$0** to download GoldHEN for free. However, if you enjoy using it and want to say thanks, please consider leaving a small tip to support SiSTRo's work!

## Choose How to Load GoldHEN (Pick ONE Option)

### Option A — Easiest Method (All-in-One Browser Page, Works on 5.05 and 7.00–14.02)

This method loads GoldHEN straight from the PS4's built-in web browser without needing to put GoldHEN on a USB stick first.

1. Open the **Internet Browser** on your PS4.
2. Press the **OPTIONS** button on your controller → select **Settings** → click **Delete Cookies** and **Clear Website Data** (this clears out old clutter).
3. In the browser address bar, type: `https://gamerhack.github.io/g2all/` and press **R2** (Done).
4. Wait for the page to finish **caching** (you will see a progress bar reach 100%). Once cached, it works even without internet.
5. Close and reopen the browser, then select **GoldHEN** to run it.
6. Wait 10–30 seconds. If a popup says **"There is not enough free system memory"**, don't panic—just press **OK** and let it try again. That is completely normal.

### Option B — USB payload.bin Method (Using Your Own Download from SiSTRo's Ko-fi)

Use this if you want to load the exact `goldhen.bin` file you downloaded from https://ko-fi.com/sistro/shop (commonly used for newer firmwares like `13.52`).

1. Download the `goldhen.bin` file for your PS4 version from https://ko-fi.com/sistro/shop (remember: paying is optional, $0 works, or tip SiSTRo if you like it).
2. Rename the downloaded file to **payload.bin**.
3. Copy `payload.bin` directly onto your exFAT USB drive—put it in the main top folder (**not** inside any subfolder).
4. Safely eject the USB drive from your computer and plug it into the front of your PS4.
5. Open the PS4 **Internet Browser**, press **OPTIONS → Settings → Delete Cookies** and **Clear Website Data**.
6. Visit a compatible browser host for your firmware (for example, `https://rawgame13g.github.io/` on firmware `13.52`), wait for the page to finish caching, and press **X** to launch GoldHEN.

## Verify GoldHEN Worked & Turn On Two Helpful Settings

1. **How you know it worked:** A notification pops up in the top-left corner saying **GoldHEN loaded**, and a brand-new **GoldHEN** option appears at the very top of your PS4 **Settings** menu.
2. Open **Settings → GoldHEN** and turn on:
  - **Update Blocker / Disable Updates** (extra safety against Sony updates).
  - **Rest Mode Support** (also go to PS4 **Settings → Power Save Settings → Set Features Available in Rest Mode** and check **Keep Application Suspended**). Putting your PS4 into **Rest Mode** instead of turning it completely off keeps GoldHEN active when you wake it up!

# Part 4: Download & Install Garlic LLM

1. Plug your exFAT USB drive back into your computer.
2. Go to https://huggingface.co/garlic-llm/garlic-llm-ps4 (or https://garlicllm.dev) and download your chosen `.pkg` file (for most people: **Garlic-LLM-9B-27B-1.22.pkg**).
3. Copy that `.pkg` file directly to the **main top folder (root)** of your USB drive—do **not** put it inside a subfolder.
4. Safely eject the USB drive from your computer and plug it into the front of your PS4.
5. On your PS4 (with GoldHEN running), go to **Settings → GoldHEN → Package Installer** (or **Settings → Debug Settings → Game → Package Installer**).
6. Select your Garlic LLM `.pkg` file and press **X** to install it.
7. Wait for the install bar to finish (the 12.1 GB file takes several minutes).
8. **How you know it worked:** A notification says the app is ready to use, and **Garlic LLM** appears on your PS4 home screen. You can now unplug the USB drive.
*(Space tip: Installing straight from USB needs about 6 GB free on your PS4 for 9B, 7 GB for 27B, or 12 GB for both.)*

# Part 5: Launch Garlic LLM & Connect Your Phone or PC

1. Open **Garlic LLM** from your PS4 home screen and wait a moment while it loads the AI model.
2. Press **OPTIONS** on your controller to open **Settings**, where you can customize:
  - **Model** (switch between fast 9B and smart 27B if you installed the dual package).
  - **Language & Dictation** (supports 25+ languages).
  - **Think Mode** (off by default—turn on for tougher math or coding questions).
  - **PS4 Pro Mode** (turn on if you have a PS4 Pro for faster replies).
  - **API / Web Chat** (turn this ON to type from your phone, laptop, or `garlic-queue`).

## Chat From Your Phone or Laptop Browser (Much Faster Than a Controller!)

1. In Garlic LLM, open **OPTIONS** and turn **API / Web Chat** **ON**.
2. Look at the local web address shown on your TV (for example, `http://192.168.1.50:8080`).
3. Make sure your phone or laptop is on the **same home Wi-Fi** as your PS4, open its web browser, and type that exact address (`http://[Your-PS4-IP]:8080`).

## Connect to garlic-queue (Optional PC/Mac/Linux App)

1. Open `garlic-queue` on your computer (`./garlic-queue.sh` on Linux/Mac or double-click `garlic-queue.bat` on Windows).
2. On the **Connect** tab, click **Find my AI** to find your PS4 automatically—or type `[Your-PS4-IP]:8080` into the box and click **Connect**.

# Part 6: Everyday Use & Quick Fixes

- **Do I have to run GoldHEN every time I turn on my PS4?**
  - **If you use Rest Mode:** No! Just wake your PS4 and open Garlic LLM right away.
  - **If you fully turn off or unplug your PS4:** Yes—just open the PS4 **Internet Browser** (the cached page works offline) and tap GoldHEN once. Your Garlic LLM app stays installed on the PS4.
- **My USB drive or .pkg file doesn't show up in Package Installer:**
  - Make sure the USB stick is formatted as **exFAT** (not FAT32 and not NTFS), uses **Master Boot Record (MBR)** on Mac, and the `.pkg` file is sitting at the **top level** of the drive (not inside a folder).
- **The PS4 browser says "There is not enough free system memory":**
  - Totally normal! Press **OK** and let it retry. If it happens several times in a row, clear browser cookies/website data, restart the PS4, wait 30 seconds, and try again.
- **My phone or garlic-queue can't connect to http://[Your-PS4-IP]:8080:**
  - Check three things: (1) Garlic LLM is currently open on your TV screen, (2) **API / Web Chat** is turned ON in **OPTIONS**, and (3) your phone/PC is on the exact same home Wi-Fi (not a guest network or a VPN).


---

## Custom Multi-Model Garlic LLM Fork (`GRLCCST01`)

If you patch your local `garlic-llm-main` checkout with:

```bash
python3 tools/apply_garlic_custom_fork.py --execute /path/to/garlic-llm-main
python3 build_chat.py --custom --embed-models=/path/to/model_folder --upload
```

It builds a completely isolated PKG (`Title ID: GRLCCST01`, `/data/garlic_custom/`) alongside any stock `PSAI*` install with:

- **No-Softlock Protection:** Preflight `model_check()` validation rejects broken/incomplete folders before restarting (`HTTP 422`), `model_try.txt` automatically rolls back to the last known-good model if a switch fails before reaching ready, pressing **Circle** at the boot list skips to Built-in, and pressing **Circle** on an error screen resets to the Built-in 9B model.
- **Model Switching in All 3 UIs:**
  1. **On PS4 TV / Gamepad:** Open **OPTIONS -> Model Switcher** (always visible) to pick Built-in, Dual 9B/27B, `/data/garlic_custom/models/*`, or `/app0/models/*`.
  2. **In PS4 Browser Web UI (`http://<ps4-ip>:8080/`):** Click **Models & Tools** in the top bar to switch models, toggle the **Voice/Mic Killswitch**, check GPU/RAM headroom, run built-in PS4 `x86_64` oracles, or probe private-LAN consoles.
  3. **In `garlic-queue` GUI & CLI (`PS4MODEL`):** Use the **PS4 Custom Switcher...** dialog on the **Models** tab (or MCP tools `ps4_list_models`, `ps4_switch_model`, `ps4_voice_killswitch`, `ps4_oracle_eval`, `ps4_consoles_probe`).
- **Built-in Safe Oracles (`x86_64` only) & Private-LAN Console Radar:**
  - `GET /garlic/oracle/info` & `POST /garlic/oracle/eval` (`ieee754_f32`, `ieee754_f64`, `alu_u32`, `alu_u64`, `crc32_ieee`, `mem_budget`) explicitly labeled `arch: "x86_64"` (never impersonates PS3 Cell or Xbox 360 PowerPC).
  - `GET /garlic/consoles` & `POST /garlic/consoles/probe` safely probes RFC 1918 LAN targets (`<=600 ms` TCP/HTTP health) while rejecting public IPs and keeping all API keys host-only.
