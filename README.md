# garlic-queue

Ask a language model (an "LLM") that runs on your own hardware, and give it long lists of work to grind through
by itself: rewriting and double-checking code, summarizing log files, or answering a batch of questions. It keeps
count of every request, never sends something too big for the model, and picks up where it left off after a restart.

It also works as a **helper for an AI agent**: add it to Cline (in VS Code) or LM Studio as a tool, and the agent
can hand questions and long, repetitive jobs to your helper model while it keeps working
([docs/LOCAL-LLMS.md, section 8.1](docs/LOCAL-LLMS.md#81-add-garlic-queue-as-a-tool-in-cline-or-lm-studio)).

It works with any server that speaks the common "OpenAI-style" chat API, for example:

- **Garlic LLM**, which runs a model on a PS4 console ([garlicllm.dev](https://garlicllm.dev/))
- **llama.cpp**'s `llama-server` on a PC ([llama.cpp server docs](https://github.com/ggml-org/llama.cpp/tree/master/tools/server))
- **LM Studio** ([lmstudio.ai](https://lmstudio.ai/)) or **Ollama** ([ollama.com](https://ollama.com/))

Windows and Linux are both supported (macOS should work too). It needs only Python; nothing else is installed.

**What you need before you start:** a computer with Windows or Linux, an internet connection for the one-time
install, and about 15 minutes. No programming knowledge is needed: every step below is a command you can copy and
paste. Commands go in a **terminal**: on Windows that's **PowerShell** (Start menu, type `PowerShell`); on Linux,
open **Terminal** from your applications menu.

---

## Quick start (the short version)

1. **Get a model running** somewhere: the Garlic LLM app on a PS4, or LM Studio, Ollama or llama.cpp on a PC
   ([section 2](#2-get-an-llm-server-running)). Not sure? On a PC, LM Studio is the easiest.
2. **Install Python** 3.11 or newer ([section 3](#3-install-python)). On Windows, tick **"Add python.exe to PATH"**.
3. **Download garlic-queue**: on its GitHub page, **Code → Download ZIP**, then unzip it wherever you like. It is
   portable: its settings, jobs and results all stay inside that folder, so you can move it later.
4. **Open the window**: on Windows, double-click **`garlic.bat`** in the unzipped folder. On Linux, open a
   terminal in that folder and type `./garlic.sh`. Model on a PS4 or another computer? Type its address (like `192.168.1.20:8080`)
   and press **Connect**. Model on this computer? Press **Find it on this computer**. The bar at the top turns
   green and says **Connected** when it works.
5. **Ask something.** The window switches to its **Ask** tab by itself: type a question and press **Ask**. The
   answer appears underneath. (From a terminal it's `.\garlic.bat ask "..."` on Windows or `./garlic.sh ask "..."` on
   Linux.)

That's it. Everything else below explains each step in more detail, and what to do when something goes wrong.

**About the commands in this guide:** they are written as `garlic-queue ...`. If you're using `garlic.bat` or
`garlic.sh` (no install needed), type `.\garlic.bat ...` (Windows) or `./garlic.sh ...` (Linux) instead, in a
terminal opened in the garlic-queue folder. To open a terminal there: on Windows, open the folder, click the
address bar, type `powershell` and press Enter; on Linux, right-click inside the folder and choose **Open in
Terminal**.

---

## Contents

1. [The ideas in two minutes](#1-the-ideas-in-two-minutes)
2. [Get an LLM server running](#2-get-an-llm-server-running)
3. [Install Python](#3-install-python)
4. [Get garlic-queue](#4-get-garlic-queue)
5. [Tell it where the server is](#5-tell-it-where-the-server-is)
6. [Check everything with one command](#6-check-everything-with-one-command)
7. [Ask your first question](#7-ask-your-first-question)
8. [The queue: hands-off work](#8-the-queue-hands-off-work)
9. [Optional: an offline encyclopedia](#9-optional-an-offline-encyclopedia)
   (9b. [Optional: real PS3 and Xbox 360 instruction checks](#9b-optional-real-ps3-and-xbox-360-instruction-checks))
10. [Settings reference](#10-settings-reference)
11. [Troubleshooting](#11-troubleshooting)
12. [Safety notes](#12-safety-notes)
13. [For developers](#13-for-developers)

What changed in each version: [CHANGELOG.md](CHANGELOG.md).

---

## 1. The ideas in two minutes

- **LLM**: a program that reads text and writes text back, such as answers, code or summaries.
- **LLM server**: a program that keeps a model loaded and answers requests sent over your network. It has an
  **address** such as `http://localhost:8080`. `localhost` means "this same computer"; a server on another device
  has an address like `http://<that device's address>:8080`.
- **API key**: a password some servers ask for. garlic-queue reads it from an **environment variable** (a named value
  your terminal holds), so it is never saved in a file.
- **Context window**: how much text the model can handle at once (prompt plus answer), counted in **tokens**
  (a token is roughly 3 to 4 characters). garlic-queue asks the server for this number and refuses to send anything
  that won't fit, instead of getting a confusing error or a cut-off answer.
- **Job queue**: a to-do list for the model. You add jobs, start the **runner**, and walk away. The runner does one
  request at a time, saves its progress after every request, and writes a **report** for each finished job.
- **Tally**: a log of every request (when, what for, how long it took), plus your own note on whether the answer
  turned out right.

## 2. Get an LLM server running

You need exactly one of these. Follow the official instructions linked; they change over time, and they are the
authority on their own software.

### Option A: Garlic LLM on a PS4

Garlic LLM is free, open-source homebrew software that runs a model on a PS4, PS4 Slim or PS4 Pro. Its site lists
the supported firmware versions, the free storage space it needs and the install steps:

- Home and install steps: <https://garlicllm.dev/>
- Downloads: <https://garlicllm.dev/download/>
- Its README (setup, updates, troubleshooting): <https://github.com/leonardo-alegria/garlic-llm#readme>

To let your PC talk to it (from Garlic LLM's README):

1. Open Garlic LLM on the PS4 and go to its chat screen.
2. Press **L3** (push down the left stick). The API turns on, and the top of the screen shows its address, such as
   `API · <numbers>:8080`.
3. In step 5, choose **Garlic LLM on a PS4** and type `http://` followed by that address, for example
   `http://<numbers>:8080`.
4. Optional but wise: in Garlic LLM's **Settings → API and web chat**, turn on **Require a key**, so other devices
   on your network can't use it. Then set the key on your PC as shown in step 5.

The console and your PC must be on the same home network, and the Garlic LLM app must stay open on the console
while you use garlic-queue.

### Option B: a server on your PC

- **llama.cpp**: follow the [server docs](https://github.com/ggml-org/llama.cpp/tree/master/tools/server). Its
  default address is `http://localhost:8080`, and it reports its context window, which garlic-queue reads.
- **LM Studio**: start its local server from the app ([docs](https://lmstudio.ai/docs)); the address it shows is
  usually `http://localhost:1234`.
- **Ollama**: install it ([ollama.com](https://ollama.com/)), pull a model, and use `http://localhost:11434` with
  `model` set to that model's name.

LM Studio and Ollama don't tell other programs how much text their model can take at once (its "context window"),
so garlic-queue assumes 4096 tokens. If the model is set up for a different amount, put that number in
`context_tokens` in your settings (step 5), so big questions aren't cut off without warning. Where to see it:
LM Studio shows "context length" when you load a model; for Ollama see its documentation on context length.

**Step-by-step guides** for LM Studio, Ollama, Google Gemini, other cloud services, and the Cline coding agent
(including how to add garlic-queue to Cline or LM Studio as a tool, and what MCP servers such as REA are):
**[docs/LOCAL-LLMS.md](docs/LOCAL-LLMS.md)**.

**Using it on code** (decompilation, tidying decompiled functions, compiler and test logs, batch jobs, and a
walkthrough of a decompilation project in Cline with LM Studio):
**[docs/CODE-WORK.md](docs/CODE-WORK.md)**.

## 3. Install Python

garlic-queue needs **Python 3.11 or newer**.

**Windows**: install Python from <https://www.python.org/downloads/>. On the first installer screen, tick **"Add
python.exe to PATH"**. Then open **PowerShell** (Start menu, type `PowerShell`) and check:

```powershell
py --version
```

**Linux**: most systems already have it. Open a terminal and check:

```bash
python3 --version
```

If it says 3.10 or lower, or "not found", install a newer Python with your system's package manager, or from
<https://www.python.org/downloads/>.

On Windows, if `py` is "not recognized" but `python --version` works, use `python` wherever this guide says `py`.

## 4. Get garlic-queue

**The easy way (nothing to install):** download this project (on its GitHub page, **Code → Download ZIP**) and
unzip it. That's all: `garlic.bat` (Windows) and `garlic.sh` (Linux) in that folder run garlic-queue with your
Python. Use them in place of `garlic-queue` in every command (see "About the commands" near the top). Skip to step 5.

**The installed way** (lets you type `garlic-queue` from any folder): download the project as above, or with git:

```bash
git clone https://github.com/<owner>/garlic-queue.git
```

Then open a terminal **inside that folder** and install it into a private environment (a "virtual environment",
so nothing is installed system-wide).

**Linux:**

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
python -m pip install .
```

**Windows (PowerShell):**

```powershell
py -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
python -m pip install .
```

If Windows says running scripts is disabled, run this once and try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

If Linux says `ensurepip is not available` at the first command, your system keeps the venv tool in a separate
package. On Debian, Ubuntu and similar systems install it with `sudo apt install python3-venv`, then try again.

The install step downloads Python's standard build tools the first time, so it needs the internet; garlic-queue
itself needs nothing else.

Each time you open a new terminal later, run the `activate` line again before using `garlic-queue`.
(You can also skip installing and run `python -m garlic_queue ...` from this folder instead of `garlic-queue ...`.)

## 5. Tell it where the server is

**The easy way: the window.** On Windows, double-click `garlic.bat`; on Linux, run `./garlic.sh` in the
garlic-queue folder. If you installed it, `garlic-queue setup` does the same:

```bash
garlic-queue setup
```

A window opens on its **Connect** tab, which offers two boxes; use the one that fits. **On this computer:** start
your model program, then press **Find it on this computer**: it looks for LM Studio, Ollama and llama.cpp, asks a one-word test question, saves the settings and
takes you to the **Ask** tab. **On a PS4 or another computer:** type its address (for example
`192.168.1.20:8080`; on a PS4, press L3 on Garlic LLM's chat screen to see it) and press **Connect**.

**Is it connected?** The bar at the top of every tab says so: a green dot and "Connected to <model> at
<address>", or a red dot and what's wrong. It checks every 15 seconds (it only asks for the model list, so it
never sends a question); **Check now** checks at once.

Need more control (Google Gemini, a key, the context size, a particular model)? Tick **Show advanced settings**:
pick your program, click **Find models** and pick one, set the context if the hint asks you to, then click
**Test connection** and **Save settings**. The window is dark; `garlic-queue setup --light` opens it in light
colors. The window never asks for your key: if your server needs one, put it in
an environment variable as shown below, and the window tells you whether it's set.

If the window doesn't open: on Linux, Tkinter may be a separate package (`sudo apt install python3-tk` on
Debian and Ubuntu, `sudo dnf install python3-tkinter` on Fedora). Or use the text-file way below; it does the same.

**The text-file way.** Create your settings file:

```bash
garlic-queue init
```

It prints where it wrote the file. Open that file in any text editor (Notepad on Windows is fine) and set
`base_url` to your server's address from step 2, keeping the quotes, for example:

```toml
base_url = "http://localhost:8080"
```

**If your server needs a key**, put it in an environment variable. Type it at a hidden prompt so it doesn't end up in
your terminal history:

**Linux** (bash, the usual terminal; lasts until you close the terminal):

```bash
read -rs -p "API key: " GARLIC_QUEUE_API_KEY && export GARLIC_QUEUE_API_KEY && echo
```

**Windows, PowerShell 7** (lasts until you close the window):

```powershell
$env:GARLIC_QUEUE_API_KEY = Read-Host "API key" -MaskInput
```

On Windows PowerShell 5 (no `-MaskInput`), or to keep the key across restarts, add a user environment variable named
`GARLIC_QUEUE_API_KEY` in **Settings → System → About → Advanced system settings → Environment Variables**, then
open a new terminal.

You can instead set the address without a file: `GARLIC_QUEUE_BASE_URL` (see [section 10](#10-settings-reference)).

## 6. Check everything with one command

```bash
garlic-queue doctor
```

It checks your Python, your settings file, the data folder, whether the server answers, whether the key is
accepted, the context window, and sends one tiny test question. Every line is `[ ok ]`, `[note]` (fine, just
information) or `[FAIL]` with what to fix. It ends with "All set." when you're ready. The key's value is never shown.

## 7. Ask your first question

**In the window:** open the **Ask** tab, type your question, press **Ask** (or Ctrl+Enter). The answer appears
underneath, with **Copy the answer** next to it. A slow server (a PS4 reading a long question) can take minutes; the
window counts the seconds and stays usable. **Answer it later (queue)** instead keeps the question as a job: the Jobs tab
shows its answer when it's done, and you can close the window meanwhile once the queue runs elsewhere.

**From a terminal:**

```bash
garlic-queue ask "In two sentences, what is a hash table?"
```

Other ways to give the question. To ask what's in a text file, put `@` before its name, **inside single quotes**
(PowerShell gives a bare `@` a meaning of its own; the quotes work in every terminal):

```bash
garlic-queue ask '@question.txt'
```

On Linux you can also send a file in with `<`:

```bash
garlic-queue ask - < question.txt
```

```bash
garlic-queue ask --system "Answer like a patient teacher." "Why is the sky blue?"
```

Each answer ends with a call number. When you've checked the answer, record how it held up; over time the tally
shows how far you can trust the model:

```bash
garlic-queue verdict 1 right
```

```bash
garlic-queue tally
```

## 8. The queue: hands-off work

### Add jobs

There are three kinds of job.

**`qa`**: one question, one answer.

```bash
garlic-queue add qa --prompt "List five uses for a binary search."
```

**`review`**: the model rewrites a text toward a goal, then checks its own work over and over. Each round, two
separate requests (a review against the goal, and a line-by-line comparison with the original) must each end with
`VERDICT: CLEAN` or `VERDICT: ISSUES`. If either finds issues, the draft is revised and checked again. The job is
**converged** after two rounds in a row where both checks say clean; after `max_passes` rounds without that it ends
**unsure**. `--forbid` adds a mechanical check: a draft that still matches that pattern is never counted clean,
whatever the model says. The result is a draft for you to check, not finished work.

```bash
garlic-queue add review --file mycode.py --goal "Make it work without global variables; behavior must not change"
```

**`triage`**: judges a log file. **Your rules decide the verdict, not the model**: a non-zero exit code or a line
matching a `--fail-pattern` means FAIL, a `--warn-pattern` match means WARN, otherwise PASS. The model only writes a
short summary of the relevant lines (the lines around failures first). Before anything is sent, things that look
like file paths, web addresses, network addresses, e-mail addresses, passwords, keys and long tokens are replaced
with placeholders such as `<path>`. This catches the common cases, not every possible one, so don't send logs you
couldn't show the server's owner.

```bash
garlic-queue add triage --log examples/sample.log --exit-code 1 --fail-pattern FAILED --fail-pattern Traceback --warn-pattern WARNING
```

(Run the examples from the garlic-queue folder, since they use the sample files in `examples/`.) Add `--wait` to any
`add` to stay until the job is finished and print its result (a runner must be working on the queue: the window's
**Start answering** button, or `garlic-queue run` in another terminal). Jobs can also come
from a JSON file:

```bash
garlic-queue add --spec examples/review-job.json
```

**Tracks**: give jobs a `--track` name. The runner takes turns between tracks, so a long list in one track doesn't
hold up the others.

### Start, watch and stop the runner

**In the window:** the Jobs tab's **Start answering** button works through the queue while the window is open, and
turns into **Pause** (it finishes the answer in progress first). Closing the window stops it the same way.

**From a terminal:** start it (it keeps waiting for new jobs; add `--once` to exit when the list is empty):

```bash
garlic-queue run
```

In a second terminal (activate the environment there too), watch progress:

```bash
garlic-queue list
```

Read a finished job's report (reports are also saved as Markdown files in the `reports` folder of your data folder;
`garlic-queue config` shows where that is):

```bash
garlic-queue show <job id>
```

To save only the result (a review's final draft or a question's answer) as a UTF-8 file, add `--out`:
`garlic-queue show <job id> --out result.txt`. `garlic-queue list` shows each job's file name; `--name` on `add`
sets your own label.

For a thinking model, `--think` on `add` or `ask` sets thinking for that job alone: `--think none` for quick jobs,
`--think high` for a hard review. Without it, the `reasoning_effort` setting decides. When to use which:
[docs/LOCAL-LLMS.md, section 10](docs/LOCAL-LLMS.md#10-thinking-models-should-thinking-be-on).

Stop it. It finishes the request in flight, then exits. Pressing **Ctrl+C** in its window also works.

```bash
garlic-queue stop
```

To continue, run `garlic-queue run` again: every job resumes where it stopped, even after a reboot.

Other commands: `garlic-queue wiki ...` (the offline encyclopedia, section 9), `garlic-queue cancel <job id>` (works while the runner is going; it takes effect after the request in flight), `garlic-queue retry <job id>` (for finished jobs: `failed`, `unsure`, `too large`, `cancelled`), `garlic-queue config`
(shows your settings, never the key), `garlic-queue mcp` (used by agent apps, not typed by hand: see
[docs/LOCAL-LLMS.md, section 8.1](docs/LOCAL-LLMS.md#81-add-garlic-queue-as-a-tool-in-cline-or-lm-studio)), and
`garlic-queue <command> --help` for all options.

**What the job statuses mean:** `queued` (waiting), `working` (in progress), `answering` (an agent's quick
question that took longer than the agent waits: the request in flight finishes it and keeps the answer), `done`, `unsure` (a review that didn't
converge), `too large` (wouldn't fit the context window: split the input into smaller pieces and add those),
`failed` (the server failed `max_failures` times in a row; fix the cause, then `retry`), `cancelled`.
If the server can't be reached or is busy, jobs stay `queued` with "waiting for the server" and the runner tries
again after 15 seconds, then longer, up to 10 minutes; this never counts as a failure. When the server says how
long to wait (a busy queue, a model loading), the runner waits exactly that long instead. `run --once` gives up after
about 25 minutes without a server, and the jobs keep their place for the next run.

### Use it in the window

The window that `garlic.bat` or `./garlic.sh` opens (also `garlic-queue window`) has a **Jobs** tab: whether the
server is online and busy, whether a runner is working on the queue, and every job with its status, refreshed every
10 seconds. Click a job to read its answer underneath (double-click opens the report file). **Start answering** / **Pause**,
**Cancel the selected one** and **Try the selected one again** do what `run`, `stop`, `cancel` and `retry` do. Once your
settings are saved, the window opens on the **Ask** tab; `garlic-queue window --tab Jobs` (or `--tab Connect`) opens
it on another tab.

**Your own tabs.** If something else of yours uses the same model (a script, a long job), you can watch it in the
same window: put a Python file in the `panels` folder inside the garlic-queue folder (installed copies: a `panels`
folder next to the settings file). It needs a `TITLE` and a `build(parent, colors)` function that puts Tkinter
widgets into `parent`, for example:

```python
TITLE = "My job"

def build(parent, colors):
    from tkinter import ttk
    ttk.Label(parent, text="Hello from my own tab").pack(anchor="w")
```

A file that fails shows its error in its tab instead of stopping the window. Files whose names start with `_` are
skipped (use them for helpers). Panel files are ordinary programs that run with your rights: only put files there
that you wrote or trust. The `panels` folder is yours, like `settings.toml`, and isn't shared if you publish a copy.

## 9. Optional: an offline encyclopedia

The model can look facts up in a copy of Wikipedia stored on your own computer, with no internet. There's a
complete beginner's guide: **[docs/OFFLINE-WIKIPEDIA.md](docs/OFFLINE-WIKIPEDIA.md)**. In short:

1. Download a Wikipedia `.zim` file from <https://download.kiwix.org/zim/wikipedia/> (start with a small
   `wikipedia_en_100_...` file to test).
2. Install the reader: `python -m pip install libzim`
3. Point garlic-queue at the file: `garlic-queue wiki use "<where the .zim file is>"`
4. Test it: `garlic-queue wiki get "Moon"`
5. Ask with it: `garlic-queue ask --wiki "your question"`

The file is only ever read, never changed.

## 9b. Optional: real PS3 and Xbox 360 instruction checks

If you work on a PS3 or Xbox 360 decompilation, recompilation or emulator, the **PS3 + Xbox 360 PowerPC
Instruction Oracle** (a separate program) runs single PowerPC, FPU, AltiVec and VMX128 instructions on your own
consoles and gives back the exact result bits. It comes with garlic-queue (the `console-oracle` folder), and
garlic-queue's window sets it up, builds it, installs it and tests it for you. Open the **Consoles** tab and follow
it from top to bottom:

- **Where garlic-queue lives:** building the console programs needs the garlic-queue folder on a Linux drive (not
  a USB stick or a Windows-formatted drive) with no spaces in its path, such as `~/garlic-queue`. The tab says so
  if yours isn't.
- **Oracle folder:** leave it blank to use the copy that comes with garlic-queue (or pick another copy with
  **Browse**, then **Use this folder**). Tick the consoles you have.
- **1 Settings:** type the PS3's webMAN login (if you set one) and pick the 360's USB stick. Once
  the oracle runs on a console, **Find my consoles** fills in the addresses. Keys are made for you, built into the
  console programs, and never shown.
- **2 Build:** for the PS3, just press **Make the PS3 app and install it**: it gets the tools the first time (a
  few minutes), makes the package and installs it through webMAN MOD, checking each step worked before the next.
  **Only make the .pkg file** stops after making it and opens its folder. (Step-by-step buttons are underneath:
  **Get tools** once, PS3 a few minutes, 360 30 to 90 minutes, then **Build**.) Everything is downloaded into the
  oracle's folder; nothing is installed on the rest of your PC. Building needs Linux, or WSL 2 with Ubuntu on
  Windows.
- **3 Install:** **Send to PS3** (with webMAN MOD running) and start the app from the XMB, or **Copy to USB
  stick** and start XeLL on the 360. No network to the PS3? **Copy the .pkg to a USB stick** and install it from
  the XMB's Package Manager. Each console's screen shows its address. The page also shows **what goes where on the
  PS3**: the `.pkg` is uploaded to `/dev_hdd0/packages/` over webMAN's FTP, webMAN installs it, and the app lands
  in `/dev_hdd0/game/MATHV0001/` (`PARAM.SFO`, `ICON0.PNG`, `USRDIR/EBOOT.BIN`). The oracle's README, section
  "Installing on the PS3: what goes where", has the details and the by-hand ways. For the 360 there's a big
  button too, **Make the 360 program and put it on the stick** (on page 2): nothing is installed on the 360; the
  program goes on a FAT32 stick as `xenon.elf` and XeLL starts it from there each time (with a network cable in).
  The copy refuses a stick that has `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z` or `vmlinux` at its top,
  because XeLL would start that instead (`updflash.bin` even re-flashes the console). The oracle's README section
  "Starting it on the Xbox 360: what goes where" has the details.
- **4 Test:** **Self-test** first, then **Compare PS3 vs 360**, a speed test, or each console's own web page.

The **Details** box underneath says what each step is doing, in plain words. Anything that changes a console (or
deletes build files) asks first, only one step runs at a time, and keys and passwords are wiped from everything
shown. The oracle's README has the console-side requirements (custom firmware or HEN with webMAN MOD for the PS3,
XeLL for the 360).

From a terminal:

```bash
garlic-queue oracle status
garlic-queue oracle selftest
garlic-queue oracle exec --on x360 --op vrsqrtefp128 --operands '{"vb": "3f8000003f8000003f8000003f800000"}'
garlic-queue oracle compare --op 'f*' --cases 500
garlic-queue oracle record --on x360 --op 'v*128' --cases 100 --out vmx128.jsonl
```

Everything after the command goes to the oracle's own client (its README lists the options); `--on ps3`,
`--on x360` or `--on both` picks the console. Agent apps get the matching tools (`oracle_exec`, `oracle_compare`,
`oracle_sweep`, ...) automatically once the oracle is set up.

## 10. Settings reference

The settings file is TOML (see `garlic_queue/config.example.toml`, with a comment on every setting). It is looked
for in this order: `--config <file>`, the `GARLIC_QUEUE_CONFIG` variable, `./garlic-queue.toml`, then
`settings.toml` in the garlic-queue folder.

**Everything stays in the garlic-queue folder (portable).** Run from the unzipped folder (with `garlic.bat`,
`garlic.sh`, `python -m garlic_queue`, or from an agent app), garlic-queue keeps its settings (`settings.toml`)
and its jobs, reports and tally (the `data` folder) inside that folder. Move or copy the whole folder, to another
drive, a USB stick or another computer, and it all goes with it. Paths you write in `settings.toml` without a
drive or leading `/` (such as `data_dir = "data"` or `wiki_zim = "wiki/wikipedia.zim"`) count from that folder,
so they move too. (Installed with `pip install .` instead, it uses your user folders: `~/.config/garlic-queue/` and
`~/.local/share/garlic-queue/` on Linux, `%APPDATA%\garlic-queue\` and `%LOCALAPPDATA%\garlic-queue\` on
Windows. To keep even an installed copy in one folder, set the `GARLIC_QUEUE_HOME` variable to that folder.)
`garlic-queue doctor` says which way it's working.

| Setting | Default | Allowed | What it does |
|---|---|---|---|
| `base_url` | `http://localhost:8080` | starts with `http://` or `https://` | server address; `/v1/chat/completions` is added for you (only `/chat/completions` when the address already ends in a version such as `/v1` or Gemini's `/v1beta/openai`) |
| `model` | empty | any name your server knows | model name; empty lets the server choose |
| `api_key_env` | `GARLIC_QUEUE_API_KEY` | letters, digits, `_` | the name of the variable holding the key |
| `timeout_seconds` | 300 | 5 to 3600 | how long to wait for one answer |
| `temperature` | 0.2 | 0.0 to 2.0 | lower is more predictable |
| `max_reply_tokens` | 1500 | 16 to 32768 | longest answer to ask for |
| `context_tokens` | 0 | 0, or 512 to 1048576 | 0 asks the server; set it if your server doesn't report it |
| `fallback_context_tokens` | 4096 | 512 to 1048576 | used when the server doesn't say |
| `chars_per_token` | 3.5 | 1.0 to 8.0 | for the size estimate; lower is more cautious. If a job ends `too large` with "the server says the question doesn't fit", lower it (to 2.5, say) |
| `safety_margin_tokens` | 256 | 0 to 8192 | room kept free so the server never refuses a borderline prompt |
| `max_input_chars` | 0 | 0 to 10000000 | extra limit on prompt length in characters (0 = none) |
| `data_dir` | the `data` folder inside the garlic-queue folder | any folder you can write to; a relative path counts from the settings file's folder | jobs, reports and the tally (installed copies: see above) |
| `pause_seconds` | 5 | 0 to 3600 | rest between queue requests |
| `max_failures` | 3 | 1 to 100 | failures in a row before a job is marked failed |
| `strip_thinking` | true | true or false | removes `<think>` blocks from answers |
| `reasoning_effort` | empty | empty, `none`, `minimal`, `low`, `medium`, `high` | how hard a thinking model thinks; empty = not sent. When to turn thinking on or off: [docs/LOCAL-LLMS.md, section 10](docs/LOCAL-LLMS.md#10-thinking-models-should-thinking-be-on) |
| `wiki_zim` | off | a `.zim` file | offline encyclopedia ([guide](docs/OFFLINE-WIKIPEDIA.md); `garlic-queue wiki use` sets it for you) |
| `wiki_max_chars` | 4000 | 200 to 100000 | characters of each article the model gets |
| `wiki_rounds` | 3 | 0 to 10 | lookups per question |
| `log_level` | empty (info) | empty, `info`, `debug` | how much goes in the logs (section 11, Logs) |
| `oracle_dir` | the bundled `console-oracle` | a folder | the PS3 / Xbox 360 instruction oracle (section 9b) |
| `ps3_url`, `x360_url` | the oracle builder's | `http://<console address>:<port>` | console addresses, private network only (section 9b) |

One rule ties settings together: `max_reply_tokens` plus `safety_margin_tokens` must be smaller than the context
window, or there's no room left for the question. A value outside its range is refused when garlic-queue starts,
with a message naming the setting. **Every limit (settings, command options, job files, and the model's own
limits) is listed in [docs/LIMITS.md](docs/LIMITS.md).**

Environment variables override the file: `GARLIC_QUEUE_BASE_URL`, `GARLIC_QUEUE_MODEL`,
`GARLIC_QUEUE_CONTEXT_TOKENS`, `GARLIC_QUEUE_DATA_DIR`, `GARLIC_QUEUE_TIMEOUT`, `GARLIC_QUEUE_WIKI_ZIM`.

## 11. Troubleshooting

Start with `garlic-queue doctor`; it names most problems directly.

**Logs.** Everything garlic-queue does is logged in the `logs` folder inside the data folder (in the portable
folder: `data/logs`). `garlic-queue.log` has every command, every request to the model server (where, how big,
how long, the result), the queue, the agent tools, the window and every error with its full traceback;
`console-oracle.log` has everything the Consoles tab's steps print. Each file is kept to 2 MB plus 5 older ones, so
they never fill the disk. Keys and passwords are replaced with `[hidden]` before anything is written.

- See them: `garlic-queue logs` (add `--console` for the console log), or **Open the logs folder** on the Jobs or
  Consoles tab.
- More detail: add `--debug` to any command (everything is logged, including questions and answers, and also
  printed on screen), set `GARLIC_QUEUE_DEBUG=1`, or put `log_level = "debug"` in `settings.toml`.
- Asking for help: `garlic-queue logs --report` (or **Make a debug report** on the Jobs tab) writes one text file
  with the checks, your settings and the end of both logs, without keys or passwords. Read it before sharing it:
  it can contain your file and folder names.
- A crash never shows a wall of code: you get one line, and the traceback goes to the log.

| Problem | What to do |
|---|---|
| `ensurepip is not available` (Linux) | install your system's venv package (see step 4), then repeat step 4 |
| `garlic-queue: command not found`, or "not recognized" | use the launcher instead: `.\garlic.bat ...` (Windows) or `./garlic.sh ...` (Linux) in the garlic-queue folder; or activate the environment (step 4) |
| `./garlic.sh: Permission denied` | type `sh garlic.sh ...` instead (the zip lost the "may run" mark) |
| `garlic.bat` flashes and closes | open PowerShell in the folder and type `.\garlic.bat doctor` to read the message |
| `no settings file yet, so garlic-queue is trying ...` | open the window (double-click `garlic.bat`, or `./garlic.sh`) and type the model's address and press **Connect** (or press **Find it on this computer**) |
| the window's **Find it on this computer** says it couldn't find a model program | start LM Studio and switch its server on (Developer tab), or start Ollama, then press it again. A PS4 or another computer: type its address and press **Connect** |
| an agent's `ask_model` says the model is still answering | normal on slow hardware: the answer is kept in the job it names; the agent fetches it with `get_result` |
| `cannot reach ...` | is the server running (for Garlic LLM: is the app open on the console)? Is the address right, including `http://` and the port? For a server on another device: same network, and its firewall allows the port |
| `server refused the key (HTTP 401/403)` | the key variable is missing or wrong; set it again in this terminal (step 5) |
| `context window: ... fallback` | your server doesn't report it; set `context_tokens` to the value from your server's settings |
| a job ends `too large` | the input doesn't fit; split it into smaller pieces |
| a job ends `failed` | see `garlic-queue list` for the last error, fix it, then `garlic-queue retry <job id>` |
| `another runner is already working on this data folder` | a runner is already going (maybe in another window); stop it with `garlic-queue stop`. If it crashed, `garlic-queue list` says so and the lock clears itself after 10 minutes (longer when `timeout_seconds` is over 300) |
| `settings problem: ...` | the message names the line; text values need quotes. `garlic-queue doctor` still runs, and `garlic-queue init --force` writes a fresh settings file |
| `note: unknown setting ... was ignored` | a setting name is misspelled; compare it with section 10 |
| answers contain `<think>` text | keep `strip_thinking = true` |
| `the model used all N reply tokens before answering` | a thinking model ran out of room: raise `max_reply_tokens`, or turn thinking down ([docs/LOCAL-LLMS.md, section 10](docs/LOCAL-LLMS.md#10-thinking-models-should-thinking-be-on)) |
| very slow answers | normal for small hardware; lower `max_reply_tokens` or raise `timeout_seconds` |

## 12. Safety notes

- **Never put your API key in a file you share or commit.** garlic-queue refuses a config file that contains
  `api_key`, reads the key only from the environment, never prints it, and hides it if it ever shows up in an
  answer.
- Your settings and data live in your user folders, outside this project, so they aren't published by accident
  if you share a copy of it. A `garlic-queue.toml` or `garlic-queue-data/` inside the project folder is ignored by
  git (`.gitignore`). Keep it that way: they can contain your server's address, your prompts and your answers.
- Anything you send goes to the server you configured. Don't send private material to a server you don't control.
- Model output can be wrong while sounding sure. Treat `review` results as drafts and check them; `triage` verdicts
  come from your rules for exactly this reason.
- The wiki plugin only reads the `.zim` file.

## 13. For developers

Run the tests (they start a small fake server on your own computer; no real LLM needed):

```bash
python -m unittest discover -s tests
```

Check that everything builds (all Python compiles, the scripts parse, every console C file is part of a console
build, and the shared C compiles with your C compiler for both consoles; the real console builds come from the
Consoles tab):

```bash
python3 tools/check_build.py
```

Layout: `garlic_queue/config.py` (settings), `client.py` (HTTP, context discovery, size guard, key masking),
`tally.py`, `queue.py` (job store, round-robin runner, resume, stop), `tasks/` (one file per task type),
`wiki.py`, `cli.py`, `consoles.py` and `consoles_tab.py` (the console oracle). `console-oracle/` is the PS3 + Xbox
360 PowerPC Instruction Oracle (its own README explains it). User guides are in `docs/`. A new task type is a class with `kind`, `start(spec)`, `step(state, llm)` (one model call per
step, so every job stays resumable) and `report(state)`, registered in `tasks/__init__.py`.

## License

MIT; see [LICENSE](LICENSE). One exception inside `console-oracle/`: the Xbox 360 Makefile text
(`X360_MAKEFILE` in `console-oracle/ps3_oracle_core.py`) is adapted from devkitxenon's example Makefile and stays
under the GPL; see `console-oracle/README.md`, Credits. The console toolchains it downloads (ps3dev/PSL1GHT,
libxenon) and their pinned downloads (tinyexpr, font8x8) have their own licenses. Garlic LLM, llama.cpp, LM Studio, Ollama, Cline, Gemini, REA, Ghidra, Kiwix and libzim are separate projects
with their own licenses; garlic-queue contains none of their code and only talks to them over their public
interfaces.
