# Changelog

## Unreleased

- **Release folder.** `python3 tools/make_release.py [--out FOLDER] [--words FILE]` builds the copy to push to
  GitHub (your local clone folder, or `RELEASE/` here; a `.git` folder in it is kept):
  everything except what `.gitignore` keeps private, then checks it (no caches, archives or keys; nothing personal
  in console-oracle; build check; unit tests; optional private-word list).
- **Console oracle: first-time console guides.** Step-by-step PS3 (HEN, HFW, webMAN MOD, CFW notes) and Xbox 360
  (Peer Pressure, or Bad Update with XeLL Launch) setup for beginners, checked against MrMario2011's video guides.
  The builder puts the user's own Peer Pressure download on the USB stick and refuses a stick with files XeLL
  would flash.
- **Console oracle: Bluetooth adapter link.** A USB Bluetooth adapter plugged into the PS3 or the 360 (CSR8510
  `0a12:0001`, or Broadcom BCM20702) carries the same requests as the USB link cable. The PC connects as an ordinary
  Bluetooth serial port (`tools/usb_bridge.py --bluetooth <address on the TV>`, or *Connect by: BT adapter* in the
  builder), on Linux or Windows, no pairing needed. Not tested on hardware yet.
- **Console oracle:** the builder's log window no longer repeats or skips lines in very long builds.

## 0.2.0 (2026-12-08)

**The window does everything now; no terminal needed.**

- **Connection bar** on every tab: a green dot and "Connected to <model> at <address>", or red and what's wrong;
  checked every 15 seconds without sending a question.
- **Connect tab** (was Setup): two plain choices. **On a PS4 or another computer**: type the address, press
  **Connect**. **On this computer**: **Find it on this computer** finds LM Studio, Ollama or llama.cpp. Either
  way it picks the model, asks a test question, saves the settings and opens the Ask tab. The detailed form is
  under **Show advanced settings**.
- **Ask tab:** type a question, press **Ask**, read the answer; **Think harder** for tricky questions; **Answer it
  later (queue)** keeps it as a job.
- **Jobs tab:** **Start answering** / **Pause** works through the queue in the window, **Cancel the selected one**,
  **Try the selected one again**, and each job's answer shown underneath. Plain words for every status.
- **Consoles tab** (the PS3 and Xbox 360 instruction oracle, bundled as `console-oracle/`):
  - **Make the PS3 app and install it**: gets the tools the first time, makes the `.pkg` and installs it through
    webMAN MOD, checking each step. **Only make the .pkg file** and **Copy the .pkg to a USB stick** too.
  - **Make the 360 program and put it on the stick**: tools the first time, build, copy as `xenon.elf`. Refuses a
    stick that has a file XeLL would start instead (`updflash.bin` would re-flash the console).
  - Page 3 shows what goes where on each console; the oracle's README has the long version.
- **Logs** in `data/logs` (2 MB x 6 per file, keys and passwords hidden); `--debug`, `garlic-queue logs`, and a
  debug report button.

**Answers always come back:**

- Agent tools (`garlic-queue mcp`): each tool call runs on its own, so pings are answered while the model works;
  every request gets a reply, even a malformed one; `ask_model` hands back a job id after about 50 seconds and
  keeps the answer for `get_result` (new job status `answering`).
- `garlic-queue add ... --wait` waits for the job and prints its result.

## 0.1.0

First version: `ask`, the job queue (`qa`, `review`, `triage`), the use tally, the setup window, the offline
encyclopedia and the MCP server.
