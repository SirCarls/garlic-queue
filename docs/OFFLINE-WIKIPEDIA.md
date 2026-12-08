# Add an offline Wikipedia, step by step

This guide adds a copy of Wikipedia that lives on your own computer, so the model can look facts up while it
answers, with no internet needed afterward. No experience is needed: follow the steps in order and copy the
commands exactly.

**Before you start:** garlic-queue should already be set up and working (`garlic-queue doctor` says "All set.").
If it isn't, do steps 1 to 6 of the [README](../README.md) first.

> **Commands here are written as `garlic-queue ...`.** If you use the no-install launcher from the README's quick
> start, type `.\garlic.bat ...` (Windows PowerShell) or `./garlic.sh ...` (Linux) instead, in a terminal opened
> in the garlic-queue folder.

**How long it takes:** about 10 minutes of your time, plus however long the download takes (minutes for the small
test file, hours for the big ones).

---

## How it works, in one picture

```
 you ask a question
        │
        ▼
 the model thinks: "I should check the Moon article"
        │   (it replies:  WIKI_LOOKUP: Moon)
        ▼
 garlic-queue opens the Wikipedia file on YOUR computer and reads the start of "Moon"
        │
        ▼
 the model gets that text and writes its answer
```

- The Wikipedia copy is a single file ending in **`.zim`**. The **Kiwix** project makes these files for free.
- garlic-queue **only reads** that file. It never changes it and never goes online to look things up.
- The model can do a few lookups per question (3 by default).
- Only the `ask` command uses it, when you add `--wiki`.

---

## Step 1: Pick which Wikipedia file to download

Kiwix makes several versions. **Start with a small test file** to check that everything works, then get a big one
if you want it. Sizes below are rough, from when this guide was written; the download page shows the real size.

| Version | What's in it | Rough size | Good for |
|---|---|---|---|
| `wikipedia_en_100_...` | the 100 most popular English articles | a few hundred MB | **testing first** |
| `wikipedia_en-simple_all_mini_...` | all of Simple English Wikipedia, introductions only | around 0.5 GB | small computers |
| `wikipedia_en_all_mini_...` | every English article, introduction and fact box only | over 10 GB | **the best choice for most people** |
| `wikipedia_en_all_nopic_...` | every English article in full, no pictures | around 50 GB | the most detail per GB |
| `wikipedia_en_all_maxi_...` | everything, with pictures | over 100 GB | pictures don't help the model; skip this one |

How to read a file name: `wikipedia_en_all_mini_2026-06.zim` means Wikipedia, English (`en`), all articles,
the "mini" version, made in June 2026. Other languages use their own code instead of `en` (`de` German, `fr`
French, `es` Spanish, and so on).

**Which one should I get?** The `mini` version. The model only reads the start of each article anyway (about 4,000
characters by default), so the extra size of the bigger versions mostly goes unused.

**Check you have the space:** on Windows, open **File Explorer → This PC** and look under your drives; on Linux,
open your **Files** app and look at the free space at the bottom or in the sidebar. You need the file's size plus a
little extra.

## Step 2: Download it

