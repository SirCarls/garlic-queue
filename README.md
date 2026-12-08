# garlic-queue

> **New to all of this?** Start with **[docs/START-HERE.md](docs/START-HERE.md)**: a step-by-step guide from
> nothing, including setting up Garlic LLM on a PS4 or LM Studio on your computer.
>
> **Want the short, plain-text version?** **[GUIDE.txt](GUIDE.txt)** has every step and command on one page, with
> what you should see and what to do when something fails. It's written so a small local model can read it too:
> paste it into your model's chat and it can walk you through. The window's **Guide** tab shows it, and
> `garlic-queue guide` prints it.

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

**What you need before you start:** a computer with Windows, macOS or Linux, an internet connection for the
one-time install, and about 15 minutes. No programming knowledge is needed: every step below is a button to press
or a command you can copy and paste. Commands go in a **terminal**: on Windows that's **PowerShell** (Start menu,
type `PowerShell`); on macOS, **Terminal** (press Cmd+Space and type `Terminal`); on Linux, open **Terminal** from
your applications menu.

---

## Quick start (the short version)

1. **Get a model running** somewhere: the Garlic LLM app on a PS4, or LM Studio, Ollama or llama.cpp on a PC
   ([section 2](#2-get-an-llm-server-running)). Not sure? On a PC, LM Studio is the easiest.
2. **Install Python** 3.11 or newer ([section 3](#3-install-python)). On Windows, if the installer shows
   **"Add python.exe to PATH"**, tick it.
3. **Download garlic-queue**: on its GitHub page, **Releases → Source code (zip)** (or **Code → Download ZIP**),
   then unzip it wherever you like (on Windows: right-click, **Extract All**). It is portable: its settings, jobs
   and results all stay inside that folder, so you can move it later.
4. **Open the window**: on Windows, double-click **`garlic.bat`** in the unzipped folder. On macOS or Linux, open
   a terminal in that folder and type `./garlic.sh`. Model on a PS4 or another computer? Type its address (like
   `192.168.1.20:8080`) and press **Connect**. (For Garlic LLM, the steps in
   [START-HERE, Part 7A](docs/START-HERE.md#part-7a-connect-to-garlic-llm-on-a-ps4) are safer: they leave the
   model name empty, so a PS4 with both models never switches between them.) Model on this computer? Press
   **Find it on this computer**. The bar at the top turns green and says **Connected** when it works.
5. **Ask something.** The window switches to its **Ask** tab by itself: type a question and press **Ask**. The
   answer appears underneath. (From a terminal it's `.\garlic.bat ask "..."` on Windows or `./garlic.sh ask "..."` on
   macOS and Linux.)

That's it. Everything else below explains each step in more detail, and what to do when something goes wrong.

**About the commands in this guide:** they are written as `garlic-queue ...`. If you're using `garlic.bat` or
`garlic.sh` (no install needed), type `.\garlic.bat ...` (Windows) or `./garlic.sh ...` (macOS and Linux) instead,
in a terminal opened in the garlic-queue folder. To open a terminal there: on Windows, open the folder, click the
address bar, type `powershell` and press Enter; on macOS or Linux, open Terminal, type `cd` and a space, drag the
folder onto the Terminal window and press Enter (on Linux you can also right-click inside the folder and choose
**Open in Terminal**).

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
   (9b. [Optional: real PS3 and Xbox 360 instruction checks](#9b-optional-real-ps3-and-xbox-360-instruction-checks),
   9c. [Optional: modules](#9c-optional-modules-a-calculator-a-logic-checker-your-own),
   9d. [Optional: a program or another MCP server instead of a server](#9d-optional-a-program-or-another-mcp-server-instead-of-a-server),
   9e. [Optional: two or more servers at once](#9e-optional-two-or-more-servers-at-once),
   9f. [Optional: checking readable code against recompiled code](#9f-optional-checking-readable-code-against-recompiled-code))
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
  your computer hands to the programs you start), so garlic-queue never saves it in its own files.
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

Garlic LLM is free, open-source homebrew software by another author that runs a model on a PS4, PS4 Slim or PS4
Pro. It needs **GoldHEN** on the console, which you install at your own risk
([GoldHEN's page](https://github.com/GoldHEN/GoldHEN)). Its site lists the supported firmware versions, the free
storage space it needs (about 6 GB for the 9B package, 7 GB for the 27B, 12 GB for both) and the install steps:

- Home and install steps: <https://garlicllm.dev/>
- Downloads (with a SHA-256 for each file, to check the download): <https://garlicllm.dev/download/>
- Its README (setup, updates, troubleshooting): <https://github.com/leonardo-alegria/garlic-llm#readme>

In short: copy the `.pkg` file to a USB drive formatted as **exFAT** (FAT32 can't hold a file over 4 GB), and on
the PS4 install it from **Settings → Debug Settings → Game → Package Installer**. Every step, for beginners:
[docs/START-HERE.md, Part 2A](docs/START-HERE.md#part-2a-garlic-llm-on-a-ps4).

To let your PC talk to it (from Garlic LLM's README):

1. Open Garlic LLM on the PS4 and go to its chat screen.
2. Press **L3** (push down the left stick). The API turns on, and the top of the screen shows its address, such as
   `API · <numbers>:8080`. If it shows `API · :8080` with no numbers, the address is in the PS4's **Settings →
   Network → View Connection Status**.
3. In step 5, type that address in the **On a PS4 or another computer** box (for example `<numbers>:8080`) and
   press **Connect**. garlic-queue leaves the model name empty for Garlic LLM, so the PS4 answers with whichever
   model it's running. (With Garlic's package that has both models, naming the one that isn't running makes the
   PS4 restart the app with it, and requests get a "model_loading" error meanwhile.)
4. To keep the API on, turn on **Turn on when Garlic opens** in Garlic LLM's **Settings → API and web chat**
   (press OPTIONS on the chat screen).
5. Optional but wise: on the same page, turn on **Require a key**, so other devices on your network can't use it.
   Then set the key on your PC as shown in step 5.

The console and your PC must be on the same home network, and the Garlic LLM app must stay open on the console
while you use garlic-queue. It answers one request at a time and keeps up to 8 more waiting; more get a "busy"
answer, and garlic-queue's queue waits and tries again by itself.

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
**[docs/CODE-WORK.md](docs/CODE-WORK.md)**. Agent apps connected to garlic-queue also get tools that compute
instead of guessing, for Original Xbox, Xbox 360 and PS3 code (PowerPC rotates and branches, magic-number division,
float and vertex formats, hashes, MSVC names, XBE and XEX headers): its section 10 lists them, and the
`tool_profile` setting picks the consoles you work on.

## 3. Install Python

garlic-queue needs **Python 3.11 or newer**.

**Windows**: install Python from <https://www.python.org/downloads/>. The download is either the **Python install
manager** (nothing to tick) or the classic installer: on its first screen, tick **"Add python.exe to PATH"**. Then
open **PowerShell** (Start menu, type `PowerShell`) and check:

```powershell
py --version
```

(`py` is the short command Windows uses to start Python. If the install manager asks to install Python, answer
`Y`.)

**macOS**: install Python from <https://www.python.org/downloads/> (open the `.pkg` file and click through it).
Then open **Terminal** and check:

```bash
python3 --version
```

**Linux**: most systems already have it. Open a terminal and check:

```bash
python3 --version
```

If it says 3.10 or lower, or "not found", install a newer Python with your system's package manager, or from
<https://www.python.org/downloads/>. On macOS, if it still shows an older version, open a new Terminal window.

On Windows, if `py` is "not recognized" but `python --version` works, use `python` wherever this guide says `py`.

## 4. Get garlic-queue

**The easy way (nothing to install):** download this project and unzip it. On its GitHub page, open
**Releases**, then the newest release, and download **Source code (zip)**; or use **Code → Download ZIP** for the
latest version. On Windows, unzip it with right-click, **Extract All** (don't run anything from inside the zip).
That's all: `garlic.bat` (Windows) and `garlic.sh` (macOS and Linux) in that folder run garlic-queue with your
Python. Use them in place of `garlic-queue` in every command (see "About the commands" near the top). Skip to step 5.

**The installed way** (lets you type `garlic-queue` from any folder): download the project as above, or with git,
using the address under the green **Code** button on the project's GitHub page:

```bash
git clone https://github.com/YOUR-NAME/garlic-queue.git
```

(`YOUR-NAME/garlic-queue` stands for wherever you found garlic-queue on GitHub; copy the real address from that
page.)

Then open a terminal **inside that folder** and install it into a private environment (a "virtual environment",
so nothing is installed system-wide).

**macOS and Linux:**

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
python3 -m pip install .
```

**Windows (PowerShell):**

```powershell
py -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
py -m pip install .
```

(`py` uses the environment you just activated.)

If Windows says running scripts is disabled, run this once and try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

If Linux says `ensurepip is not available` at the first command, your system keeps the venv tool in a separate
package. On Debian, Ubuntu and similar systems install it with `sudo apt install python3-venv`, then try again.

The install step downloads Python's standard build tools the first time, so it needs the internet; garlic-queue
itself needs nothing else.

Each time you open a new terminal later, run the `activate` line again before using `garlic-queue`.
(You can also skip installing and run `py -m garlic_queue ...` on Windows, or `python3 -m garlic_queue ...` on
macOS and Linux, from this folder instead of `garlic-queue ...`.)

## 5. Tell it where the server is

**The easy way: the window.** On Windows, double-click `garlic.bat`; on macOS or Linux, run `./garlic.sh` in the
garlic-queue folder. If you installed it, `garlic-queue setup` does the same:

```bash
garlic-queue setup
```

A window opens on its **Connect** tab, which offers two boxes; use the one that fits. **On this computer:** start
your model program, then press **Find it on this computer**: it looks for LM Studio, Ollama and llama.cpp, picks
a model, asks a one-word test question, saves the settings and takes you to the **Ask** tab. **On a PS4 or another
computer:** type its address (for example `192.168.1.20:8080`; on a PS4, press L3 on Garlic LLM's chat screen to
see it) and press **Connect**. Both pick the model the same way: when the server says which model is running (Garlic
LLM does), the model name stays empty so the server uses that one; otherwise the first model the server lists.

**Is it connected?** The bar at the top of every tab has one line per helper. The first is your model server: a
green dot and "Connected to <model> at <address>" (then "ready" or "answering"), or a red dot and what's wrong. It
checks every 15 seconds (it only asks for the model list, so it never sends a question). Each extra server
(section 9e) gets its own line, and so does each console of the instruction oracle (section 9b): green online,
amber answering but something's wrong (wrong key, an older app), red not answering, grey not set up, with how many
calls and instructions it has run, updated live. Click a line to open its tab and check it again at once.

The window fits any size: tabs scroll when the window is too short for them, and text rewraps when it gets
narrower or wider.

Need more control (Google Gemini, a key, the context size, a particular model)? Tick **Show advanced settings**:
pick your program, click **Find models** and pick one, set the context if the hint asks you to, then click
**Test connection** and **Save settings**. For Garlic LLM, **Find models** lists the running model first and
leaves **Model name** empty; keep it empty (see [section 2](#option-a-garlic-llm-on-a-ps4)). The window is dark; `garlic-queue setup --light` opens it in
light colors. If your server needs a key, tick **Advanced settings**, type it in the **Key** box and press **Save key**: it's
kept in a private file outside the garlic-queue folder (only your account can read it) and never shown again. An
environment variable, as shown below, works too and wins over the saved file.

If the window doesn't open: on Linux, Tkinter may be a separate package (`sudo apt install python3-tk` on
Debian and Ubuntu, `sudo dnf install python3-tkinter` on Fedora); on macOS with Python from Homebrew,
`brew install python-tk`. Or use the text-file way below; it does the same.

**The terminal way.** No window needed (a terminal only, or over SSH). With your server's address from step 2:

```bash
garlic-queue key                               # only if your server uses a key: asks for it, nothing shows
garlic-queue connect 192.168.1.50:8080         # leave the address out for LM Studio, Ollama or llama.cpp here
```

`connect` does what the window's Connect button does: finds the server, picks its model, asks one tiny test
question and saves the address in your settings file (it makes the file if there's none). From the unzipped folder
write `sh garlic.sh key` and `sh garlic.sh connect ...` (Windows: `.\garlic.bat key`, `.\garlic.bat connect ...`).

**The text-file way.** Create your settings file:

```bash
garlic-queue init
```

It prints where it wrote the file. Open that file in any text editor (Notepad on Windows or TextEdit on macOS is
fine) and set `base_url` to your server's address from step 2, keeping the quotes, for example:

```toml
base_url = "http://localhost:8080"
```

**If your server needs a key**, the easiest is `garlic-queue key` (above): it saves the key in a private file once.
Or put it in an environment variable. Type it at a hidden prompt so it doesn't end up in your terminal history:

**macOS and Linux** (works in bash and zsh, the usual terminals; lasts until you close the terminal, so start
garlic-queue or its window from that same terminal):

```bash
printf 'API key: '; stty -echo; read -r GARLIC_QUEUE_API_KEY; stty echo; echo; export GARLIC_QUEUE_API_KEY
```

**Windows, PowerShell 7** (lasts until you close the window):

```powershell
$env:GARLIC_QUEUE_API_KEY = Read-Host "API key" -MaskInput
```

On Windows PowerShell 5 (no `-MaskInput`), or to keep the key across restarts and use it when you double-click
`garlic.bat`: press Start, type `environment`, choose **Edit environment variables for your account**, and under
**User variables** add one named `GARLIC_QUEUE_API_KEY` with your key as its value. Then open a new terminal or
window.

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
window counts the seconds and stays usable. **Think harder (slower)** asks a thinking model to think hard about
that question (the same as `--think high`; only servers that honor it change anything). **Answer it later** instead
keeps the question as a job: the Jobs tab shows its answer once a runner has answered it (the Jobs tab's **Start
answering** button, or `garlic-queue run` in a terminal; with the terminal one you can close the window meanwhile).

**From a terminal:**

```bash
garlic-queue ask "In two sentences, what is a hash table?"
```

Other ways to give the question. To ask what's in a text file, put `@` before its name, **inside single quotes**
(PowerShell gives a bare `@` a meaning of its own; the quotes work in every terminal):

```bash
garlic-queue ask '@question.txt'
```

On macOS and Linux you can also send a file in with `<`:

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

Other commands: `garlic-queue wiki ...` (the offline encyclopedia, section 9), `garlic-queue cancel <job id>`
(works while the runner is going; it takes effect after the request in flight), `garlic-queue retry <job id>` (any
finished job: `done`, `failed`, `unsure`, `too large`, `cancelled`), `garlic-queue config` (shows your settings,
never the key), `garlic-queue logs` (section 11), `garlic-queue mcp` (used by agent apps, not typed by hand: see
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
   `wikipedia_en_100_...` file to test). Any language and any edition works, and so do files split into parts.
2. Point garlic-queue at the file: `garlic-queue wiki use "<where the .zim file is>"`
3. Check it: `garlic-queue wiki check`. garlic-queue reads `.zim` files by itself, with nothing to install. Most
   recent files are packed with zstd; if `wiki check` says nothing here can read that, run
   `garlic-queue wiki get-reader` (it puts the optional libzim reader inside garlic-queue's own folder), or use
   Python 3.14 or newer, or install a `zstd` program. The guide explains each.
4. Test it: `garlic-queue wiki get "Moon"`
5. Ask with it: `garlic-queue ask --wiki "your question"` (or `add qa --wiki`, the Ask tab's checkbox, or
   `"wiki": true` from agent apps)

The file is only ever read, never changed, and its location is never shown to the model. The model asks for up to
3 articles at a time, each with what it needs (`WIKI_LOOKUP: Moon | distance; Earth | radius`), and gets the
opening lines plus the matching sections of each. Lookups always fit the model's context window: each excerpt is
cut to the room that's left, so a small model gets shorter excerpts instead of an error. A missing or damaged file
never stops a question: the model is told the encyclopedia is unavailable and answers without it.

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
  the oracle runs on a console, **Find my consoles** searches your own home network (a few seconds) and fills in
  the addresses. Keys are made for you, built into the console programs, never shown, and sent only to a
  machine that answered as an oracle.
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
garlic-queue oracle exec --on ps3 --op fmadds --operands fa=1.5,fc=2,fb=0.25
garlic-queue oracle exec --on x360 --op vrsqrtefp128 --operands vb=3f8000003f8000003f8000003f800000
garlic-queue oracle compare --op 'f*' --cases 500
garlic-queue oracle record --on x360 --op 'v*128' --cases 100 --out vmx128.jsonl
```

`--operands` takes register=value pairs (no spaces and no quotes, so the same line works in PowerShell and cmd)
or JSON. Floats can be decimal numbers; hex bit patterns start with `0x` (vectors are 32 hex digits).
Everything after the command goes to the oracle's own client (its README lists the options); `--on ps3`,
`--on x360` or `--on both` picks the console. Agent apps get the matching tools (`oracle_exec`, `oracle_compare`,
`oracle_sweep`, ...) automatically once a console is set up in it.

**Your model can use the consoles too.** Once a console is set up, the model may run single instructions on it
while it answers, and gets the exact hardware result back instead of guessing how an instruction rounds or treats
NaN, infinity, denormals or saturation:

```bash
garlic-queue ask --consoles "Does fmadds on a PS3 round once or twice? Check 1.5 times 2 plus 0.25."
garlic-queue add qa --consoles --prompt "What does vrefp give for 3.0 on real hardware?"
```

In the window, the Ask tab shows **Let it test instructions on my consoles** once a console is set up. Agent apps
pass `"consoles": true` to `ask_model` or `add_question`. The model asks with one line, such as
`ORACLE_EXEC: fmadds fa=1.5 fc=2 fb=0.25`; garlic-queue checks it against the oracle's instruction table, runs it
through the oracle's client and hands back the result, at most `oracle_rounds` times per question (default 4). A
typo gets the closest instruction names back. Only the result numbers reach the model: never a key or an address.
`--wiki` and `--consoles` work together, and both stay inside the model's context window: room for the model's
next step is always kept, each result is cut to what's left, and if even the instructions for the helpers
wouldn't leave room, the question is asked without them. A 4096-token model still fits two lookups and two
console runs. Agent apps see the `wiki` and `consoles` options (and the `oracle_*` tools) only once they're set
up, so their tool list stays short; restart the agent's garlic-queue server after setting one up.

## 9c. Optional: modules (a calculator, a logic checker, your own)

Small models are bad at arithmetic and at checking logic. garlic-queue comes with two **modules** that do those
exactly, on your computer: a calculator (`CALC: 0.1 + 0.2` gives `3/10`, with hex and bitwise operators for console
work) and a logic checker (`LOGIC: p -> q; p; therefore q` says whether the argument is valid, with a counterexample
if not). Let the model use them while it answers:

```bash
garlic-queue ask --modules "What is 17% of 2340, minus 12?"
garlic-queue add qa --modules --prompt "Is this argument valid: if it rains the road is wet; the road is wet; so it rained?"
garlic-queue modules        # lists your modules, what each adds, and any problem
```

In the window, the Ask tab has **Let it use my modules (calculator, logic...)**. Agent apps get the `calc` and
`logic` tools directly, and can pass `"modules": true` to `ask_model` or `add_question`. Like the wiki and the
consoles, modules stay inside the model's context window.

A module is one Python file. Put your own in your **modules folder** (`garlic-queue modules` names it: the `modules`
folder in the garlic-queue folder, or next to your settings file for an installed copy) and it is picked up by
itself. The folder is private, like your settings. [docs/ADDING-MODULES.md](docs/ADDING-MODULES.md) shows how to
write one, step by step; a module is code that runs with your rights, so only add files you trust.

## 9d. Optional: a program or another MCP server instead of a server

Most people point `base_url` at an LLM server and never need this. If your model isn't a server (a program you run
once per question, a script that calls something else) or it's offered as a tool by another MCP server, set
`backend` in `settings.toml` instead:

```toml
backend = "cmd:python3 my_model.py"           # a program: gets the question on its input, prints the answer
backend = "mcp:my-llm-server --stdio#ask"      # another MCP server's tool: <command to start it>#<tool>
backend = "mcp:my-llm-server --stdio#ask#text" # ... when the tool's argument isn't called "prompt"
backend = "openai:http://192.168.1.50:8080#small-model"   # the same as base_url + model
```

(One `backend` line at a time; on Windows write `py my_model.py`.) What to expect:

- **A program** (`cmd:`) is started for every question. It gets the whole question on its standard input (a
  conversation is written out turn by turn, ending with `[Assistant]`) and its standard output is the answer. Exit
  code 0 means it worked; anything else is an error, with the last few lines it wrote to its error output.
- **An MCP tool** (`mcp:`) works the same way: garlic-queue starts that server, calls the tool once with the
  question and stops it again.
- **Your key** (the variable named by `api_key_env`) is never put on a command line. The program inherits your
  environment, so it can read the key itself; if it ever prints the key, garlic-queue hides it.
- **Sizes:** nobody can be asked how big the model's context window is, so it's `context_tokens` if you set it, else
  `fallback_context_tokens` (4096). `max_reply_tokens`, `temperature` and the thinking settings are up to your
  program. Answers still have `<think>` blocks removed.
- **Safety:** the program runs with your rights, like a module. Only use one you trust. A backend that runs
  garlic-queue that runs another backend stops after three levels instead of going on forever.

`garlic-queue doctor` says where questions go and asks one test question. Messages and logs name only the
program, never its arguments.

## 9e. Optional: two or more servers at once

Got a second computer that can run a model (an old gaming PC, a laptop, a console with Garlic LLM)? garlic-queue
can use both at once: every question goes to whichever server is **free right now**, the queue answers one job per
free server at the same time, and a server that's switched off is skipped until it's back. No server ever gets two
questions at once (unless you say it can).

Keep your first server as it is (`base_url` and the rest) and add one table per extra server to `settings.toml`:

```toml
server_name = "PS4"                  # optional: what the window calls your first server

[servers.laptop]                     # the name: letters, digits, - and _, starting with a letter
base_url = "http://192.168.1.60:8080"
model = "my-model"                   # optional, like the main model setting
api_key_file = "laptop.key"          # or api_key_env = "LAPTOP_KEY"; leave both out if it needs no key
context_tokens = 32768               # optional: else asked from the server
health_path = "/health"              # optional: checked (without the key) before sending anything
slots = 1                            # questions this server works on at once
timeout_seconds = 900                # a slow computer needs longer
retries = 1                          # optional: send it again once after an HTTP 503 or a dropped connection
thermal_path = "/thermal.json"       # optional, laptops: its heat report (the Windows suite serves it under -Lan)
```

How it decides:

1. **Your first server is tried first**, then the others in the order they're written. A question that's too big
   for a server's context window goes to one where it fits.
2. **A busy server is skipped.** If every server is busy, the question waits for one (up to
   `slot_wait_seconds`, 600 by default), then the queue tries again later, without counting a failure.
3. **A server that's off is skipped.** With `health_path` set, garlic-queue asks it first (3 seconds) and remembers
   the answer for a short time (30 seconds when it's on, 60 when it's off). Without it, a refused connection does
   the same. If one server refuses, says the question is too big, or doesn't answer within its `timeout_seconds`
   (a PC busy with its own use), the next one gets it.
4. **A hot laptop is asked last, and a stopped one not at all.** With `thermal_path` set, garlic-queue reads the
   laptop's heat report (with its key, every 15 seconds at most): one that's slowing itself down to stay cool is
   asked after the cooler ones (the least held-back first), and one that has stopped to cool down is skipped, so the
   question goes to another server at once instead of waiting. A laptop that doesn't report its heat is treated as
   cool. A report that has stopped changing for 30 seconds (its `updated` time stays the same) is old news and is
   ignored, so a laptop that stopped once and then lost its suite isn't skipped forever. A laptop whose report says
   `"governor": "off"` or `"state": "unthrottled"` has nothing holding its heat down, so it's asked after every
   guarded server.
5. **Two servers must agree (`cross_check`).** With `cross_check = true`, that server's answer is used only when a
   second server gives the same one: it's asked to end with a line `FINAL: <answer>`, the next free server answers
   the same question, and the two final answers are compared (numbers by value, so 0x10 and 16 agree; words
   without case or punctuation). If they differ, a third server answers, and the answer it shares with one of the
   first two is used. No server decides alone: if all three differ, or the two differ and there's no third, no
   answer is used ("no two agreed"; the queue marks the job failed, since asking again gives the same split; settle
   it with a calculator, a test or a person). If no second server can answer at all, the question waits and is
   tried again later. How often each server's answer was the one used is counted in `crosscheck.json` beside the
   slot files, so you can tell when one can be trusted alone. Small models are fast but get exact math wrong more
   often: set it on them, or on every server for questions with one exact answer. Code drafts and summaries
   aren't worth comparing (two models never write the same words); check those with your compiler and tests.
6. **Separate programs share fairly.** The window, a terminal and an agent app that use the same settings share the
   servers through small lock files in `data/slots` (`slots_dir` moves them; programs that should share servers
   should use the same folder).

Each `[servers.NAME]` table may set `base_url`, `model`, `api_key_env`, `api_key_file`, `timeout_seconds`,
`temperature`, `max_reply_tokens`, `strip_thinking`, `reasoning_effort`, `enable_thinking`, `thinking_tokens`,
`context_tokens`, `fallback_context_tokens`, `chars_per_token`, `safety_margin_tokens`, `max_input_chars`,
`health_path`, `thermal_path`, `slots`, `retries`, `top_p`, `top_k`, `presence_penalty`, `cross_check` and
`enabled`. Everything else (the data folder, the wiki, the consoles) is shared. Extra servers are
always OpenAI-compatible servers; `backend` (section 9d) is for the first one only.

**Servers you haven't set up yet.** Write the table now with `enabled = false`: it needs no `base_url` yet,
`garlic-queue doctor` and the window list it as "not set up yet", and no question is ever sent to it. When the
computer answers, fill in `base_url` and set `enabled = true`.

**Finding them on your network.** `garlic-queue find` (and **Find my consoles** on the Consoles tab) looks for
model servers on your own home network: the 254 addresses around this PC's own, on the usual ports (8080, 1234,
11434, 8000) and your servers' own. A set-up server that isn't answering at its address (a laptop the router gave a
new address, for example) is followed to its new one and the settings file is updated (`--no-save` only shows it).
It's recognized by its own key, which is sent only to machines that answered like a model server, and only then; a
model server that isn't set up yet is listed so you can add it. Keys are never shown. **Pairing a new PC needs no
address either:** write its table with `enabled = false`, its `model` and its `api_key_file` (or `api_key_env`), copy
its key to that file, and run Find: the found server that accepts that key is it, and Find saves its `base_url` and
`enabled = true` (`[OK] Server NAME: its key works on the server at ...`).

**Seeing it work.** `garlic-queue doctor` lists each extra server as on or off (with its model, slots and whether a
key was found, never the key). `garlic-queue ask --server laptop "..."` asks that server only, and every answer says
which server gave it (`[answered by laptop]`). In the window, each server has its own line at the bottom with its
state and how many questions it has answered (and, for a laptop with `thermal_path`, its temperature and whether
it's slowing down to stay cool): ready, answering, cooling (stopped to cool down; questions go to the others), off (switched off, asleep, or a laptop running its
own benchmark, which serves only itself), **not paired** (its table names a key file or variable that isn't there
yet, so it's never asked; it starts once the key is there), or **not set up yet** (`enabled = false`). The Ask tab
says who answered. The counts are kept beside the slot files (`server_use.json`), so every program sharing the
servers adds to the same numbers. Adding a server is only a new `[servers.NAME]` table. The tally adds the server's name to each question's topic.

**What each server is doing: the Models tab.** One panel per server (click its line at the top to get there): its
state, the question it's answering right now (who sent it, how long so far) and its last 8 questions with the start
of each answer (or what went wrong) and how long it took. It shows every program that shares the servers (this
window, the queue, `garlic-queue ask`, scripts and agent apps), because each one notes its requests in the slots
folder (`activity/NAME.json`: the start of each question and answer only, never a key).

**Jobs that run on their own: the Schedules tab.** A job that runs by itself on a schedule (a nightly decompile, a
log reader, a test sweep) can write a small status file, and the Schedules tab shows it: whether it's running,
paused or stopped (and why), what it's working on and on which server, done, passed, failed and left, each group's
progress with an estimate of when it finishes, the pass rate per day and per server, the last failures with their
reasons, how many items are waiting, free disk space, the next run, and the start of its latest summary. **Stop**
puts the job's stop file in its folder and **Start** takes it away; the job itself checks for that file. A big **Test
build now** button asks the job for a test build by putting its request file there; the job runs its own fixed test
in its own sandbox and the panel shows how it went (passed or failed, how long it took, its log). The button is off,
and says why, while the job is stopped or paused, isn't updating, already has a request or a test running, or for a
minute after a press. The window never runs a command, never deletes anything but those two files, and won't touch
a file outside the job's folder or one that is a link. A job that still has to be installed once can name its
install command: until its cron line is there, the panel says **waiting for cron install** and shows the command
with a **Copy install command** button (you run it yourself; the window only checks `crontab -l`). A job can also
name the model servers it uses, and the panel shows what each of them is answering right now, for that job and for
your other programs. Add a job with **Add a status file...** (or `status_files = ["path/to/status.json"]` in the settings). The
file's fields, and a small example a script can write: [docs/JOB-STATUS.md](docs/JOB-STATUS.md).

**Thinking models on a second server.** Some models think before answering, which helps with math and logic and
costs time. `enable_thinking = "on"` or `"off"` sends the model's own switch (`chat_template_kwargs`) with every
request to that server, and `thinking_tokens` adds room for the thinking so it never runs out before the answer.
Log-reading jobs (`log_triage`) ask with thinking off, since they're about reading, not working things
out (unless the job sets its own `reasoning_effort`).
When to use which: [docs/LOCAL-LLMS.md, section 10](docs/LOCAL-LLMS.md#10-thinking-models-should-thinking-be-on).

**Running the second server on a Windows PC.** The [windows-llm-server](windows-llm-server/README.md) folder sets
up a model server on a Windows PC with an NVIDIA graphics card: double-click `SETUP.bat`, then `START.bat`
(`BENCH.bat` once, optionally, to pick the best model for that card). Several such PCs can each be a
`[servers.NAME]` table; they are asked after your first server, in the order of the tables.

## 9f. Optional: checking readable code against recompiled code

If you turn a game's recompiled code (a static recompiler's output, such as ReXGlue's for Xbox 360 games) back into
readable C++, one function at a time, you need to know that each readable version does exactly what the recompiled
one does. `match_check` gives an AI agent that check: it sends the readable C++ for one function, and garlic-queue
compiles it beside the recompiled original and runs both on the same thousands of random inputs. The answer is
**passed**, or the first difference (a register, a byte of memory or a call that came out different), or the first
compiler errors. The agent can fix its code and ask again.

It drives a separate match checker, rexmatch (a Python script for ReXGlue output; garlic-queue doesn't include
it), and works on Linux and macOS (on Windows, run garlic-queue in WSL). Any checker with the same command line works
too: `gen INDEX NAME --candidate FILE -o test.cpp` writes the test unit, `cmd --cxx C --sdk-include DIR --gen-dir DIR
-o PROGRAM test.cpp` prints its compile command, and the program takes `--cases N --seed S --json FILE [--image FILE]`
and writes `matched`, `differed` and `first_failure` to that JSON file. What you need:

1. The checker, and an index of the recompiled code made once with
   `python3 rexmatch.py index <the generated folder> -o index.json`.
2. The recompiler SDK's include folder, and a C++ compiler (`clang++` is what rexmatch is tested with).
3. Optional: the game's in-memory image, so constants the code reads are the real ones instead of random bytes.

Then add to `settings.toml`:

```toml
[match]
match_tool = "/path/to/rexmatch/rexmatch.py"
match_sdk_include = "/path/to/sdk/include"
match_image = ""                 # optional
```

`garlic-queue doctor` says whether `match_check` is offered. Agents see it with `tool_profile` `all` or one that
includes `x360`. An agent calls it with:

- `generated_index`: the index file above;
- `function_name`: the function's name in the index, or its address (`0x82...` or `sub_82...`);
- `candidate_source`: the readable C++, defining exactly one `REX_HOOK_RAW(<function name>)`; lines such as
  `// rexmatch: returns = r3` or `// rexmatch: pointers = r3,r4` tell rexmatch what the scan can't see;
- optionally `cases` (default `match_cases`, 20000) and `seed`.

Each check works in a new folder inside the data folder, deleted afterwards; nothing leaves your computer. A
compile can take a minute or two (the recompiled code's headers are big). On a busy computer, `match_wrap` puts a
command in front of each compile, for example a build queue: `match_wrap = "my-build-queue --"`.

**Safety:** the agent's C++ is compiled and run on your computer with your rights, the same as a module. Only turn
`match_check` on for agents you trust.

## 10. Settings reference

The settings file is TOML (see `garlic_queue/config.example.toml`, with a comment on every setting). It is looked
for in this order: `--config <file>`, the `GARLIC_QUEUE_CONFIG` variable, `garlic-queue.toml` in the folder you run
the command from, then `settings.toml` in the garlic-queue folder (an installed copy: `config.toml` in your user
settings folder, below).

**Everything stays in the garlic-queue folder (portable).** Run from the unzipped folder (with `garlic.bat`,
`garlic.sh`, `py -m garlic_queue` or `python3 -m garlic_queue`, or from an agent app), garlic-queue keeps its
settings (`settings.toml`), its jobs, reports, tally and logs (the `data` folder), your own tabs (`panels`) and the
optional encyclopedia reader (`libs`, from `wiki get-reader`) inside that folder. Move or copy the whole folder,
to another drive, a USB stick or another computer, and it all goes with it. Paths you write in `settings.toml`
without a drive or leading `/` (such as `data_dir = "data"` or `wiki_zim = "wiki/wikipedia.zim"`) count from that
folder, so they move too. (Installed with `pip install .` instead, it uses your user folders:
`~/.config/garlic-queue/` and `~/.local/share/garlic-queue/` on macOS and Linux, `%APPDATA%\garlic-queue\` and
`%LOCALAPPDATA%\garlic-queue\` on Windows. To keep even an installed copy in one folder, set the
`GARLIC_QUEUE_HOME` variable to that folder.) `garlic-queue doctor` says which way it's working.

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
| `enable_thinking` | empty | empty, `on`, `off` (or true, false) | the model's own thinking switch, sent as `chat_template_kwargs`; empty = not sent. A question's own think choice (`--think`, Think harder) flips it |
| `thinking_tokens` | 0 | 0 to 32768 | extra reply tokens for a model that thinks first; not added when thinking is off |
| `api_key_file` | empty | a file | a file holding only the key, used when the `api_key_env` variable isn't set. Keep it out of anything you share |
| `backend` | empty | `cmd:<program>`, `mcp:<server>#<tool>[#<argument>]`, `openai:<address>[#<model>]` | a program or another MCP server's tool instead of the server at `base_url` (section 9d) |
| `server_name` | empty (shown as Model) | up to 24 characters | what the window and answers call your first server |
| `[servers.NAME]` | none | tables (section 9e) | more servers beside the first one; each question goes to a free one |
| `health_path` | empty | empty, or a path starting with `/` | asked (without the key) before a server is used; off servers are skipped |
| `slots` | 1 | 1 to 16 | questions one server works on at once |
| `slot_wait_seconds` | 600 | 0 to 7200 | how long a question waits for a free server before the queue tries again later |
| `retries` | 0 | 0 to 3 | times a question is sent again (5 s apart, or as the server's Retry-After says, at most 30 s) after an HTTP 503 or a connection the server dropped mid-answer; a server that's off isn't retried. Also per server |
| `slots_dir` | the `slots` folder in the data folder | a folder | where the servers' lock files live; programs that share it share the servers |
| `wiki_zim` | off | a `.zim` file (or the `.zimaa` first part of a split one) | offline encyclopedia ([guide](docs/OFFLINE-WIKIPEDIA.md); `garlic-queue wiki use` sets it for you) |
| `wiki_max_chars` | 4000 | 200 to 100000 | the most characters of each article the model gets per lookup |
| `wiki_rounds` | 3 | 0 to 10 | lookups per question |
| `log_level` | empty (info) | empty, `info`, `debug` | how much goes in the logs (section 11, Logs) |
| `oracle_dir` | the bundled `console-oracle` | a folder | the PS3 / Xbox 360 instruction oracle (section 9b) |
| `ps3_url`, `x360_url` | the oracle builder's | `http://<console address>:<port>` | console addresses, private network only (section 9b) |
| `oracle_rounds` | 4 | 0 to 20 | instructions the model may run on the consoles per question (section 9b) |
| `tool_profile` | `all` | `all`, `none`, or any of `xbox`, `x360`, `ps3` separated by commas | which consoles' helper tools an AI agent sees over MCP (`garlic-queue mcp --profile` sets it for one run); fewer tools leave a small model more room |
| `match_tool` | empty (off) | `rexmatch.py` | turns on `match_check` for agents (section 9f) |
| `match_sdk_include` | empty | a folder | the recompiler SDK's include folder (section 9f) |
| `match_image` | empty | a file | optional: the game's in-memory image, so constants are the real ones |
| `match_compiler` | `clang++` | a C++ compiler | compiles each check |
| `match_wrap` | empty | words | put before each compile, such as a build queue's command ending in `--` |
| `match_cases` | 20000 | 100 to 10000000 | random inputs per check |
| `match_timeout_seconds` | 1800 | 30 to 14400 | for the compile, and again for the run |

One rule ties settings together: `max_reply_tokens` plus `safety_margin_tokens` must be smaller than the context
window, or there's no room left for the question. A value outside its range is refused when garlic-queue starts,
with a message naming the setting. **Every limit (settings, command options, job files, and the model's own
limits) is listed in [docs/LIMITS.md](docs/LIMITS.md).**

Environment variables override the file: `GARLIC_QUEUE_BASE_URL`, `GARLIC_QUEUE_MODEL`,
`GARLIC_QUEUE_CONTEXT_TOKENS`, `GARLIC_QUEUE_DATA_DIR`, `GARLIC_QUEUE_TIMEOUT`, `GARLIC_QUEUE_WIKI_ZIM`, `GARLIC_QUEUE_TOOL_PROFILE`,
`GARLIC_QUEUE_BACKEND`.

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
| `garlic-queue: command not found`, or "not recognized" | use the launcher instead: `.\garlic.bat ...` (Windows) or `./garlic.sh ...` (macOS and Linux) in the garlic-queue folder; or activate the environment (step 4) |
| `./garlic.sh: Permission denied` | type `sh garlic.sh ...` instead (the zip lost the "may run" mark) |
| `garlic.bat` flashes and closes | open PowerShell in the folder and type `.\garlic.bat doctor` to read the message |
| `no settings file yet, so garlic-queue is trying ...` | open the window (double-click `garlic.bat`, or `./garlic.sh`) and type the model's address and press **Connect** (or press **Find it on this computer**) |
| the window's **Find it on this computer** says it couldn't find a model program | start LM Studio and switch its server on (Developer tab), or start Ollama, then press it again. A PS4 or another computer: type its address and press **Connect** |
| an agent's `ask_model` says the model is still answering | normal on slow hardware: the answer is kept in the job it names; the agent fetches it with `get_result` |
| `cannot reach ...` | is the server running (for Garlic LLM: is the app open on the console)? Is the address right, including `http://` and the port? For a server on another device: same network, and its firewall allows the port |
| `server refused the key (HTTP 401/403)` | the key variable is missing or wrong; set it again in this terminal (step 5) |
| `HTTP 503 ... (busy, ...)` | the server is answering something else (a PS4 takes one request at a time and keeps up to 8 waiting). Wait and ask again; queued jobs wait and retry by themselves |
| `HTTP 503` mentioning `model_loading` (Garlic LLM) | a model name is set that names the model that isn't running, so the PS4 is restarting the app with it. Empty `model` (section 2, Option A), then wait a minute or two |
| `the server didn't answer within 300 s` | a PS4 reads long questions slowly: set `timeout_seconds = 1800` |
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
- **Your settings and data are private.** In the usual portable copy, they live inside the garlic-queue folder:
  `settings.toml`, the `data` folder (jobs, reports, tally, logs), your own tabs in `panels`, and an encyclopedia
  you keep in `wiki`. An installed copy keeps them in your user folders instead (section 10). They can contain
  your server's address, your prompts and your answers, so if you share or publish a copy of garlic-queue, leave
  them out. The `.gitignore` file keeps them (and a `garlic-queue.toml`) out of git; keep it that way.
- Anything you send goes to the server you configured. Don't send private material to a server you don't control.
- Model output can be wrong while sounding sure. Treat `review` results as drafts and check them; `triage` verdicts
  come from your rules for exactly this reason.
- The offline encyclopedia only reads the `.zim` file, and never tells the model where it is.

## 13. For developers

Run the tests (they start a small fake server on your own computer; no real LLM needed). On Windows, type `py`
instead of `python3`:

```bash
python3 -m unittest discover -s tests
```

Check that everything builds (all Python compiles, the scripts parse, every console C file is part of a console
build, and the shared C compiles with your C compiler for both consoles; the real console builds come from the
Consoles tab):

```bash
python3 tools/check_build.py
```

Layout: `garlic_queue/config.py` (settings), `client.py` (HTTP, context discovery, size guard, key masking),
`tally.py`, `queue.py` (job store, round-robin runner, resume, stop), `tasks/` (one file per task type),
`askloop.py` (the model asking helpers mid-answer), `wiki.py` and `zimfile.py` (the offline encyclopedia and its
built-in `.zim` reader), `cli.py`, `consoles.py`, `consoles_tab.py` and
`console_ask.py` (the console oracle), `localtools.py` and `native/` (the x87, address and VMX128 tools), `matchcheck.py` (`match_check`),
`modules.py` and `builtin_modules/` (the module loader and the calculator and logic modules). `console-oracle/` is
the PS3 + Xbox 360 PowerPC Instruction Oracle (its own README explains it). User guides are in `docs/`. A new task
type is a class with `kind`, `start(spec)`, `step(state, llm)` (one model call per step, so every job stays
resumable) and `report(state)`, registered in `tasks/__init__.py`. New helpers for the model or tools for agents
are easiest as a module ([docs/ADDING-MODULES.md](docs/ADDING-MODULES.md)).

## License

MIT; see [LICENSE](LICENSE). One exception inside `console-oracle/`: the Xbox 360 Makefile text
(`X360_MAKEFILE` in `console-oracle/ps3_oracle_core.py`) is adapted from devkitxenon's example Makefile and stays
under the GPL; see `console-oracle/README.md`, Credits. The console toolchains it downloads (ps3dev/PSL1GHT,
libxenon) and their pinned downloads (tinyexpr, font8x8) have their own licenses. Garlic LLM, llama.cpp, LM Studio, Ollama, Cline, Gemini, REA, Ghidra, Kiwix and libzim are separate projects
with their own licenses; garlic-queue contains none of their code and only talks to them over their public
interfaces. The built-in `.zim` reader (`zimfile.py`) was written from the openZIM file format description; no
code was copied. `vmx128_eval` follows the VMX128 semantics described by the Xenia emulator (xenia-project/xenia, BSD) and
Microsoft's XNAMath intrinsics documentation, checked against the ReXGlue recompiler; it was written from those
descriptions, and no code was copied. The decompiling helper tools (`decomp_ppc.py`, `decomp_formats.py`) were written from public
descriptions and checked against compiler output: the Power ISA, Granlund and Montgomery's division paper, Microsoft's
calling convention and Direct3D format pages, the CRC catalogue and FNV's reference values, and, for XBE, XEX and
kernel facts (keys, header fields, ordinal names), the Xbox Dev Wiki, free60.org, nxdk's export list, Xenia,
Cxbx-Reloaded, pyxbe, the xbe crate and idaxex. Each source is named in a comment where it's used; no code was copied.
The original Xbox kernel table (`garlic_queue/data/xboxkrnl_ordinals.tsv`) lists names and numbers only.
