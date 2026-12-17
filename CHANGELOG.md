# Changelog

## Unreleased

- **Portable payload auto-download + backup failover, hardened FTP delivery, and low-usage routing (`route`, `hold`, `release`).** `tools/sync_deps_and_unify.py` now auto-downloads all GitHub console payloads (including `GoldHEN` and `vue-after-free`) with `github_repo` release lookup, `backup_urls` failover, portable `.runtime/deps` staging, and `.part`/`.tmp` cleanup; `console_deploy.py` and `ps4_pkg_builder.py` verify FTP `SIZE`, create parent dirs, add PS3 `/install_ps3` + Auth + `/install.ps3` fallback, and add an Xbox 360 FTP `.xex` deploy button; `garlic_queue/usage_router.py` + `cli.py` add `route`, `hold`, and `release`; and `docs/BROWSER-SYNC-HANDOFF.md` documents the Drive/Web-Browser sync contract.
- **The Schedules tab says when a job still has to be installed, and counts its load on your servers.** A job that names `install` (a command and a cron marker) shows "waiting for cron install" with the command and a Copy button until `crontab -l` has its line (read-only, at most once a minute; the window never runs the command), and Test build now stays off until then. A job that names `load` (its servers, sender, longest reply) shows what each of those servers is answering right now, for the job and for other programs. docs/JOB-STATUS.md has both fields.
- **The PS3 and Xbox 360 lines say why a console doesn't answer.** A console busy with another program (the math feed: the oracle serves one program at a time) shows green as "online, busy" instead of red "offline", and a console that is on with the oracle app closed (its webMAN MOD page answers) says "on, but the oracle app isn't open". Only plain connection tries; no key is sent for this.

- **Find my consoles** no longer lists the PS3 or Xbox 360 oracle as a "new model server" (the oracle answers every page but its start page with a key error, which looked like a keyed model server). A saved model server that misses the search's one question is asked once more a second later, so a busy laptop isn't shown as not found. Any unexpected error is now said in Details instead of the search stopping silently.

- Oracle builder: **Make the Bad Update stick** (web and desktop builder, Linux and Windows) puts Bad Update, XeUnshackle, the Rock Band Blitz demo, XeLL Launch and, if downloaded, Microsoft's 17559 USB update on a FAT32 stick from the user's own downloads in `x360/badupdate/`; never formats or deletes. README: BadBuilder shortcut. Relay: the 360's `mem` buffer passes. [console-oracles]

- **The Schedules tab: jobs that run on their own.** A scheduled job (a nightly decompile, a log reader, a test
  sweep) writes a small status file ([docs/JOB-STATUS.md](docs/JOB-STATUS.md)) and the tab shows its state and why,
  what it's on and which server, done/passed/failed/left, progress per group with an estimate, pass rate per day and
  per server, recent failures with reasons, queue depth, free disk, the next run and its latest summary. Stop and
  Start add or remove the job's stop file in its own folder. A big **Test build now** button makes the job's test
  request file (`test_file`) and the panel shows the result the job reports (`test`); it's off while the job is
  stopped, paused, not updating, busy with one, or for a minute after a press. The window runs nothing, never
  overwrites, and never writes through a link or outside the job's folder; the rules for both sides are in
  docs/JOB-STATUS.md. New setting `status_files`.
- **A laptop's heat report that stops changing is ignored after 30 seconds**, so a laptop that stopped to cool and
  then lost its suite isn't skipped forever; a laptop with its heat governor off (`"governor": "off"` or
  `"state": "unthrottled"`) is asked after every guarded server.
- **The Models tab: what each model server is doing.** One panel per server with its state, the question it's
  answering now (who sent it, for how long) and its last answers, from every program that shares the servers (the
  window, the queue, `garlic-queue ask`, scripts, agent apps). Only the start of each question and answer is kept,
  and never a key.
- **Find pairs a new PC by its key.** A planned server (`enabled = false`) whose key file is already here is found on
  the network by that key, and Find saves its address and switches it on. Nobody types an address.
