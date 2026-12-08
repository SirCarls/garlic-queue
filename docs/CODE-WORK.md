# Using garlic-queue for decompilation and other code work

This guide shows how to use garlic-queue on code: a game decompilation project, cleaning up decompiled code,
explaining unfamiliar functions, sorting through build and test logs, and other large, repetitive code jobs. It
assumes you've finished the README (garlic-queue is set up and `garlic-queue doctor` says "All set.").

> **Commands here are written as `garlic-queue ...`.** If you use the no-install launcher from the README's quick
> start, type `.\garlic.bat ...` (Windows PowerShell) or `./garlic.sh ...` (Linux) instead, in a terminal opened
> in the garlic-queue folder.

## Contents

1. [The idea: the model drafts, your tools decide](#1-the-idea-the-model-drafts-your-tools-decide)
2. [Words used here](#2-words-used-here)
3. [What it's good at, and what it isn't](#3-what-its-good-at-and-what-it-isnt)
4. [Getting code out of a program, one function at a time](#4-getting-code-out-of-a-program-one-function-at-a-time)
5. [Recipe: explain a function](#5-recipe-explain-a-function)
6. [Recipe: turn decompiled code into readable code](#6-recipe-turn-decompiled-code-into-readable-code)
7. [Recipe: queue a whole folder of functions](#7-recipe-queue-a-whole-folder-of-functions)
8. [Recipe: check every draft with a compiler](#8-recipe-check-every-draft-with-a-compiler)
9. [Recipe: sort build and test logs](#9-recipe-sort-build-and-test-logs)
10. [Recipe: number and math checks](#10-recipe-number-and-math-checks)
11. [Other code jobs](#11-other-code-jobs)
12. [Walkthrough: a decompilation project in Cline and LM Studio](#12-walkthrough-a-decompilation-project-in-cline-and-lm-studio)
13. [Keeping track of how much to trust it](#13-keeping-track-of-how-much-to-trust-it)
14. [Rules worth keeping](#14-rules-worth-keeping)

---

## 1. The idea: the model drafts, your tools decide

A local model is fast, free to run and never gets bored, but it is often confidently wrong. So use it in a
way where a wrong answer costs little:

- **The model writes drafts**: explanations, suggested names, cleaned-up code, summaries.
- **Your tools decide what is true**: the compiler, your tests, a disassembler, a diff, and you.
- **Nothing from the model goes into your project unchecked.**

garlic-queue is built around this. The `review` task makes the model check its own draft several times, and lets
you forbid patterns the final draft must not contain. The `triage` task lets a script, not the model, decide
whether a log is a pass or a fail. The tally records whether each answer turned out right.

## 2. Words used here

- **Decompilation**: turning a finished program (machine code) back into source code a person can read. Tools such
  as Ghidra do it automatically, but their output is hard to read: made-up names like `FUN_00401a2c` and
  `local_18`, odd types, and no comments.
- **Disassembler / decompiler**: the program that does that work, such as [Ghidra](https://ghidra-sre.org/)
  (free), [Rizin](https://rizin.re/) (free), IDA Pro or Hopper. An agent can also drive one through an MCP server
  such as REA ([LOCAL-LLMS.md, section 8](LOCAL-LLMS.md#8-giving-an-agent-tools-mcp-servers-and-rea)).
- **Function**: one named piece of a program. Work one function at a time: it keeps each question small enough for
  the model.
- **Matching** or **equivalence**: a rewritten function behaves exactly like the original. The model can't prove
  this; a compiler and tests can.

## 3. What it's good at, and what it isn't

| Good jobs for a local model | Jobs to keep away from it |
|---|---|
| Explaining what a short function seems to do | Deciding that a rewrite behaves the same (use tests) |
| Suggesting names for functions, variables and fields | Anything needing the whole program at once |
| Tidying one decompiled function into readable code | Long chains of reasoning across many files |
| Writing comments and summaries for code you already have | Exact numbers you haven't checked (see section 10) |
| Summarizing a long build or test log | Security decisions, licenses, legal questions |
| First drafts of small helper functions and scripts | Anything where a wrong answer is expensive and hard to spot |

**Before you start on someone else's program:** only decompile software you own a legal copy of, and check its
license and the law where you live. Many projects keep game data and other copyrighted files out of their source
code and out of what they publish; do the same, and never send files you aren't allowed to share to a cloud model.

## 4. Getting code out of a program, one function at a time

garlic-queue works on text. For decompiled code, that means **one text file per function**. Any decompiler works;
this section uses **Ghidra** because it's free, runs on Windows, macOS and Linux, and can export every function
at once. (An agent can also fetch functions one at a time through an MCP server such as REA, which can drive
Ghidra for you: [LOCAL-LLMS.md, section 8](LOCAL-LLMS.md#8-giving-an-agent-tools-mcp-servers-and-rea).)

### 4.1 Install Ghidra

1. Ghidra needs Java. Install the **64-bit JDK version that Ghidra's install guide names** for your Ghidra
   release (newer releases need newer Java). A free JDK is available from <https://adoptium.net/>.
2. Download Ghidra from its official page, <https://github.com/NationalSecurityAgency/ghidra/releases> (the
   `ghidra_..._PUBLIC_....zip` file), and unzip it to a folder of your choice. There is no installer.
3. Start it: `ghidraRun.bat` on Windows, `./ghidraRun` on Linux and macOS, from that folder. If it complains
   about Java, its message says which version it wants.

Ghidra's own guide: [Getting Started](https://github.com/NationalSecurityAgency/ghidra/blob/master/GhidraDocs/GettingStarted.md).

### 4.2 Load the program

1. **File → New Project**, choose **Non-Shared Project**, pick a folder and a name.
2. **File → Import File**, choose the program (an `.exe`, `.dll`, `.so`, `.elf`, a game's executable, ...). Ghidra
   usually recognizes the format by itself; accept the suggested settings.
3. Double-click the program in the project window to open it. When it asks whether to analyze, choose **Yes** and
   keep the default analyzers. Big programs can take a while; the progress bar is at the bottom right.

### 4.3 One function by hand

Click a function in the **Symbol Tree** (left) or the listing. The **Decompile** window (right) shows its C code.
Select it all, copy it, and paste it into a new text file named after the function, for example
`functions/FUN_00401a2c.c`.

### 4.4 Every function at once, with the export script

garlic-queue comes with a Ghidra script, [`examples/ghidra/ExportFunctionsToFiles.java`](../examples/ghidra/ExportFunctionsToFiles.java),
that saves each function's decompiled C as its own `.c` file. It only writes into the folder you pick; it never
changes your program or project.

**From Ghidra's window:**

1. **Window → Script Manager**.
2. Click the **Manage Script Directories** button (the icon with a list, at the top of the Script Manager), add the
   `examples/ghidra` folder from garlic-queue, and close that dialog.
3. Find **ExportFunctionsToFiles** (category *garlic-queue*), select it, and click **Run** (the green arrow).
4. Pick an empty folder, for example `functions`. The console at the bottom says how many files it wrote.

**Without the window** (handy for scripts and agents). Close Ghidra first (a project can only be open in one
place), then run Ghidra's `analyzeHeadless` from its `support` folder:

Linux / macOS:

```bash
<ghidra folder>/support/analyzeHeadless <project folder> <project name> -process <program name> -noanalysis -scriptPath <garlic-queue folder>/examples/ghidra -postScript ExportFunctionsToFiles.java <output folder> 8000
```

Windows (PowerShell):

```powershell
& "<ghidra folder>\support\analyzeHeadless.bat" <project folder> <project name> -process <program name> -noanalysis -scriptPath <garlic-queue folder>\examples\ghidra -postScript ExportFunctionsToFiles.java <output folder> 8000
```

To start from the program file instead of an existing project, replace `-process <program name> -noanalysis`
with `-import <program file>`; Ghidra then imports and analyzes it first.

The last number, `8000`, is optional: functions whose code is longer than that many characters are not exported
but listed in `too-large.txt`, so every exported file fits a small model's context (see below). Functions Ghidra
couldn't decompile are listed in `failed.txt`.

### 4.5 Keep each file small

With the common 4096-token context, a question can hold roughly 8,000 characters; `garlic-queue doctor` shows your
real number. Pick the export script's size limit to match, split very long functions by hand, or raise the
context (LOCAL-LLMS.md, section 9). garlic-queue checks every request against the context before sending, so a
file that's too big is refused with a clear message instead of failing halfway.

**Keep exported code private.** Decompiled code comes from someone else's program. Keep it in a folder you don't
publish (for example, list it in your project's `.gitignore`), and don't send it to a cloud model unless you're
allowed to.

## 5. Recipe: explain a function

```bash
garlic-queue ask --system "You read decompiled C. Be brief. Say when you are guessing." '@functions/FUN_00401a2c.c'
```

That sends the file as the question. To add your own question in front of it, write both into one file:

**Linux / macOS**:

```bash
{ echo "What does this function do? Suggest a name for it and for each variable."; cat functions/FUN_00401a2c.c; } > question.txt
garlic-queue ask '@question.txt'
```

**Windows PowerShell**:

```powershell
"What does this function do? Suggest a name for it and for each variable." | Set-Content question.txt
Get-Content functions\FUN_00401a2c.c | Add-Content question.txt
garlic-queue ask '@question.txt'
```

Then check the answer against the code yourself, and record it (section 13).

Tips that make the answers better:

- Give context the model can't see: what the program is, what calls this function, what a structure is if you
  know.
- Ask for one thing at a time: "suggest names" and "explain the loop" work better as two questions.
- Ask it to say when it's guessing. Small models guess a lot.

## 6. Recipe: turn decompiled code into readable code

Use a `review` job. The model rewrites the code toward your goal, then checks its own draft against the goal and
against the original, over several passes, until two checks in a row find nothing wrong.

```bash
garlic-queue add review --file functions/FUN_00401a2c.c --goal "Rewrite as readable C. Give variables names that say what they hold. Keep every operation, constant, comparison and the order of side effects exactly the same. Do not add or remove behavior." --forbid "\bundefined[0-9]*\b" --forbid "\blocal_[0-9a-f]+\b" --max-passes 6
```

What each part does:

- `--file`: the code to rewrite.
- Add `--think high` if your model can think (LOCAL-LLMS.md, section 10): reviews are where thinking pays off.
- `--goal`: what "done" means. Say what must **not** change; the model needs to hear it.
- `--forbid`: a pattern (a regular expression) the final draft must not contain. The two above reject Ghidra's
  placeholder types (`undefined4`) and its placeholder names (`local_18`), so a draft that skipped renaming
  can't pass. Add your own, one `--forbid` each. A pattern also matches comments, so `\bundefined\b` would
  reject a comment saying "undefined behavior"; make patterns as narrow as you can.
- `--max-passes`: how many rounds before giving up (1 to 50).

The command prints the job's id. Run the queue and read the result (or, in the window: **Start answering** on the
Jobs tab, then click the job to read it):

```bash
garlic-queue run --once
garlic-queue show <job id>
```

The report has the **final draft** and every review step. A job ends as `done` (the checks passed), `unsure` (it
ran out of passes; read the review steps to see why), or `failed`.

**A `done` review is still only a draft.** The model checked its own work; it did not run it. Section 8 shows how
to check it with a compiler.

## 7. Recipe: queue a whole folder of functions

The queue is for big batches: add a job for each file, start the runner, and come back later. If it stops (the
computer sleeps, the server restarts), run it again and it carries on where it left off.

**Linux / macOS**:

```bash
for f in functions/*.c; do
  garlic-queue add review --track tidy --file "$f" --goal "Rewrite as readable C. Keep behavior exactly the same." --forbid "\bundefined[0-9]*\b"
done
garlic-queue run
```

**Windows PowerShell**:

```powershell
Get-ChildItem functions\*.c | ForEach-Object {
  garlic-queue add review --track tidy --file $_.FullName --goal "Rewrite as readable C. Keep behavior exactly the same." --forbid "\bundefined[0-9]*\b"
}
garlic-queue run
```

Useful while it runs:

- `garlic-queue list` shows each job's status; `garlic-queue list --all` includes finished ones.
- `garlic-queue stop` (in another terminal) stops the runner after the current step.
- `--track NAME` groups jobs. The runner takes turns between tracks, so one big batch doesn't block the rest.
- `--priority N` (from -1000 to 1000) runs important jobs first.
- `garlic-queue retry <job id>` gives an `unsure` or `failed` job another try (a review gets two more passes).

`garlic-queue list` shows each job's file name, so you can tell which job is which function (`--name` sets a
label of your own). To save only the finished draft, with nothing around it, as a file:

```bash
garlic-queue show <job id> --out src/FUN_00401a2c.c
```

`--out` always writes UTF-8, which compilers expect. (Saving with `>` instead can change the encoding; Windows
PowerShell 5 writes UTF-16.) A job that isn't `done` has nothing to save, and the command says so.

## 8. Recipe: check every draft with a compiler

This is where your tools take over. Save the draft as a file, compile it, and let a `triage` job read the
compiler's output. The **exit code** (0 means the compiler was happy) and your patterns decide PASS, WARN or
FAIL; the model only writes the summary.

**Linux / macOS** (with gcc or clang installed):

```bash
gcc -fsyntax-only -Wall drafts/FUN_00401a2c.c > build.log 2>&1
garlic-queue add triage --log build.log --exit-code $? --fail-pattern "error:" --warn-pattern "warning:"
garlic-queue run --once
```

**Windows PowerShell** (with clang installed):

```powershell
clang -fsyntax-only -Wall drafts\FUN_00401a2c.c *> build.log
garlic-queue add triage --log build.log --exit-code $LASTEXITCODE --fail-pattern "error:" --warn-pattern "warning:"
garlic-queue run --once
```

Compiling only shows the draft is valid code. To show it **behaves** the same as the original, you need tests:
run both versions on the same inputs and compare the outputs. Decompilation projects often keep a test harness
for exactly this; whatever yours is, its log can go through `triage` the same way.

## 9. Recipe: sort build and test logs

Long logs from a build, a test run or a game's debug output are a good fit for `triage`:

```bash
garlic-queue add triage --log test-run.log --exit-code 1 --fail-pattern "FAILED" --fail-pattern "Segmentation fault" --warn-pattern "WARNING"
garlic-queue run --once
garlic-queue show <job id>
```

- The **verdict** comes from the exit code and your patterns, never from the model, so it can't be talked into a
  pass.
- The report quotes the lines that matched, with some lines around them, so you can see why.
- Before anything goes to the model, garlic-queue hides things that look like keys, passwords, email addresses,
  web addresses, network addresses and full file paths. Still look at your logs before sending them to a cloud model.
- Logs up to 200 MB are read; the model sees only the parts that matter.

## 10. Recipe: number and math checks

Reverse engineering is full of numbers: addresses, offsets, structure sizes, fixed-point values, bit masks. A
model is handy for "what is this doing" questions, but **it often gets arithmetic wrong**. So:

- Ask it to **show the working**, step by step, then check each step yourself or with a calculator or a short
  script.
- If your model can think before answering, **leave thinking on** for these questions and give it room
  (`max_reply_tokens` 4000 or more). See [LOCAL-LLMS.md, section 10](LOCAL-LLMS.md#10-thinking-models-should-thinking-be-on).
- Better still, ask it to **write a short script** that does the calculation, and run that script yourself:

  ```bash
  garlic-queue ask "Write a short Python script that prints the float value of the 32-bit hex number 0x3F99999A. Code only."
  ```

- Record whether it was right (section 13). After a few dozen checks, the tally tells you how far to trust it.

**Tools that compute instead of guessing.** An agent app connected to garlic-queue (section 12) also gets small
tools for porting console code. They need no model and nothing leaves your PC. The `tool_profile` setting (or
`garlic-queue mcp --profile x360`) lists only the ones for the consoles you work on (`xbox`, `x360`, `ps3`), which
keeps the tool list short for small models:

| Tool | What it does | How far to trust it |
|---|---|---|
| `x87_eval` | Runs one x87 instruction (add, sub, mul, div, sqrt, sin, cos, atan2, round to single, round to integer) on your PC's own FPU under a control word you pick: `0x027F` is what Original Xbox games use (53-bit precision), `0x007F` is 24-bit, `0x037F` is 64-bit, and `0x0E7F` chops (what MSVC's `(int)` casts do). Inputs are loaded at their own width, as a game's code loads them: `0x` and 8 hex digits is a float, 16 a double, 20 an 80-bit value (a decimal number is a double), so a denormal or signaling-NaN input shows in the flags as it would on the console. Answers with the double, the 80-bit register value and the status flags. | Real hardware: the same x87 unit as the Original Xbox's Pentium III. + - * / and sqrt are exact everywhere; sin, cos and atan2 can differ in the last bits between CPU makers and generations, and the answer names your PC's maker. Needs an x86 PC and gcc or clang once, to build its helper. |
| `mem32_to_64` | `addr`: a guest address plus an offset, wrapped to 32 bits, masked (`0x1FFFFFFF` drops the Xbox 360's mirror bits) and added to your host base. `struct`: a C struct's field offsets with 4-byte and 8-byte pointers, and which fields move. | Plain arithmetic, with MSVC's alignment rules (what the Xbox and Xbox 360 compilers use). |
| `vmx128_eval` | A few Xbox 360 VMX128 instructions: `vmsum3fp`, `vmsum4fp`, `vpermwi128`, `vrlimi128`, and packing and unpacking a D3DCOLOR. | A software model of what the Xenia emulator and the ReXGlue recompiler do, not the console. For the console's own bits, use `oracle_exec` with the instruction oracle (README section 9b). |
| `ppc_decode` (x360, ps3) | `rotate`: rlwinm, rlwimi, rlwnm and the rld* family (or their short forms such as `slwi`, `extrwi`) as a mask and a plain C expression, with results for your values. `lis_pair`: an `lis` plus `addi`/`ori`/load pair as the full address, or an address split both ways. `branch`: BO/BI (or an instruction word) as a plain condition, the mnemonic and the target. `bits`: a bit field in IBM or LSB numbering. | Checked against the ReXGlue recompiler's own expressions on all 113,664 rotate cases, a separate model written from the Power ISA, and LLVM's branch names. |
| `compiler_idiom` (all) | `magic_div`: a multiply-high division (x86 `imul`/`mul`, PowerPC `mulhw`/`mulhwu` plus shifts and the sign fix) as `x / d`, with a proof that it's exact for every input, a sampled check and the `%` form; or the other way, the multiplier for a divisor. `jumptable`: a switch table's entries (absolute or relative, 8 to 32 bits, with an index table) as each case's target. | The proof is the Granlund-Montgomery bound, cross-checked by trying every input at small widths; known answers from clang and GCC output for x86, PowerPC and PowerPC 64. |
| `value_decode` (all) | `float`: half, single, double and x87 80-bit values both ways, with the class, exact decimal and nearest bits in the other formats. `packed`: D3DCOLOR and the vertex formats (UBYTE4N, SHORT2N, DEC3N, HALF2 and others). `hash`: CRC-32 variants, FNV-1/1a, djb2, sdbm, Jenkins and Java's hash of a string, and which one gives a value you found. `demangle`: MSVC C++ names (Xbox, Xbox 360, PC); GCC names through `c++filt` if you have it. | Floats checked against Python and every half value; hashes against published check values; the demangler agrees with LLVM's on 431 of 432 names (the other is a hashed name nothing can recover). |
| `xbox_exe` (xbox, x360) | `header`: an Original Xbox `.xbe` (entry point and kernel thunk decoded with the retail, debug or Chihiro key, title, sections, kernel imports) or an Xbox 360 `.xex` header (flags, entry point, base, imports, title ID; nothing decrypted). `xor`: decode raw entry and thunk values. `kernel`: Original Xbox kernel export ordinal to name and back. `addr`: an XBE address to a file offset and back. | Retail and debug keys confirmed in four public sources, Chihiro in one (the answer says so); kernel names confirmed in two for ordinals 1 to 366 and 374 to 378. Reads only the header, read-only. |

With `tool_profile = xbox` only, the PS3 and Xbox 360 are never offered for questions (their PowerPC results aren't x87 results), `on=xbox` in a console request is refused instead of meaning the 360, and `compiler_idiom` defaults to x86 and little-endian; with other profiles a jump table read from bytes says which byte order it assumed.

A quick check that x87_eval really switches precision: `1.0 / 0x3fefffffffffffff` gives `0x3ff0000000000001` with
`0x027F` and `0x3ff0000000000000` with `0x037F` (1.0 / 3.0 is the same under both, so it proves nothing).

## 11. Other code jobs

The same three tasks cover most code work:

| Job | Task to use | Tip |
|---|---|---|
| Add comments to existing code | `review` | Goal: "Add comments only; don't change any code". Then diff the result against the original. |
| Port a function to another language | `review` | Say which language and what must stay exact (integer sizes, rounding, overflow). Test it after. |
| Rename things consistently | `ask`, then your editor | Let the model suggest names; do the renaming with your editor's rename tool. |
| Summarize a file or a pull request | `ask` | Ask for a fixed format, for example "five bullet points". |
| Explain an error message | `ask` | Paste the error and the few lines of code around it. |
| Sort a big test log | `triage` | Add a `--fail-pattern` for each way your tests report failure. |
| Write a first draft of a small tool | `ask` or `review` | Review it like code from a stranger. |

For a ready-made job file of each kind, see the `examples/` folder, and use `garlic-queue add --spec file.json`.

## 12. Walkthrough: a decompilation project in Cline and LM Studio

This puts the pieces together: your decompilation project open in VS Code, the **Cline** agent doing the work,
**LM Studio** running the model on your own computer, and **garlic-queue** taking the routine questions and batch
jobs. Nothing has to leave your computer. Setup for each tool is in [LOCAL-LLMS.md](LOCAL-LLMS.md); this section
is about using them together.

### 12.1 How the pieces fit

| Piece | Its job here |
|---|---|
| Your project folder | the decompiled functions (one per file), your rewrites, the build files and tests |
| Your decompiler (Ghidra, Rizin, ...) | the source of truth about the original program |
| LM Studio | runs the model; both Cline and garlic-queue talk to it at `http://localhost:1234/v1` |
| Cline | the agent: reads and edits files, runs commands, asks you before each step |
| garlic-queue | Cline's helper: explanations, review loops, log triage and overnight batches |
| Compiler and tests | decide whether a rewrite is right |
| REA or another MCP server (optional) | lets Cline ask the decompiler questions itself |

Cline and garlic-queue can share **one** model in LM Studio; LM Studio answers them one after another. If you
have the memory, you can load a second, smaller model just for garlic-queue and put its name in garlic-queue's
`model` setting, so quick questions don't wait behind Cline's long ones.

### 12.2 Set it up once

1. **LM Studio**: load a model with a large context. Agents send long instructions, so give it as much context as
   your memory allows (32768 or more if you can), and start the server (LOCAL-LLMS.md, section 2).
2. **garlic-queue**: point it at the same server, with the same context number:

   ```toml
   base_url = "http://localhost:1234/v1"
   model = "the model id from LM Studio"
   context_tokens = 32768
   ```

   Run `garlic-queue doctor` from VS Code's terminal (**Terminal → New Terminal**) to check it.

   If the model is a thinking model (Qwen3, DeepSeek-R1 and similar), leave thinking on for review loops and math
   checks and raise `max_reply_tokens` to 4000 or more; for quick jobs such as log summaries, turn it off. How, per
   app: LOCAL-LLMS.md, section 10.
3. **Cline**: choose **LM Studio** as the API provider and the same model (LOCAL-LLMS.md, section 7.2).
4. **garlic-queue as a tool**: add it to Cline's MCP servers (LOCAL-LLMS.md, section 8.1), so Cline can hand
   functions to the helper model itself with `ask_model` and `add_review`.
5. **Optional, REA**: add it as an MCP server in Cline (LOCAL-LLMS.md, section 8). Without it, export functions
   from your decompiler into files yourself (section 4 of this guide).
6. **Open your project folder** in VS Code (**File → Open Folder**).
7. **Give Cline the rules.** Make a folder named `.clinerules` in your project, and in it a file named
   `decomp.md` with the text below. Change the folder names and the build command to match your project.

```markdown
# Decompilation project rules

## How this project is laid out
- functions/ : decompiled functions from the decompiler, one per file. Never edit these.
- src/       : our readable rewrites, one per function, same file name.
- Build check: `gcc -fsyntax-only -Wall src/<file>.c` (change this to your project's build or test command)

## How to work
- One function at a time. Read the original in functions/, write the rewrite in src/.
- A rewrite keeps every operation, constant, comparison and side effect of the original. No new behavior.
- Never guess an address, offset, size or constant. Look it up in the decompiler output or ask me.
- After every rewrite, run the build check. A rewrite is not done until it passes.

## The garlic-queue helper (a local model; save your own context for the main work)
- To understand a function: `garlic-queue ask '@functions/<file>.c'` with a short question first in the file.
- To tidy a function: `garlic-queue add review --file functions/<file>.c --goal "Rewrite as readable C; keep behavior exactly the same" --forbid "\bundefined[0-9]*\b"`,
  then `garlic-queue run --once`, then `garlic-queue show <job id>` to read the report. To save the final draft:
  `garlic-queue show <job id> --out src/<file>.c`. Treat it as a draft until the build check passes.
- To read a long build or test log: save it to a file, then
  `garlic-queue add triage --log <file> --exit-code <code> --fail-pattern "error:"`, `garlic-queue run --once`
  and `garlic-queue show <job id>`. The PASS/FAIL verdict comes from the script; trust it over any summary.
- After checking a helper answer, record it: `garlic-queue verdict <call number> right|wrong|partly`.
- If `garlic-queue doctor` shows [FAIL], work without the helper and tell me.
- Never send keys, passwords or files we aren't allowed to share.
```

### 12.3 A working session

Type requests into Cline's chat box, one small task at a time. For example:

1. *"Read functions/FUN_00401a2c.c. Use garlic-queue to get an explanation, check it against the code, and tell
   me what the function does and what you'd name it."*

   Cline runs `garlic-queue ask`, reads the answer, compares it with the code and reports back. Cline asks you
   before running each command; read the command and approve it.
2. *"Write the readable version to src/FUN_00401a2c.c, following the project rules, and run the build check."*

   Cline writes the file, runs the compiler and fixes errors until the check passes. If it gets stuck, it can
   send the compiler log through `garlic-queue add triage`.
3. *"Record a verdict for the garlic-queue answer you used."*
4. Review the change in VS Code's diff view, then keep it or ask for changes.

**For many functions**, don't have Cline do them one by one in chat; that uses a lot of its context. Instead:

1. Ask Cline: *"Queue a garlic-queue review job for every file in functions/ that has no rewrite in src/ yet,
   using the project rules' review command, with --track tidy."*
2. Start `garlic-queue run` in a terminal and leave it running (overnight is fine; it resumes if stopped).
3. Next session, ask Cline: *"List the finished tidy jobs with `garlic-queue list --all`. The last column is the
   file name. For each done job, save its draft with `garlic-queue show <job id> --out src/<file name>`, run the
   build check, and record a verdict. Skip
   unsure or failed ones and list them for me."*

### 12.4 Without Cline: LM Studio's chat window

You don't need an agent for everything. LM Studio has its own chat window: paste one function, ask your question,
and read the answer. This is fine for a quick look. Use garlic-queue when you want what the chat window can't
give you: batches, review loops, a script-decided verdict on logs, and a record of how often the model was right.

### 12.5 When a local model isn't enough

Small local models lose track in long agent sessions. If Cline goes in circles:

- Start a new Cline task for each function, so its context starts fresh.
- Shrink the job: one question, one file.
- Use a bigger local model, or set Cline to a cloud model and keep garlic-queue on LM Studio for the routine
  work. That way the expensive model only does what the local one can't.


## 13. Keeping track of how much to trust it

Every answer has a call number. After you've checked an answer, record the result:

```bash
garlic-queue verdict 12 right
garlic-queue verdict 13 wrong
garlic-queue verdict 14 partly
```

`garlic-queue tally` shows them all. If one kind of question keeps coming back wrong, stop sending that kind, try
a bigger model, or give more context in the question.

## 14. Rules worth keeping

1. **One function, one question, one file.** Small questions get better answers and fit the context.
2. **Say what must not change.** Models "improve" things you didn't ask for.
3. **Compile and test every draft.** A review that passed is still unchecked code.
4. **Let scripts decide pass and fail.** Use `triage` with an exit code and patterns.
5. **Check numbers yourself**, or have the model write a script that you run.
6. **Keep copyrighted data and secrets out.** Don't send what you aren't allowed to share, and never send keys.
7. **Record verdicts.** The tally turns "it seems OK" into a number.
