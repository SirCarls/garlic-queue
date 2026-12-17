# Easy Setup, 1-Click Secret Key & End-to-End Encrypted Console/LLM/Agent Guide

Welcome! This guide explains everything in plain, simple steps so anyone can connect **Consoles**, **Local LLMs**, **Cloud APIs**, and **AI Agents**—and build/deliver **PS3, PS4, PS5 `.pkg`** and **Xbox 360, PS2, Original Xbox `.xex` / `.elf` / `.xbe`** files with **mutually-authenticated end-to-end encryption (`GLK1` AEAD)** so nothing sent over your network can be seen or faked without your app's secret key.

---

## Step 1: Make Your Secret Key (Takes 2 Seconds!)

Everything sent between `garlic-queue`, your other PCs (`glk1://<LAN_IP>:8083`), and our console helpers uses **`GLK1` Mutual-Auth AEAD** (`HMAC-SHA256` 3-way handshake + `BLAKE2b-512` CTR + `HMAC-SHA256` Encrypt-then-MAC). Unlike plain HTTPS, unauthenticated LAN scanners cannot even elicit a reply from our servers without proving they hold your secret key first.

* **In the 5-Year-Old-Easy Desktop Window (`python3 -m garlic_queue.easy_connect_gui`):**
  * Click **Make My Secret Key** (auto-generates a human-typable key like `garlic-wolf-7429-a9f3` saved outside the repo with `chmod 600`), or paste the key from your other PC and click **Save Pasted Key**.
  * Your 12-character **Key Badge ID** (for example `a1b2c3d4e5f6`) turns green—the raw secret key is never printed or logged.
* **From the Terminal:**
  ```bash
  python3 -m garlic_queue.easy_connect key
  ```

---

## Step 2: Connect Your Devices (Consoles, Local LLMs, APIs, or AI Agents)

### A. PlayStation 4 (Custom Garlic-LLM `GRLCCST01` + Encrypted `GLK1 :8083` / Helper `:8082`)
1. Turn on **GoldHEN** on your PS4 (FW `9.00`–`14.02`, including `12.00` via **Vue-After-Free** `CUSA00960`; block Sony updates with DNS `62.210.38.117`).
2. Open **Garlic-LLM** on your PS4 and press **L3** so its local API listens on `:8080`.
3. In `garlic-queue`, click **Find my AI** (or run `bash garlic-queue.sh connect 192.168.1.20:8080`).
4. To build and deliver our isolated Custom Multi-Model Fork (`GRLCCST01`, which never overwrites stock `PSAI00001/02/03/09/27/29` installs), open **Consoles -> PlayStation 4** and click **Build Custom Garlic-LLM .pkg & Deliver** using **GLK1 Mutual-Auth AEAD (`:8083`)** (or 1-stream GoldHEN FTP `:2121` -> `/data/pkg/`, deleting `/data/pkg/*.pkg` afterward via `cleanup_remote_pkg_via_ftp()`).

### B. PlayStation 3 (`--on ps3` — 64-bit Cell PPU, Cell SPU & RSX)
1. Enable **HEN / CFW** and **webMAN MOD** on your PS3.
2. In `garlic-queue` (**Consoles -> PlayStation 3**), enter your PS3 IP and click **Make PS3 App & Install via webMAN** (or stage/seal `.pkg` with `python3 -m garlic_queue.easy_connect build --target ps3 --stage-dir ./stage_ps3`).
3. Test anytime:
   ```bash
   bash garlic-queue.sh oracle --on ps3 exec --op fadds --operands fa=1.5,fb=2.5
   ```

### C. Xbox 360 (`--on x360` — 32-bit PPC CR0/Carry & VMX128 & `.xex` Creator)
1. Plug in a **FAT32** USB stick (never put `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, or stray `default.xex` at the USB root).
2. In `garlic-queue` (**Consoles -> Xbox 360**), pick the USB stick and click **Build 360 Oracle & Copy to USB** (or stage/seal `.xex` with `python3 -m garlic_queue.easy_connect build --target x360 --stage-dir ./stage_x360`).
3. Run **Bad Update -> XeLL Launch** on your Xbox 360 (Dashboard `17559`), note the IP shown on screen, and type it into `garlic-queue`.

### D. PlayStation 5, PlayStation 2 & Original Xbox
* **PlayStation 5 (`ps5`):** Stage `param.json` + `.elf`/`.pkg` and seal/send over `GLK1` AEAD (`:8084`) or private-LAN `etaHEN elfldr (:9021)`:
  ```bash
  python3 -m garlic_queue.easy_connect build --target ps5 --stage-dir ./stage_ps5
  ```
* **PlayStation 2 (`ps2`):** Ethernet-free **FreeMCBoot** on a **FAT32 + MBR** USB stick under `mass0:/GARLIC_PS2/QUEUE_CHECK.ELF` (never auto-formats drives).
* **Original Xbox (`xbox`):** Pentium III x86-32 (`nxdk` / `xboxrecomp` `default.xbe`), staged/sealed via `GLKPKG01` and sent over `GLK1` AEAD (`:8086`) or private LAN FTP `:21` to `E:\Apps\GarlicOracle\`.

### E. Local LLMs & Encrypted PC-to-PC Links (`glk1://`)
1. Start LM Studio (`:1234`), Ollama (`:11434`), or `llama-server` (`:8080`).
2. Click **Find my AI** in `garlic-queue`—local and LAN servers are detected automatically with system HTTP proxies bypassed on private LAN IPs.
3. For encrypted PC-to-PC inference across your LAN, set `base_url = "glk1://<2ND_PC_IP>:8083"` in `settings.toml`—every prompt, reply, health check, and model query runs inside `GLK1` Mutual-Auth AEAD encryption.

### F. AI Agents & Chained Multi-Step Workflows (`depends_on` / `context_from`)
Run one command to print the exact MCP config block for Claude Code, Cline, Cursor, or Claude Desktop:
```bash
python3 -m garlic_queue.easy_connect agent-config
```
Agents can chain multi-step workflows via `add_question`, `add_review`, and `add_log_triage` using `depends_on` and `context_from` (passing upstream verified answers and Handover Card statuses automatically to downstream jobs) and re-queue offline hardware checks with `replay_not_assessed`.

---

## Step 3: Keep `garlic-queue-release` Separate From any separate game recompilation folder

* `garlic-queue-release` is your standalone, portable release repository.
* Even when you run an embedded copy of `garlic-queue` inside any separate game recompilation folder, keep all game-specific `.tsv` files, overlay paths, and private keys out of `garlic-queue-release`.