- **`garlic-queue connect [ADDRESS]`: the window's Connect button from a terminal.** Finds the server (on this
  computer when no address is given), tests it and saves the address; `garlic-queue key` now works before there's a
  settings file (it makes one), so a terminal-only setup is key, connect, doctor.
- **Fixed: saving the first server's key could change another server's key file.** It replaced the first
  `api_key_file` line anywhere in the settings, which could be inside a `[servers.NAME]` table. First-server settings
  now never touch those tables, and a new line goes above them.
- **Fixed: `--config FILE` with a file that isn't there read your usual settings instead.** It now says the file
  isn't there.
- **`cross_check`: an answer is used only when two servers agree.** Its answer ends with a `FINAL:` line that's
  compared with the next free server's; on a split a third server answers and the answer two share is used. No
  server decides alone: no two agreeing is no answer (`NoAgreement`; a queue job fails at once instead of retrying).
  The tally (agreed, overruled, disputed, unchecked per server) is kept in `crosscheck.json` beside the slot files.
- **`top_p`, `top_k`, `presence_penalty` per server** (sent only when set), for models with recommended sampling.
- **Laptops' heat steers the questions (`thermal_path`).** garlic-queue reads a laptop's heat report (the Windows
  suite serves `/thermal.json` under `-Lan`, with the key): a laptop that's slowing down to stay cool is asked after
  the cooler servers, one that has stopped to cool down is skipped at once, and the window and the Models tab show its
  temperature. A server without a report is treated as cool.
- **Windows suite: a gentle heat governor.** From 76 C the laptop's model is paused for part of each second instead
  of being stopped; the hard stop (82 C, back on under 74 C) is only a last resort.
- **`retries`: one more try after an HTTP 503 or a dropped connection.** Off by default; per server too. A server
  that's off isn't retried.
- **PS3 answers say when they aren't the reference.** The PS3 runs the oracle app in 64-bit mode, while Xbox 360 games
  use 32-bit-mode CR0 and carry: for CR0 after integer dot-instructions and the add/subtract carry, a PS3 answer now
  carries a note to check the Xbox 360 instead (GUIDE.txt section 7, item 16).
- **Windows server suite:** downloads pinned to a release and its SHA-256s by default, `ROTATE-KEY.bat` for a new
  key, laptop heat limits (stops above 82 C, restarts cooler below 70 C) and no running on battery unless asked.
- **Every server and console has its own line, with a clear state and a counter.** Each server's line at the bottom
  of the window says ready, answering, off, not paired (its key file isn't there yet: it's skipped instead of
  failing questions with 401) or not set up yet, and how many questions it has answered; `garlic-queue doctor`
  shows the same counts. The Original Xbox has a line too: its own instruction oracle is planned, and its x87
  math runs on this PC meanwhile.
- **Find your model servers: `garlic-queue find`.** It looks for model servers on your own home network, and when a
  set-up server isn't answering at its address (a laptop that got a new address from the router), it finds it at
  the new one by its own key and saves that. **Find my consoles** does the same while it looks for the consoles.
  Model servers that aren't set up yet are listed. The search stays on your home network, and a key goes only to a
  machine that answered like a model server, only to tell which server it is.
- **A server that doesn't answer in time hands the question on.** With several servers, one that times out (a PC
  busy with its own work) no longer fails the question: the next server gets it. Alone, a timeout is reported as
  before.
- **Planned servers.** A `[servers.NAME]` table with `enabled = false` is a server you haven't set up yet: it needs
  no `base_url`, `garlic-queue doctor` and the window list it as "not set up yet", `ask --server NAME` says so, and
  no question is ever sent to it. Set `enabled = true` once it answers (README section 9e).
