# Start here: set up garlic-queue from nothing

garlic-queue is a small, free program that sends your questions to an AI model running on your own hardware, such
as a PS4 or your own computer, and shows you the answers. It can also keep a list of questions and jobs and work
through them by itself while you do something else.

This guide assumes you know nothing about any of it. Do the parts in order. Each step is one thing to do. After
most steps, **You should see** says what happens next, and **If not** says what to do when it doesn't.

**What you need:**

- A computer with Windows, macOS or Linux, and an internet connection while you set up.
- About 30 minutes, plus the time downloads take.
- One place for the model to run: a PS4 (Part 2A) or this computer (Part 2B).

**Words you'll meet:**

- **Model**: the AI. It reads your question and writes an answer.
- **Model server**: a program that keeps a model ready and answers questions sent to it over your home network.
- **Address**: where the model server is on your network, such as `192.168.1.50:8080`. That one is only an
  example; yours will be different. The number after the `:` is called the **port**.
- **Terminal**: a window where you type commands. Windows calls it **PowerShell**. macOS and Linux call it
  **Terminal**.
- **Key**: a password for programs. Some model servers ask for one.

## Contents

1. [Pick where your model runs](#part-1-pick-where-your-model-runs)
2. [2A: Garlic LLM on a PS4](#part-2a-garlic-llm-on-a-ps4) or [2B: LM Studio on this computer](#part-2b-lm-studio-on-this-computer)
3. [Install Python](#part-3-install-python)
4. [Get garlic-queue](#part-4-get-garlic-queue)
5. [Only if your server uses a key](#part-5-only-if-your-server-uses-a-key)
6. [Open the window](#part-6-open-the-window)
7. [7A: Connect to Garlic LLM](#part-7a-connect-to-garlic-llm-on-a-ps4) or [7B: Connect to LM Studio](#part-7b-connect-to-lm-studio)
8. [Ask your first question](#part-8-ask-your-first-question)
9. [Optional extras](#part-9-optional-extras)
10. [If something goes wrong](#if-something-goes-wrong)

---

## Part 1: Pick where your model runs

You need one model server. Pick one:

| | Where the model runs | Pick it if |
|---|---|---|
| **A** | **Garlic LLM** on a PS4, PS4 Slim or PS4 Pro | you have a PS4 that runs GoldHEN. Go to Part 2A. |
| **B** | **LM Studio** on this computer | you want the easiest start. Go to Part 2B. |

**Also works:** llama.cpp and Ollama on a computer, and cloud services such as Google Gemini. This guide doesn't
cover them; [LOCAL-LLMS.md](LOCAL-LLMS.md) does. Set one up with that guide, then come back to Part 3.

**Run your own model on a Windows PC:** got a Windows PC with an NVIDIA graphics card (6 GB or more) that could
answer for this one, or for itself? The [windows-llm-server](../windows-llm-server/README.md) folder that comes
with garlic-queue sets one up with two double-clicks. When it's running, give this computer its key (Part 5) and
connect to its address the way Part 7A does for a PS4.

---

## Part 2A: Garlic LLM on a PS4

Garlic LLM is a free app, made by a different author, that runs a model on the PS4 itself. garlic-queue talks to
it over your home network. These steps follow Garlic LLM's own guide for its version 1.22. Its site,
<https://garlicllm.dev/>, and its README, <https://github.com/leonardo-alegria/garlic-llm#readme>, always have the
newest steps.

**Before you start:** the PS4 must run **GoldHEN**, a tool made by other people that lets a PS4 run homemade
("homebrew") apps. Installing GoldHEN is your own choice and at your own risk, and this guide doesn't explain it.
Its official page is <https://github.com/GoldHEN/GoldHEN>. No GoldHEN? Use Part 2B instead.

1. **Check the PS4's system software version.** On the PS4, open **Settings → System → System Information** and
   look at **System Software**.
   Garlic LLM 1.22 (and our **Custom Multi-Model Garlic-LLM Fork `GRLCCST01`**) runs on 9.00, 9.04, 11.00, 11.52,
   **12.00** (for example via **Vue-After-Free (`CUSA00960`) → GoldHEN**), 12.02, 12.50, 13.50, 13.52, 14.00 and 14.02.
   Other versions haven't been tested yet. For full firmware setup details (including blocking Sony updates on `12.00`
   with DNS `62.210.38.117` and using Rest Mode), see [PS4 GoldHEN & Garlic LLM Complete Setup Guide](PS4%20GoldHEN%20%26%20Garlic%20LLM%20Complete%20Setup%20Guide.md)
   and [PS4-CUSTOM-PKG-AND-ZIM-GUIDE.md](PS4-CUSTOM-PKG-AND-ZIM-GUIDE.md).
2. **Pick a package (Stock `PSAI*` or Custom Fork `GRLCCST01`).** Each package is one file with the app and its model inside:
   - **Stock Garlic LLM 1.22** (USB install via GoldHEN Package Installer):
   - **Custom Multi-Model Garlic-LLM Fork (`GRLCCST01`)** (isolated `/data/garlic_custom/` install alongside stock `PSAI*`;
     adds 3-UI model switching across PS4 TV Settings / Web UI / `garlic-queue`, Voice Killswitch, built-in `x86_64` oracles,
     and LAN console probe): click **Build Custom Garlic-LLM .pkg & Deliver** on the **Consoles → PlayStation 4** tab
     (or run `./garlic-queue.sh ps4-pkg`) for 1-button patching + `.pkg` build + encrypted GLK1 / GoldHEN FTP (`:2121`) delivery.

   | Package | File size | Free space needed on the PS4 | Pick it if |
   |---|---|---|---|
   | **9B** | 6.0 GB | about 6 GB | you're not sure. It's faster. Start here. |
   | **27B** | 6.8 GB | about 7 GB | you want better math and code, and don't mind slower answers |
   | **Both** | 12.1 GB | about 12 GB | you want to switch between the two in Garlic's settings |

   If you copy the file onto the PS4 before installing it, you need twice that free space.
3. **Check the PS4's free space** in **Settings → Storage**.
4. **Download the package** on your computer from <https://garlicllm.dev/download/>.
   **You should see** a file such as `Garlic-LLM-9B-1.22.pkg` in your Downloads folder once it finishes.
5. **Optional: check that the download is whole.** The download page lists a long code (its **SHA-256**) for each
   file, under "File details and SHA-256". Open a terminal in your Downloads folder (Windows: open Downloads, click
   the address bar, type `powershell`, press Enter; macOS and Linux: open Terminal, type `cd ~/Downloads`, press
   Enter). Then type the line for your system, with your file's name:

   ```powershell
   Get-FileHash .\Garlic-LLM-9B-1.22.pkg
   ```

   ```bash
   shasum -a 256 Garlic-LLM-9B-1.22.pkg
   ```

   ```bash
   sha256sum Garlic-LLM-9B-1.22.pkg
   ```

   (The first is for Windows, the second for macOS, the third for Linux.)
   **You should see** the same code as on the download page. Capital or small letters don't matter.
   **If not:** download the file again.
6. **Get a USB drive that uses exFAT.** FAT32 can't hold a file bigger than 4 GB, and the package is bigger than
   that. To check, and to change it if needed:
   - Windows: in File Explorer, right-click the drive and choose **Properties**; look at **File system**. To change
     it, right-click the drive, choose **Format**, pick **exFAT** and press **Start**.
   - macOS: open **Disk Utility**, pick the drive, press **Erase** and pick **ExFAT**.
   - Linux: open the **Disks** app, pick the drive, choose **Format Partition** and pick exFAT.

   **Changing it (formatting) erases everything on the drive.** Copy off anything you want to keep first.
7. **Copy the .pkg file onto the USB drive**, at the top, not inside a folder. Wait for the copy to finish, then
   eject the drive.
8. **Plug the drive into the PS4** and start GoldHEN the way you usually do.
9. **Install the package.** On the PS4, open **Settings → Debug Settings → Game → Package Installer**, pick the
   Garlic LLM file and install it.
   **You should see** the install finish and a new Garlic LLM icon on the home screen.
10. **Open Garlic LLM** from the home screen: **Garlic LLM 9B**, **Garlic LLM 27B**, or **Garlic LLM** for the
    package with both. The first screen loads the model. The package with both asks which one to start.
11. **Turn on its API** (the door garlic-queue knocks on). On the chat screen, press **L3**: push the left stick
    straight down until it clicks.
    **You should see** something like `API · 192.168.1.50:8080` at the top of the screen. Write down the numbers
    and the `:8080`. That is your PS4's address.
    **If it shows `API · :8080` with no numbers:** on the PS4, open **Settings → Network → View Connection
    Status** and write down the **IP Address**. Your PS4's address is that, then `:8080`.
12. **Keep the API on every time.** On the chat screen, press **OPTIONS** to open Garlic's settings. Open **API and
    web chat** and turn on **Turn on when Garlic opens**.
13. **Optional: a key.** On the same page, turn on **Require a key**. Garlic makes a key and shows it. Write it down
    exactly. Without a key, anyone on your home network can use the model while the API is on.

**Keep in mind:**

- The PS4 and your computer must be on the same home network (the same router).
- Garlic LLM must stay open on the PS4 while you use garlic-queue.
- The PS4 answers one question at a time. Up to 8 more wait in line; past that, it says it's busy. Using Garlic's
  own chat on the PS4 also makes questions wait.

Now go to Part 3.

---

## Part 2B: LM Studio on this computer

LM Studio is a free app, made by a different company, that downloads and runs models on your computer. Its
guide: <https://lmstudio.ai/docs>.

1. **Download LM Studio** from <https://lmstudio.ai/> and install it like any other app.
2. **Download a model.** Open LM Studio, use its search (the magnifying glass), type `Gemma 3 4B` and press
   **Download**. LM Studio suggests a version that fits your computer.
   Not sure how big a model your computer can run? [LOCAL-LLMS.md, section 1](LOCAL-LLMS.md#1-which-model-should-i-use)
   has a table.
3. **Load the model.** Pick it from the model list at the top of LM Studio's window. While it loads, LM Studio
   shows its **context length** (how much text it can take at once). Write that number down.
4. **Start the server.** Open the **Developer** tab and switch **Start server** on.
   **You should see** the address `http://localhost:1234`. (`localhost` means "this same computer".)
5. Keep LM Studio open while you use garlic-queue.

---

## Part 3: Install Python

garlic-queue is written in Python, a free programming language. You need **Python 3.11 or newer**. You don't need
to learn Python; you only install it. Follow the part for your system.

### Windows

1. Open <https://www.python.org/downloads/> in your web browser.
2. Press the big yellow **Download** button. It may say "Download Python install manager" or "Download Python 3"
   and a number. Either is fine.
3. Open the file you downloaded.
   - If the first screen has a box saying **Add python.exe to PATH** at the bottom, tick it, then press **Install
     Now**.
   - If it is the **Python install manager**, press **Install** and let it finish.
4. **Open PowerShell:** press the Start button, type `PowerShell` and press Enter.
5. Type this and press Enter:

   ```powershell
   py --version
   ```

   (`py` is the short command Windows uses to start Python.)
   **You should see** `Python 3.` and a number of 11 or more, such as `Python 3.15.2`.
   **If it asks you questions** (whether to install Python, or to change a setting): type `Y` and press Enter to
   install Python; for any other question, just press Enter. Then type `py --version` again.
   **If it says `py` is "not recognized":** type `python --version` instead. If that shows 3.11 or more, you're
   done. If neither works, restart the computer and try again. Still nothing? Run the installer again and make
   sure **Add python.exe to PATH** is ticked.

### macOS

1. Open <https://www.python.org/downloads/> in your web browser and press the big yellow **Download** button.
2. Open the file you downloaded (it ends in `.pkg`) and press **Continue**, **Agree** and **Install** until it
   finishes.
3. **Open Terminal:** press Cmd+Space, type `Terminal` and press Enter.
4. Type this and press Enter:

   ```bash
   python3 --version
   ```

   **You should see** `Python 3.` and a number of 11 or more.
   **If not** (it shows 3.9, or offers to install "command line developer tools"): press **Cancel**, close
   Terminal, open a new Terminal window and try again.

### Linux

1. **Open Terminal** from your applications menu (on many systems, Ctrl+Alt+T also works).
2. Install Python and the part it needs to draw windows (called Tkinter). Type the line for your system and press
   Enter. It asks for your password; nothing shows while you type it, which is normal.
   - Debian, Ubuntu, Linux Mint: `sudo apt install python3 python3-tk`
   - Fedora: `sudo dnf install python3 python3-tkinter`
   - Arch: `sudo pacman -S python tk`
3. Type this and press Enter:

   ```bash
   python3 --version
   ```

   **You should see** `Python 3.` and a number of 11 or more.
   **If it says 3.10 or lower:** your system is too old to have a new enough Python. Update it to a newer release
   (for example Ubuntu 24.04 or Debian 12, which have 3.11 or newer), or see the
   [README, section 3](../README.md#3-install-python).

---

## Part 4: Get garlic-queue

1. Open garlic-queue's page on GitHub (the page where you found this guide).
2. Press **Releases** on the right side, then the newest release. Under **Assets**, press **Source code (zip)**.
   No releases listed? Press the green **Code** button, then **Download ZIP**.
3. **Unzip it.**
   - Windows: open your Downloads folder, right-click the zip file, choose **Extract All**, then press
     **Extract**. Always use the extracted folder, never the zip file itself.
   - macOS: double-click the zip file.
   - Linux: right-click the zip file and choose **Extract Here**.

   **You should see** a folder whose name starts with `garlic-queue`, with `garlic.bat`, `garlic.sh` and
   `README.md` inside.
4. **Move the folder to where you want to keep it**, for example your Documents folder. You can rename it to
   `garlic-queue`. A short location without spaces avoids trouble later.
   Everything garlic-queue saves (its settings, your questions and its answers) stays inside this folder, so you
   can move or copy the folder later and it all goes along.

(If you already use git: `git clone`, followed by the address shown under the green **Code** button.)

---

## Part 5: Only if your server uses a key

**Skip this part** if you didn't turn on **Require a key** in Garlic LLM (or a key in your model server).

**The easy way (any system): save it once.** You do it in the window, after Part 6 has opened it:

1. On the **Connect** tab, tick **Advanced settings**.
2. Type your key in the **Key** box. Dots show instead of the key; that's on purpose.
3. Press **Save key**. **You should see** "Key saved in ...". The box empties at once.
4. Press **Connect** again (Part 7).

Or from a terminal in the garlic-queue folder: `sh garlic.sh key` (Windows: `.\garlic.bat key`), type the key
(nothing shows while you type) and press Enter.

The key goes into a private file outside the garlic-queue folder that only your user account can read, and it's
never shown again. It's never written into `settings.toml`. To change it, save the new one the same way.

**The other way: an environment variable.** A named value your computer hands to the programs you start. The name
garlic-queue looks for is `GARLIC_QUEUE_API_KEY`; when it's set, it wins over the saved key. Skip the rest of this
part if you saved the key above.

### Windows

1. Press the Start button, type `environment` and choose **Edit environment variables for your account**.
2. Under **User variables**, press **New...**.
3. For **Variable name**, type `GARLIC_QUEUE_API_KEY`. For **Variable value**, type your key.
4. Press **OK**, then **OK** again.

It stays set until you delete it there. If garlic-queue's window was already open, close it and open it again
(Part 6).

### macOS and Linux

This lasts only until you close the Terminal window, so do it each time, in the Terminal you open garlic-queue
from.

1. Open Terminal.
2. Go into the garlic-queue folder: type `cd` and a space, drag the garlic-queue folder onto the Terminal window,
   and press Enter.
3. Copy this line, paste it into Terminal (Cmd+V on a Mac, Ctrl+Shift+V on Linux) and press Enter:

   ```bash
   printf 'API key: '; stty -echo; read -r GARLIC_QUEUE_API_KEY; stty echo; echo; export GARLIC_QUEUE_API_KEY
   ```

4. Type your key and press Enter. Nothing shows while you type; that's on purpose.

Now go to Part 6, step 3, in this same Terminal window.

---

## Part 6: Open the window

### Windows

1. Open your garlic-queue folder.
2. Double-click **garlic.bat**. (If Windows hides the end of file names, it's the file called `garlic` whose type
   is "Windows Batch File".)
   **You should see** a black window, and a moment later the garlic-queue window on its **Connect** tab. Leave
   the black window open: closing it closes garlic-queue too.
   **If Windows asks whether to run it:** on "Windows protected your PC", press **More info**, then **Run
   anyway**; on a "Security Warning", press **Run**. (`garlic.bat` is a short text file; you can open it in
   Notepad to read what it does.)
   **If the black window says Python wasn't found:** go back to Part 3.

### macOS and Linux

1. Open Terminal.
2. Go into the garlic-queue folder: type `cd` and a space, drag the garlic-queue folder onto the Terminal window,
   and press Enter. (Already there from Part 5? Skip this step.)
3. Type this and press Enter:

   ```bash
   ./garlic.sh
   ```

   **You should see** the garlic-queue window on its **Connect** tab. Leave Terminal open.
   **If it says "Permission denied":** type `sh garlic.sh` instead.
   **If it says Python 3.11 or newer wasn't found:** go back to Part 3.
   **If it says the window needs Tkinter:** see [If something goes wrong](#if-something-goes-wrong).

---

## Part 7A: Connect to Garlic LLM on a PS4

(Using LM Studio? Skip to Part 7B.)

1. Make sure Garlic LLM is open on the PS4 and its API is on (the top of its screen shows `API ·` and the address).
2. On the **Connect** tab, in the box called **On a PS4 or another computer**, type your PS4's address from
   Part 2A, step 11. For example: `192.168.1.50:8080` (with your own numbers).
3. Press **Connect** and wait. The first answer can take a little while.
   **You should see** "Connected to the server (model ...)" with the name of the model the PS4 is running. A
   moment later the window moves to the **Ask** tab.
   **If not:** read the message, then see [If something goes wrong](#if-something-goes-wrong).
4. Look at the bar at the top of the window (click its first line, **Model**, to check again at once).
   **You should see** a green dot and "Connected to" the model's name, followed by your PS4's address.

garlic-queue leaves the **Model name** setting empty for Garlic LLM, so the PS4 always answers with the model it is
running. If you ever type a model name in the advanced settings, use the one that's running: naming the other one
makes the PS4 switch models, which takes a while and gives a "model_loading" error until it's done.

Now go to Part 8.

---

## Part 7B: Connect to LM Studio

1. Make sure LM Studio is open and its server is on (Part 2B, step 4).
2. On the **Connect** tab, in the box called **On this computer**, press **Find it on this computer**.
   **You should see** "Connected to LM Studio" and the model's name. A moment later the window moves to the **Ask**
   tab.
   **If it says it couldn't find a model program:** in LM Studio, open the **Developer** tab, switch **Start
   server** on, and press the button again.
3. **Tell it the context length** you wrote down in Part 2B, step 3. LM Studio doesn't tell other programs this
   number, so garlic-queue assumes 4096 until you do. Go back to the **Connect** tab, tick **Show advanced
   settings**, type the number in **Context (tokens)** and press **Save settings**. (If you wrote down 4096, you
   can skip this.)
4. Look at the bar at the top of the window (click its first line, **Model**, to check again at once).
   **You should see** a green dot and "Connected to" your model's name, at `localhost:1234`.

---

## Part 8: Ask your first question

1. Open the **Ask** tab.
2. Type a question in the top box, for example: `In two sentences, what is a hash table?`
3. Press **Ask** (or Ctrl+Enter).
4. Wait. The window counts the seconds. A PS4 can take a minute or more, which is normal.
   **You should see** the answer in the lower box, and "Answered in ... seconds" above it.
   **If you see "No answer"** instead: the reason is in the box. See
   [If something goes wrong](#if-something-goes-wrong).

**Prefer one page of plain text?** The window's **Guide** tab (and the file `GUIDE.txt` in the folder) has every
step and command in short numbered lines. You can paste it into your model's chat and ask it for help.

That's it: garlic-queue works. Next time, just open the window again (Part 6). On macOS and Linux, set the key
first (Part 5) if you use one.

A few more things on the Ask tab:

- **Think harder (slower)**: tick it for tricky questions. It only helps with models that can "think" first.
- **Answer it later**: saves the question as a job instead of waiting. Its answer shows on the **Jobs** tab once
  you press **Start answering** there.
- **Copy the answer**: copies the answer so you can paste it elsewhere.
- AI can be wrong while sounding sure. Double-check anything important.

**A check-up for everything:** open a terminal in the garlic-queue folder (Windows: open the folder, click the
address bar, type `powershell`, press Enter; macOS and Linux: Part 6, steps 1 and 2) and type
`.\garlic.bat doctor` (Windows) or `./garlic.sh doctor` (macOS and Linux). It checks every part, says what to fix,
and ends with "All set." when everything works.

---

## Part 9: Optional extras

None of these are needed. Each one has its own guide.

**The queue: hands-off work.** Give the model a list of questions, a text to rewrite and double-check, or a log
file to summarize, then walk away. It works through them one at a time, saves its progress after every answer,
and picks up where it left off after a restart. See the [README, section 8](../README.md#8-the-queue-hands-off-work).

**An offline encyclopedia.** Download a copy of Wikipedia (one file, from Kiwix) and the model can look facts up
in it while it answers, with no internet. Nothing extra to install in most cases. See
[OFFLINE-WIKIPEDIA.md](OFFLINE-WIKIPEDIA.md).

**Real PS3 and Xbox 360 instruction checks.** For people working on PS3 or Xbox 360 decompilation, recompilation
or emulators: the window's **Consoles** tab sets up a small program on your own consoles that runs single
PowerPC instructions and gives back the exact result. It needs a PS3 with webMAN MOD or an Xbox 360 with XeLL,
and Linux to build the console programs (on Windows, WSL 2, which runs Linux inside Windows). See the
[README, section 9b](../README.md#9b-optional-real-ps3-and-xbox-360-instruction-checks).

**Two model servers at once.** Have a PS4 and a PC, or two PCs? garlic-queue can use both: each question goes to
whichever one is free. See the [README, section 9e](../README.md#9e-optional-two-or-more-servers-at-once). To
make a Windows PC into a model server, see [run your own model on a Windows PC](../windows-llm-server/README.md).

**Use it from an AI agent.** AI coding apps such as Cline (in VS Code) and LM Studio can add garlic-queue as a
tool (an "MCP server"). The agent can then hand questions and long, repetitive jobs to your model while it keeps
working. See [LOCAL-LLMS.md, section 8.1](LOCAL-LLMS.md#81-add-garlic-queue-as-a-tool-in-cline-or-lm-studio).

---

## If something goes wrong

Messages can appear in the box at the bottom of the **Connect** tab, in the bar at the top of the window, or in the
answer box of the **Ask** tab.

| What you see | What to do |
|---|---|
| "Nothing answered at ...", "nothing answers at ...", "could not reach the server" | The model server isn't running, or the address is wrong. **PS4:** is Garlic LLM open, and does the top of its screen show `API ·`? If not, press L3 on its chat screen. Is the address right, with `:8080` at the end? Are the PS4 and the computer on the same home network? **LM Studio:** in its **Developer** tab, is **Start server** on? |
| "The server wants a key", or "... wants a key, and GARLIC_QUEUE_API_KEY isn't set where this window was opened" | Do Part 5's easy way (Save key on the Connect tab), then press Connect again. If you used the environment variable instead: close the window and open it again; on macOS and Linux, from the same Terminal where you typed the key. |
| "refused the key", "HTTP 401" or "HTTP 403" | The key is missing or wrong. Check it in Garlic LLM (**OPTIONS → API and web chat**), do Part 5 again with the right key, and open the window again. |
| "HTTP 503" with "busy" | The model is answering something else. Wait a minute and ask again, or press **Answer it later**: the queue waits and tries again by itself. A PS4 takes one question at a time, keeps up to 8 waiting, and makes questions wait while someone uses Garlic's own chat. |
| "HTTP 503" with "model_loading", or the PS4 restarts Garlic LLM by itself | A model name is saved, and it names the other model of the package with both. On the **Connect** tab, tick **Show advanced settings**, delete what's in **Model name**, then press **Save settings**. Give the PS4 one or two minutes to restart the app. |
| `API · :8080` on the PS4, with no numbers | Find the address in the PS4's **Settings → Network → View Connection Status** (Part 2A, step 11). |
| "didn't answer within 300 s" | A PS4 reads long questions slowly. Open `settings.toml` in the garlic-queue folder with a text editor (Notepad, TextEdit or your usual one), change `timeout_seconds = 300` to `timeout_seconds = 1800`, save it, and open the window again. |
| "I couldn't find a model program on this computer" | In LM Studio's **Developer** tab, switch **Start server** on, then press **Find it on this computer** again. |
| `py` is "not recognized", or "garlic-queue needs Python 3.11 or newer, and none was found" | Do Part 3. On Windows, restart the computer after installing. On macOS, open a new Terminal window. |
| The window doesn't open, and the message says it needs Tkinter | Linux: `sudo apt install python3-tk` (Debian, Ubuntu, Mint) or `sudo dnf install python3-tkinter` (Fedora). macOS with Python from Homebrew: `brew install python-tk`. The Python from python.org already has it. |
| `garlic.bat` flashes and closes | Open PowerShell in the garlic-queue folder (click the folder's address bar, type `powershell`, press Enter) and type `.\garlic.bat doctor` to read the message. |
| "Permission denied" for `./garlic.sh` | Type `sh garlic.sh` instead. |
| Anything else | Run the check-up from Part 8 (`.\garlic.bat doctor` or `./garlic.sh doctor`). It names the problem. The [README, section 11](../README.md#11-troubleshooting) has more. |
