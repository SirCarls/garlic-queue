# Add an offline Wikipedia, step by step

This guide adds a copy of Wikipedia that lives on your own computer, so the model can look facts up while it
answers, with no internet needed afterward. No experience is needed: follow the steps in order and copy the
commands exactly.

**Before you start:** garlic-queue should already be set up and working (`garlic-queue doctor` says "All set.").
If it isn't, follow [START-HERE.md](START-HERE.md) first.

> **Commands here are written as `garlic-queue ...`.** If you use the no-install launcher, type `.\garlic.bat ...`
> (Windows PowerShell) or `./garlic.sh ...` (macOS and Linux) instead, in a terminal opened in the garlic-queue
> folder. For example, `garlic-queue wiki check` becomes `.\garlic.bat wiki check` or `./garlic.sh wiki check`.

**How long it takes:** about 10 minutes of your time, plus however long the download takes (minutes for the small
test file, hours for the big ones).

**What you need to install:** usually nothing. garlic-queue reads Wikipedia files by itself. Step 4 says what to do
in the one case where your computer needs a small extra piece.

---

## How it works, in one picture

```
 you ask a question
        │
        ▼
 the model thinks: "I should check the Moon article"
        │   (it replies:  WIKI_LOOKUP: Moon | distance from Earth)
        ▼
 garlic-queue opens the Wikipedia file on YOUR computer and picks the parts of "Moon" about that
        │
        ▼
 the model gets that text and writes its answer
```

- The Wikipedia copy is a file ending in **`.zim`**. The **Kiwix** project makes these files for free.
- garlic-queue **only reads** that file. It never changes it and never goes online to look things up.
- The model asks with one line: `WIKI_LOOKUP: <article title> | <what it needs>`. It can ask for up to 3 articles
  at once, separated by `;`, for example `WIKI_LOOKUP: Moon | distance; Earth | radius`.
- It gets back the part of each article it asked about: the opening lines (what the thing is) plus the sections
  that match what it needs, cut to fit the model's context window (how much text it can take at once).
- A small typo gets a list of close titles back, so the model can ask again with the right one. An article it
  already got in this question comes back as "already given above" instead of being sent twice.