- **A plain-text guide, in the folder and in the window.** `GUIDE.txt` covers everything from first-time setup
  to the consoles and Original Xbox math in numbered steps with exact commands, what you should see, and what to do
  when something fails, with a machine-readable quick reference at the top. It's written for a small local model
  as much as for a person (tested by giving it to one and asking setup questions). The window has a **Guide** tab
  with **Copy the whole guide** (to paste into your model's chat), and `garlic-queue guide` prints it.
- **Run the agents' tools yourself: `garlic-queue tool`.** `garlic-queue tool` lists the tools an AI agent gets
  (calculator, logic, value_decode, x87_eval, the console tools ...), `garlic-queue tool NAME --help-tool` shows a
  tool's inputs, and `garlic-queue tool NAME name=value ...` runs it, for example
  `garlic-queue tool value_decode mode=float value=1.5 format=f32` for a float's exact bits.
- **Plain numbers for console instructions, with no quotes needed.** Float operands can be written as decimal
  numbers, and `--operands fa=1.5,fc=2,fb=0.25` (register=value pairs) works the same in a Linux terminal,
  PowerShell and cmd, where JSON needed every quote escaped. JSON still works, and so does hex with `0x` for exact
  bit patterns. `garlic-queue tool` takes the same form for any object or list input (`imm=5,2`).
- **Xbox 360 oracle: memory instructions and more carry forms.** 80 new 360-only entries at the end of its table: integer, byte-reversed and float loads and stores, AltiVec element loads and stores, `lvx`, `lvlx`/`lvrx` and their store and VMX128 forms, `lvsl`/`lvsr`, `dcbz` and `dcbz128` (does plain `dcbz` clear 32 or 128 bytes?), plus `addic`, `addic.`, `subfic`, `addze.`, `addme.`, `subfze.` and `subfme.` They run only on the console's own 256-byte scratch buffer, through the new `POST /exec-mem` (the buffer goes in and comes back); `record` and `compare` use it by themselves. Every table entry is now checked by opcode before a console program is built. The PS3's table doesn't change (no reinstall). The 360 program also waits briefly for your PC to close each connection first, like the PS3 app.
- **Original Xbox answers stay Original Xbox answers.** `on=xbox` in a console request used to run on the Xbox 360;
  it's now refused (the Original Xbox is x86). With `tool_profile = xbox` the PS3 and 360 aren't offered for
  questions, and `compiler_idiom` defaults to x86 and little-endian (a jump table read from bytes used to be
  read big-endian unless told otherwise, and now says which order it used). The console prompt tells the model
  its PowerPC results aren't x87 results.
- **x87_eval is closer to the console.** Inputs are loaded at their own width (a float with `flds`, a double
  with `fldl`), so a denormal or signaling-NaN input sets the flags it sets in a game. sin, cos and atan2 now
  name the PC's CPU maker, since an AMD (or newer Intel) x87 can differ from the Xbox's Pentium III in the last
  bits. The reserved precision setting is refused, and the tool lists 24-bit (`0x007F`) and chop (`0x0E7F`).
- **Find my consoles works again, and with a busy console.** It failed while the first new PS3 app build was
  installed; with the current one it finds the PS3 in about four seconds. A console busy with another
  program is now asked again (with more time) instead of being reported as refusing the key, and the
  search stays on your home network (container bridges and VPN tunnels are skipped).
- **Plainer words for a server that's off.** "off: not answering at ADDRESS right now" replaces
  "off (not answering /health)". It doesn't tell you to start anything: the server may be busy on purpose
  (a benchmark, say) and come back by itself.
- **A running count of how often the consoles helped.** The window shows a green line under the status lines,
  "The consoles have helped N times: M instructions run", that counts up as answers come back, and each console's
  line says "helped N times". `garlic-queue oracle status` prints the same total. A call counts as help when the
  console answered it; failed calls are shown apart. Only use through garlic-queue is counted.
- **match_check for agents.** An AI agent can send readable C++ for one recompiled (ReXGlue) function, and garlic-queue
  compiles it beside the recompiled original, runs both on the same thousands of inputs and answers passed, the
  first difference, or the compiler's errors. It uses rexmatch and is off until `match_tool` is set.
  [README, section 9f](README.md#9f-optional-checking-readable-code-against-recompiled-code).
- **The PS3 app keeps answering under heavy use.** After a burst of a few hundred requests it dropped every new
  request unanswered for about a minute, most likely because it closed each connection first and the PS3 holds a
  closed connection for about a minute. It now waits briefly for your PC to close first. Its replies also carry a
  real `Content-Length` (it used to say `zu`, which the PS3's printf doesn't understand).
  Reinstall the PS3 app to get this.
- **Rotate-and-mask record forms in the instruction oracle.** 22 `rlwinm.` and 5 `rlwnm.` cases (wrapping masks
  and the `rotlwi.` and `clrlwi.` aliases), with the full 64-bit result and CR0. They're added at the end of the
  table, so every earlier instruction keeps its number. The table changes: reinstall the PS3 app (and the
  Xbox 360 program, if you use one).
- **Two or more servers at once.** Add a `[servers.NAME]` table per extra server (a second PC, a laptop, a console
  with Garlic LLM) and every question goes to whichever server is free right now; the queue answers one job per
  free server at the same time. A server that's off (checked with `health_path`, or a refused connection) or too
  small for a question is skipped, and a question waits for a free one instead of failing. The window, a terminal
  and an agent app share the servers fairly through lock files (`slots_dir`). `doctor` lists each server as on or
  off, `ask --server NAME` asks one server only, and every answer says which server gave it.
  [README, section 9e](README.md#9e-optional-two-or-more-servers-at-once).
- **A program or another MCP server as the model.** `backend = "cmd:..."` sends each question to a program on
  your computer (question on its input, answer on its output); `backend = "mcp:...#tool"` to another MCP server's
  tool. The key is never put on a command line, and nesting stops after three levels.
  [README, section 9d](README.md#9d-optional-a-program-or-another-mcp-server-instead-of-a-server).
- **The thinking switch.** `enable_thinking = "on"` or `"off"` sends a thinking model's own switch
  (`chat_template_kwargs`), and `thinking_tokens` adds reply room for the thinking. Log-reading jobs ask with
  thinking off. A question's own think choice (`--think`, Think harder) flips it.
- **The key can live in a file.** `api_key_file` names a file holding only the key, used when the `api_key_env`
  variable isn't set. It's read when needed and never shown.
- **A simpler window.** The bottom of the window has one line per helper (each server, the PS3, the Xbox 360):
  connected, answering, or off, and the consoles' call counts update live while they work. Click a line to open
  its tab and check it again. The Ask tab says which server answered, rarely used Jobs buttons moved to a
  **More** menu, and a console status check that hits an error can no longer stop the checks.
- **Run your own model on a Windows PC.** The new [windows-llm-server](windows-llm-server/README.md) folder
  turns a Windows PC with a 6 GB or larger NVIDIA graphics card into a model server for garlic-queue or Cline:
  double-click `SETUP.bat`, then `START.bat`. Pinned, hash-checked downloads only, everything in one folder, and
  `UNINSTALL.bat` undoes all of it. An RTX 50-series card with 12 GB or more gets Qwen3.5 9B at higher quality
  and the CUDA 13 build by itself (the driver is only checked, never changed), `BENCH.bat` tries the models that fit
  on the same questions and `START.bat` then uses the best one, and the firewall rule for serving other PCs is only
  open while the server runs in LAN mode (one Windows prompt per start).
- **The release check looks for machine details.** `tools/make_release.py` now refuses a copy with a network
  address other than the documented examples, a home-folder or drive path, an e-mail address, a graphics card
  model name or a long key-like string, and `--secret-file` refuses any value from your key files. It names the
  file and line, never the value.
  It also checks the instruction oracle's own console keys and webMAN password by itself (from
  `builder_config.json` in the oracle's folder), since those keys aren't long hex strings.
- **The offline encyclopedia works with nothing extra installed.** garlic-queue now reads `.zim` files itself:
  any language and edition (nopic, maxi, mini), old and new file layouts, split files (`.zimaa`, `.zimab`...) and
  folders with spaces or non-Latin characters. Files packed with zstd (most recent downloads) need Python 3.14, the
  `zstandard` package or a `zstd` program. libzim is still used when it's there, and `garlic-queue wiki get-reader`
  installs it into garlic-queue's own folder (no system changes; works where pip installs are blocked). A missing,
  moved, damaged or wrong file makes the encyclopedia "unavailable" with a plain message, never a crash. In a
  non-English encyclopedia the model is told to use titles in that language.
- **Faster, more useful lookups.** The model can say what it needs (`WIKI_LOOKUP: Moon | distance`) and ask for up
  to three articles at once (`WIKI_LOOKUP: Moon | distance; Earth | radius`); it gets the lead and the matching
  parts of each article instead of the first screenful, close titles on a typo, and "already given above" for a
  repeat. Recently read articles are cached. On a 4096-token model, a two-fact question went from 3 requests,
  9,467 characters and 0 of 2 facts found to 2 requests, 1,911 characters and 2 of 2 facts.
- **Fixed: connecting to Garlic LLM could make the PS4 switch models.** Connect, Find it on this computer and Find
  models saved the first model the server listed (alphabetically), which on Garlic's package with both models
  could be the one that isn't running; the PS4 then restarted the app with it. Now a server that says which model
  is running keeps the model name empty (it answers with the running one), lists the running one first, and the
  connection bar names it.
- **A new step-by-step guide for beginners,** [docs/START-HERE.md](docs/START-HERE.md), from nothing to a first
  answer, with Garlic LLM on a PS4 or LM Studio on the PC. The README got a review: Windows commands use `py`,
  the safety notes cover portable copies, more troubleshooting rows. `garlic.sh` also finds Python under names like
  `python3.12`.
- **Four decompiling helper tools for agent apps,** each with a few modes, computing instead of guessing and
  checked against real compiler output: `ppc_decode` (PowerPC rotates and masks as C, `lis` pairs, branch
  conditions, bit fields), `compiler_idiom` (magic-number division proved exact, switch jump tables),
  `value_decode` (float formats, packed vertex and color formats, game string hashes, an MSVC demangler) and
  `xbox_exe` (XBE and XEX headers, XBE entry and thunk keys, Original Xbox kernel ordinals). Each tool stays under
  800 characters so small models can carry them. [docs/CODE-WORK.md, section 10](docs/CODE-WORK.md#10-recipe-number-and-math-checks).
- **A use counter for each console.** Every call to the PS3 or Xbox 360 through garlic-queue is counted: calls,
  instructions run and sweep cases, kept in `console_use.json` in the data folder (numbers and dates only, never
  an address or key). The count shows next to each console's light, in the Consoles tab, in `garlic-queue oracle
  status` and at the end of `garlic-queue tally`.
- **Modules: helpers you can add yourself.** A module is one Python file that gives the model a helper while it
  answers, gives AI agents a tool, or both. Two come with garlic-queue: an exact **calculator** (`CALC:`, tool `calc`;
  fractions stay exact, hex and bitwise operators, never `eval`) and a **logic checker** (`LOGIC:`, tool `logic`;
  tautology, contradiction or satisfiable with examples, valid arguments with a counterexample, truth tables). Use
  them with `ask --modules`, `add qa --modules`, the Ask tab's **Let it use my modules** checkbox or `"modules":
  true` from agent apps; `garlic-queue modules` lists them. Your own go in your private modules folder; a broken one
  is reported, never a crash. Guide: [docs/ADDING-MODULES.md](docs/ADDING-MODULES.md).
- **Tool profiles.** The new `tool_profile` setting (and `garlic-queue mcp --profile`) lists only the helper tools
  for the consoles you work on: `xbox`, `x360`, `ps3`, several separated by commas, `all` (the default) or `none`.
  A shorter tool list leaves a small model more room for the work.
- **Helpers never overflow a small model.** Wiki lookups and console runs always fit the model's context window:
  room for the model's next request and a closing message is always kept free, each result is cut to what's
  left (marked `[cut to fit the model's context window]`), one result takes at most half the room while more
  uses are allowed, and when even the helpers' instructions wouldn't leave room the question is asked without
  them. On a 4096-token model a question with both helpers fits two lookups and two console runs. The console
  instructions the model gets are shorter (1050 to 831 characters).
- **The offline wiki everywhere the consoles are:** the Ask tab's **Let it look things up in my offline
  encyclopedia** checkbox (shown once a `.zim` file is set), `add qa --wiki` for queued questions, and
  `"wiki": true` on the agent tools `ask_model` and `add_question`.
- **Shorter agent tool list.** The descriptions are shorter (about 10,500 characters to 5,800 with nothing set
  up), and the `wiki` / `consoles` options and the `oracle_*` tools are listed only once they're set up, so an
  agent running a small local model keeps its context for the work.
- The wiki never tells the model where its file is (a moved file's error leaves the path out).
- **Three local tools for agent apps:** `x87_eval` runs one x87 instruction on the PC's own FPU under a chosen
  control word (Original Xbox games use `0x027F`); `mem32_to_64` translates 32-bit guest addresses and compares a
  struct's layout with 4-byte and 8-byte pointers; `vmx128_eval` is a software model of a few Xbox 360 VMX128
  instructions (labeled as a model; `oracle_exec` gives real bits). Short answers, for small models.
  [docs/CODE-WORK.md, section 10](docs/CODE-WORK.md#10-recipe-number-and-math-checks).
- **Your model can run instructions on your consoles.** With `ask --consoles` (or the Ask tab's new checkbox, a
  queued question's `--consoles`, or `"consoles": true` from agent apps), the model may reply with one line such as
  `ORACLE_EXEC: fmadds fa=1.5 fc=2 fb=0.25`; garlic-queue runs it on your PS3 or Xbox 360 and gives it the exact
  result, at most `oracle_rounds` times (new setting, default 4). Requests are checked against the oracle's own
  instruction table first, and only numbers reach the model, never a key or address. `--wiki` and `--consoles`
  work together (one shared helper loop).
- **Fixed:** the console lights' "old app" check never ran (the oracle's instruction table couldn't be loaded the
  way garlic-queue loaded it), so an out-of-date console program showed as online.
- **An online light for each console.** The bar at the top of every tab now has a light for the PS3 and the Xbox
  360 (green online, amber answering with a problem, red not answering, grey not set up); click one for the
  Consoles tab, which shows the same lights with what to do. They work on Windows and macOS too (the console
  builder isn't needed for them), and a console that refused the key isn't asked again until the key or address
  changes, so the PC is never locked out.
- **The window resizes cleanly.** It opens at a size that fits the screen; every tab scrolls when the window is too
  short for it (the Consoles tab's numbered pages scroll inside it) and text rewraps to the window's width instead
  of being cut off. The Consoles tab's checkboxes, notes and status line are tidier.
- **Keys never on the TV.** The PS3 and Xbox 360 apps showed part of the key (and the whole key with Show key).
  The key line now only says it's built in, and the Show key button is gone.
- **PS3 app no longer looks frozen.** It drew the screen only when something changed, so the PS3 couldn't show its
  own menu and looked locked up; it now hands the TV a picture about 30 times a second, and after the PS button menu
  closes it redraws and resets the controller. It also writes `USRDIR/boot.log` (startup steps, and where it is if
  it ever stops for 2 s) that you can open from the PC through webMAN. Tested on a PS3 with HEN.
- **Connection bar tells a missing key from a wrong one.** A server that wants a key used to show red "wants a key"
  even when the key was fine but not set where the window was opened (the app menu doesn't read `~/.profile`).
  It now says which: the key's variable isn't set there, or the server refused the key.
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