1. Open this page in your web browser: <https://download.kiwix.org/zim/wikipedia/>
   (A friendlier page with search and descriptions is <https://library.kiwix.org/>; either works.)
2. Press **Ctrl+F** and type the start of the name you picked, for example `wikipedia_en_100`.
3. There are usually several dates. Click the one with the **newest date** at the end of its name.
4. Your browser downloads it, normally into your **Downloads** folder.
5. **Wait for it to finish.** While it's downloading, the file name ends in `.part` or `.crdownload`; when it's done,
   it ends in `.zim`.
6. **Optional but tidy:** make a folder called `wiki` **inside the garlic-queue folder** and move the file there.
   Then the encyclopedia travels with garlic-queue when you move or copy that folder (it's saved as a path inside
   the folder). Any other folder works too, such as `Documents` on Windows. Don't rename the file.

If a big download stops halfway, most browsers can resume it from their downloads list (Ctrl+J).

## Step 3: Install the piece that reads .zim files

garlic-queue needs one extra Python package, called **libzim**. It comes ready-made for Windows (64-bit Intel or
AMD processors), Linux and macOS, so nothing needs to be compiled.

1. Open a terminal and **go to your garlic-queue folder and activate its environment**, the same way as in the
   README, step 4:

   **Linux:**

   ```bash
   source .venv/bin/activate
   ```

   **Windows (PowerShell):**

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

2. Install libzim:

   ```bash
   python -m pip install libzim
   ```

   It should end with `Successfully installed libzim-...`.

## Step 4: Tell garlic-queue where the file is

Type this, with a space at the end, **but don't press Enter yet**:

```bash
garlic-queue wiki use 
```

Now add the file's location after it. The easiest way:

- **Windows:** in File Explorer, find the `.zim` file, **hold Shift and right-click** it, choose **Copy as path**,
  then click in the PowerShell window and right-click to paste. Or drag the file onto the PowerShell window.
- **Linux:** drag the `.zim` file from your Files app onto the terminal window. Its location appears.

It should look something like one of these, then press **Enter**:

```text
garlic-queue wiki use "C:\Users\you\Documents\wiki\wikipedia_en_all_mini_2026-06.zim"
garlic-queue wiki use '/home/you/wiki/wikipedia_en_all_mini_2026-06.zim'
```

You should see:

```text
[ ok ] opened it: Wikipedia, ... articles
[ ok ] saved in your settings (...)
```

That's it: the location is saved, so you never need to type it again. (If you move the file later, just run
`garlic-queue wiki use` again with the new location.)

## Step 5: Test it (no model needed)

Check that the file works:

```bash
garlic-queue wiki check
```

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

While it works, each lookup shows a line such as `(looking up: Moon)`. The answer comes out as usual, and the tally records how many
lookups it made (for example `[wiki x2]`).

Questions that name a specific thing (a place, a person, an event, a scientific term) benefit most.

## Changing settings (optional)

These are in your settings file (`garlic-queue config` shows where it is):

| Setting | Default | Allowed | What it does |
|---|---|---|---|
| `wiki_max_chars` | 4000 | 200 to 100000 | how much of each article the model gets. Smaller suits a model with a small context window. Each article excerpt counts toward the question budget ([limits](LIMITS.md)) |
| `wiki_rounds` | 3 | 0 to 10 | how many lookups the model may do per question |

## Updating, moving or removing

- **Newer copy:** Kiwix publishes new files every few months. Download the new one, run
  `garlic-queue wiki use` with its location, then delete the old file to get the space back.
- **Moved the file:** run `garlic-queue wiki use` with the new location.
- **Stop using it:** `garlic-queue wiki off`. The file stays where it is; delete it yourself if you want the space.

## If something goes wrong

| What you see | What to do |
|---|---|
| `the libzim package isn't installed` | do step 3; make sure you activated the environment first (the line in your terminal starts with `(.venv)`) |
| `pip` can't find a version of libzim | your Python may be too old or too new, or you're on Windows for ARM. Check `python --version` (3.11 or newer is needed); on a Windows ARM computer, libzim isn't available ready-made |
| `no file at ...` | the location is wrong. Use the drag-and-drop or "Copy as path" tip in step 4, and keep the quotes |
| `isn't a .zim file` | the download hasn't finished (it ends in `.part` or `.crdownload`); wait for it |
| `could not open the .zim file` | the download is incomplete or damaged; download it again |
| `not found` with "Did you mean ..." | use one of the suggested titles |
| `not found` for a popular topic | the small test file has only 100 articles; get a `mini` or `nopic` file |
| `title suggestions not available` | that file only supports exact titles; titles are case-sensitive, like `Moon`, `Albert Einstein` |
| answers are slow or "too large" | lower `wiki_max_chars` (for example to 2000) or `wiki_rounds` |
| the model never looks anything up | that's its choice; ask about something specific, or say "check Wikipedia" in the question |

## Privacy and safety

- After the download, everything happens on your own computer; no lookups go to the internet.
- garlic-queue opens the `.zim` file read-only and writes nothing next to it.
- Only the article text it looks up is sent to your LLM server, the same server your questions already go to.

## Credits

The `.zim` files come from the [Kiwix](https://kiwix.org/) project and Wikipedia's content is by Wikipedia's
contributors under its own license (CC BY-SA). To browse a `.zim` file yourself, like a website, get the free
**Kiwix Reader** app: <https://get.kiwix.org/applications/kiwix-reader/>. garlic-queue reads the files with the
[libzim](https://pypi.org/project/libzim/) package.