- If the encyclopedia is in another language, the model is told to ask for titles in that language.
- The model can look things up a few times per question (3 by default).
- It's used only when you ask for it: `ask --wiki`, a queued question's `add qa --wiki`, the window's Ask tab
  (**Let it look things up in my offline encyclopedia**, shown once a file is set), or from an agent app (see
  [Where you can use it](#where-you-can-use-it)).

**Why the parts and not the whole start of the article:** on a small model (4,096 tokens of context), a question
about two facts used to take 3 requests and 9,467 characters of article text, and found neither fact. With the
matching parts, the same question took 2 requests and 1,911 characters, and found both.

---

## Step 1: Pick which Wikipedia file to download

Kiwix makes several versions. **Start with a small test file** to check that everything works, then get a big one
if you want it. Sizes below are rough, from when this guide was written; the download page shows the real size.

| Version | What's in it | Rough size | Good for |
|---|---|---|---|
| `wikipedia_en_100_...` | the 100 most popular English articles | small (well under 1 GB) | **testing first** |
| `wikipedia_en-simple_all_mini_...` | all of Simple English Wikipedia, introductions only | around 0.5 GB | small computers |
| `wikipedia_en_all_mini_...` | every English article, introduction and fact box only | over 10 GB | short on space |
| `wikipedia_en_all_nopic_...` | every English article in full, no pictures | around 50 GB | **the most useful**, if you have the space |
| `wikipedia_en_all_maxi_...` | everything, with pictures | over 100 GB | works, but pictures don't help the model |

How to read a file name: `wikipedia_en_all_nopic_2026-06.zim` means Wikipedia, English (`en`), all articles, the
"nopic" version, made in June 2026. Other languages use their own code instead of `en` (`de` German, `fr` French,
`es` Spanish, and so on). Any language works.

**Which one should I get?** `nopic` if you have the space: the model gets the sections that match its question,
and only `nopic` and `maxi` have the full sections. `mini` if space is short: it has each article's introduction
and fact box, which answers many simple questions.

**Check you have the space:** on Windows, open **File Explorer → This PC** and look under your drives; on macOS,
open **Finder**, select your disk and press Cmd+I; on Linux, open your **Files** app and look at the free space at
the bottom or in the sidebar. You need the file's size plus a little extra.

## Step 2: Download it

1. Open this page in your web browser: <https://download.kiwix.org/zim/wikipedia/>
   (A friendlier page with search and descriptions is <https://library.kiwix.org/>; either works.)
2. Press **Ctrl+F** (Cmd+F on a Mac) and type the start of the name you picked, for example `wikipedia_en_100`.
3. There are usually several dates. Click the one with the **newest date** at the end of its name.
4. Your browser downloads it, normally into your **Downloads** folder.
5. **Wait for it to finish.** While it's downloading, the file name ends in `.part` or `.crdownload`; when it's done,
   it ends in `.zim`.
6. **Optional but tidy:** make a folder called `wiki` **inside the garlic-queue folder** and move the file there.
   Then the encyclopedia travels with garlic-queue when you move or copy that folder (it's saved as a location
   inside the folder). Any other folder works too, and folder names with spaces or non-English letters are fine.
   Don't rename the file.

If a big download stops halfway, most browsers can resume it from their downloads list (Ctrl+J).

**A file in several parts** (names ending in `.zimaa`, `.zimab` and so on): keep all the parts together in one
folder, and in step 3 use the first part, the one ending in `.zimaa`.

## Step 3: Tell garlic-queue where the file is

Type this, with a space at the end, **but don't press Enter yet**:

```bash
garlic-queue wiki use 
```

Now add the file's location after it. The easiest way:

- **Windows:** in File Explorer, find the `.zim` file, **hold Shift and right-click** it, choose **Copy as path**,
  then click in the PowerShell window and right-click to paste. Or drag the file onto the PowerShell window.
- **macOS and Linux:** drag the `.zim` file from Finder or your Files app onto the Terminal window. Its location
  appears.

It should look something like one of these, then press **Enter**:

```text
garlic-queue wiki use "C:\Users\you\Documents\wiki\wikipedia_en_all_nopic_2026-06.zim"
garlic-queue wiki use '/home/you/wiki/wikipedia_en_all_nopic_2026-06.zim'
```

You should see:

```text
[ ok ] opened it: Wikipedia, ... articles, in English
[ ok ] saved in your settings (...)
```

The location is saved, so you never need to type it again. (If you move the file later, run `garlic-queue wiki use`
again with the new location.)

If you also see a line starting with `[note] it can't read articles on this computer yet`, do step 4.

## Step 4: Make sure this computer can read it

```bash
garlic-queue wiki check
```

**If it ends with "Ready."**, skip to step 5.

**If it says the file "uses zstd compression, and nothing on this computer can read it yet":** most recent Kiwix
files are packed with a method called zstd, and this computer needs one small piece to unpack it. Any **one** of
these is enough:

- **Python 3.14 or newer** reads zstd by itself. If you installed Python recently from python.org, you probably
  have it already (`py --version` on Windows, `python3 --version` on macOS and Linux).
- **Let garlic-queue fetch its optional reader, libzim:**

  ```bash
  garlic-queue wiki get-reader
  ```

  It downloads libzim (about 10 MB) into garlic-queue's own folder; nothing else on the computer changes. This
  works even on Linux systems that refuse ordinary `pip install` commands. libzim is also faster than
  garlic-queue's own reader. Ready-made copies exist for Windows on 64-bit Intel or AMD processors, macOS 13 or
  newer, and Linux on 64-bit Intel, AMD or ARM processors.
- **A `zstd` program:** `sudo apt install zstd` (Debian, Ubuntu, Mint), `sudo dnf install zstd` (Fedora), or
  `brew install zstd` (macOS with Homebrew).
- **The `zstandard` Python package**, if you already install Python packages with pip.

Then run `garlic-queue wiki check` again. It ends with "Ready." when everything works. It also says which reader
it uses: `libzim` or garlic-queue's `built-in reader`. Both give the same articles.

## Step 5: Test it (no model needed)

Read the start of an article. With the small test file, pick a popular topic:

```bash
garlic-queue wiki get "Moon"
```

Find article titles when you're not sure of the exact name:

```bash
garlic-queue wiki search "solar"
```

If these show text, the encyclopedia is working.

## Step 6: Ask the model with Wikipedia

Add `--wiki` to a question:

```bash
garlic-queue ask --wiki "How far is the Moon from the Earth, and how was it first measured?"
```

While it works, each lookup shows a line such as `(looking up: Moon | distance from Earth)`. The answer comes out
as usual, and the tally records how many lookups it made (for example `[wiki x2]`).

Questions that name a specific thing (a place, a person, an event, a scientific term) benefit most.

## Where you can use it

- **A terminal:** `garlic-queue ask --wiki "..."`, or `garlic-queue add qa --wiki --prompt "..."` for a question
  you queue.
- **The window:** the Ask tab shows a checkbox, **Let it look things up in my offline encyclopedia**, once a file
  is set.
- **Job files:** a `qa` job with `"wiki": true`.
- **Agent apps** (garlic-queue as an MCP tool, [LOCAL-LLMS.md, section 8.1](LOCAL-LLMS.md#81-add-garlic-queue-as-a-tool-in-cline-or-lm-studio)):
  the `ask_model` and `add_question` tools get a `wiki` option, but only once an encyclopedia is set up. Restart
  the agent app's garlic-queue server after setting one up.

## All the commands

| Command | What it does |
|---|---|
| `garlic-queue wiki use "<file>"` | sets the `.zim` file and saves its location in your settings |
| `garlic-queue wiki check` | checks configured `.zim` archives / `wiki_dirs` and says which reader is used |
| `garlic-queue wiki updates` | lists reachable `.zim` dumps and checks official Kiwix HTTPS mirrors for updates |
| `garlic-queue wiki download <id_or_url> <dest>` | downloads an official Kiwix `.zim` dump safely with free-space & atomic checks |
| `garlic-queue wiki get "Title"` | prints the start of an article (no model involved; `--chars` sets how much) |
| `garlic-queue wiki search words` | lists article titles that match those words (`--limit` sets how many) |
| `garlic-queue wiki off` | stops using the encyclopedia (the file stays where it is) |
| `garlic-queue wiki get-reader` | downloads the optional libzim reader into garlic-queue's own folder |

## Multiple ZIMs, StackOverflow, SMB / Network Shares & All-LLM Sharing

- **Multiple Archives (`wiki_dirs`):** Put Wikipedia, StackOverflow, and StackExchange `.zim` files in any configured `wiki_dirs` folder (or add them via **Connect → Wiki / SMB / Downloads...**). `garlic-queue` merges article search cleanly across all reachable archives without re-sending duplicate passages.
- **SMB / NAS / USB Shares (Read-Only):** Both Windows UNC paths (`\\server\share\Wikipedia_`) and already-open Linux GVFS shares (`smb://server/share/Wikipedia_`) are probed with a strict timeout so sleeping NAS drives never hang the UI. `garlic-queue` never stores SMB credentials or auto-mounts shares.
- **Available to Every LLM (`auto_wiki_all_servers = true`):** Every configured model server (PS4 Garlic-LLM, laptops, and desktops) automatically receives the same compact `WIKI_LOOKUP:` helper when offline ZIMs are available.

## Changing settings (optional)

These are in your settings file (`garlic-queue config` shows where it is):

| Setting | Default | Allowed | What it does |
|---|---|---|---|
| `wiki_max_chars` | 4000 | 200 to 100000 | the most of each article the model gets in one lookup. Smaller suits a model with a small context window. Lookups are also cut to the room left in the context window ([limits](LIMITS.md)) |
| `wiki_rounds` | 3 | 0 to 10 | how many times the model may look things up per question |

## Updating, moving or removing

- **Newer copy:** Kiwix publishes new files every few months. Download the new one, run
  `garlic-queue wiki use` with its location, then delete the old file to get the space back.
- **Moved the file:** run `garlic-queue wiki use` with the new location.
- **Stop using it:** `garlic-queue wiki off`. The file stays where it is; delete it yourself if you want the space.

## If something goes wrong

A missing, moved, damaged or wrong file never stops a question: the model is told the encyclopedia is
"unavailable" and answers without it. It is never told where the file is. `garlic-queue wiki check` says what's
wrong.

| What you see | What to do |
|---|---|
| `no file at ...` | the location is wrong. Use the drag-and-drop or "Copy as path" tip in step 3, and keep the quotes |
| `isn't a .zim file` | the download hasn't finished (it ends in `.part` or `.crdownload`); wait for it |
| `the .zim file isn't at ... any more` | it was moved or deleted; run `garlic-queue wiki use` with its new location |
| `this file uses zstd compression, and nothing on this computer can read it yet` | do step 4 |
| `this Python has no pip` (from `wiki get-reader`) | use another choice from step 4: a `zstd` program is the easiest |
| `libzim couldn't be installed` | that's fine: garlic-queue's own reader still works. Use another choice from step 4 if the file uses zstd |
| `could not open the .zim file`, or a message with "damaged or unfinished download?" | the file is incomplete or damaged; download it again |
| `not found` with "Did you mean ..." | use one of the suggested titles |
| `not found` for a popular topic | the small test file has only 100 articles; get a `mini` or `nopic` file |
| `title search not available (exact titles only)` | that file has no title list for searching. Exact titles still work, such as `Moon` or `Albert Einstein` |
| answers are slow or "too large" | lower `wiki_max_chars` (for example to 2000) or `wiki_rounds` |
| the model never looks anything up | that's its choice; ask about something specific, or say "check Wikipedia" in the question |
| the model says the encyclopedia was "unavailable" | run `garlic-queue wiki check`; it says why |

## Privacy and safety

- After the download, everything happens on your own computer; no lookups go to the internet.
- garlic-queue opens the `.zim` file read-only and writes nothing next to it. Nothing inside the file is ever run.
- Only the article text it looks up is sent to your model server, the same server your questions already go to.
  The file's location on your computer is never sent.

## Credits

The `.zim` files come from the [Kiwix](https://kiwix.org/) project and Wikipedia's content is by Wikipedia's
contributors under its own license (CC BY-SA). To browse a `.zim` file yourself, like a website, get the free
**Kiwix Reader** app: <https://get.kiwix.org/applications/kiwix-reader/>. garlic-queue's own reader was written
from the openZIM file format description (<https://wiki.openzim.org/wiki/ZIM_file_format>). When it's there,
garlic-queue uses the [libzim](https://pypi.org/project/libzim/) package instead.
