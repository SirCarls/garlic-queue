# Add your own modules: helpers for the model, tools for agents

A **module** is one Python file that you drop into a folder. It teaches garlic-queue something new, without changing
garlic-queue itself. A module can give:

- **the model a helper** it may use while it answers a question. For example, a small model is bad at arithmetic,
  so it can hand the sum to a calculator and get the exact result back.
- **AI agents a tool** (over MCP, see the README), such as Cline or Claude Desktop calling `calc` directly.
- or both.

Modules are for any task, not only decompiling: arithmetic, logic, dates, units, looking things up in your own
files, and so on. Two come with garlic-queue and are worked examples in this guide:

| Module | File | The model writes | An agent calls |
|---|---|---|---|
| Calculator | `garlic_queue/builtin_modules/calculator.py` | `CALC: 0.1 + 0.2` | `calc` |
| Logic | `garlic_queue/builtin_modules/logic.py` | `LOGIC: p -> q; p; therefore q` | `logic` |

**Before you start:** garlic-queue should already be set up and working (`garlic-queue doctor` says "All set.").
Knowing a little Python (functions and text) helps, but step 2 is copy and paste.

> **Commands here are written as `garlic-queue ...`.** If you use the no-install launcher from the README's quick
> start, type `.\garlic.bat ...` (Windows PowerShell) or `./garlic.sh ...` (Linux) instead, in a terminal opened
> in the garlic-queue folder.

---

## How it works, in one picture

```
 you ask: "What is 17% of 2340, minus 12?"
        │
        ▼
 the model replies with one line:   CALC: 2340 * 17/100 - 12
        │
        ▼
 garlic-queue runs the calculator module on YOUR computer and gives the model:
        CALC_RESULT: 2340 * 17/100 - 12 = 1929/5 (exact) = 385.8
        │
        ▼
 the model writes its answer with that number
```

- The model only gets the helper when you allow it: see [Using modules](#using-modules).
- It may use each helper a few times per question (its **rounds**), then it must answer.
- Results are kept short and are cut to fit the model's context window, so a helper never makes a question too big
  for a small model. [The size rules](#step-3-what-the-model-sees-and-the-size-rules) say how.

---

## Step 1: find your modules folder

Run this. The first line names your folder:

```bash
garlic-queue modules
```

- **Run from the unzipped garlic-queue folder** (or with `GARLIC_QUEUE_HOME` set): it is the `modules` folder
  inside the garlic-queue folder. Make it if it isn't there yet. Like your settings, it is private: it is never
  published with garlic-queue.
- **Installed with pip:** a `modules` folder next to your settings file. On Windows that is
  `%APPDATA%\garlic-queue\modules`; on Linux and macOS `~/.config/garlic-queue/modules` (or
  `$XDG_CONFIG_HOME/garlic-queue/modules`). Make the folder if it isn't there yet.

The two examples come with garlic-queue in every copy, in `garlic_queue/builtin_modules`. Leave that folder as it
is (an update replaces it); put your own files in your modules folder.

How the folder is read:

- Every `.py` file in it is a module. A file whose name starts with `_` is skipped, so `_draft.py` is ignored.
- Modules load in file-name order.
- A file of yours with the same name as one that comes with garlic-queue replaces it. Your own `calculator.py`
  is used instead of the built-in one.
- A module that fails to load, or is shaped wrong, is left out and `garlic-queue modules` says why. It never stops
  garlic-queue.
- garlic-queue notices a changed file by itself: there is nothing to restart, except that some agent apps only read
  the tool list when they connect (reconnect the agent to see a new tool).

---

## Step 2: your first module (copy and paste)

This module counts the days between two dates. The model writes `DAYS: 2024-01-01 to 2024-03-01` and gets back
`DAYS_RESULT: 60 days from 2024-01-01 to 2024-03-01`.

Save this as `days.py` in your modules folder:

```python
"""Days between two dates, for the model: DAYS: 2024-01-01 to 2024-03-01"""
from datetime import date

from garlic_queue.modules import Helper

NAME = "Days between dates"
ABOUT = "Counts the days from one date to another."


def count_days(request):
    first, _, second = request.partition(" to ")
    try:
        start, end = date.fromisoformat(first.strip()), date.fromisoformat(second.strip())
    except ValueError:
        raise ValueError("write two dates as YYYY-MM-DD with 'to' between them") from None
    return f"{(end - start).days} days from {start} to {end}"


def helper(settings):
    return Helper("DAYS", count_days,
                  "`DAYS: <YYYY-MM-DD> to <YYYY-MM-DD>` gives the number of days between two dates")
```

Check it:

```bash
garlic-queue modules
```

It should list `[ ok ] Days between dates (days.py, yours)` with `adds: helper DAYS (up to 3 uses per question)`.
If it says `[FAIL]`, the line under it says what to fix.

Try it with your model:

```bash
garlic-queue ask --modules "How many days are there from 2024-01-01 to 2024-03-01?"
```

What each part does:

- `NAME` and `ABOUT` are what `garlic-queue modules` shows.
- `count_days(request)` does the work. It gets the text after `DAYS:` and returns the result as text.
- For a request it can't do, it raises `ValueError` with plain words. The model then gets
  `DAYS_RESULT: not done: write two dates as YYYY-MM-DD with 'to' between them. Fix the request, or answer without
  it.` and can try again.
- `helper(settings)` gives garlic-queue the helper. `Helper` (from `garlic_queue.modules`) does the rest: it tells
  the model how to ask, finds the request in the model's reply and passes the result back.

---

## Step 3: what the model sees, and the size rules

**How the model asks.** The third argument of `Helper` (its `how`) is the one line the model reads about your
helper, in its system prompt. With your module on, the model sees something like:

```
You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; ...

`DAYS: <YYYY-MM-DD> to <YYYY-MM-DD>` gives the number of days between two dates (at most 3 times).
```

With several helpers on (your modules, the offline wiki, the consoles), each gets one line in a shared list.

- The model asks with one line, `WORD: request`, on a line of its own. The word must be in capitals, as in your
  `how`, so an ordinary answer that starts with "Days: ..." isn't taken for a request. Backticks or bold around
  the line are fine.
- The result goes back as `WORD_RESULT: ...` (the `Helper` adds that part).
- **Rounds:** the model may use your helper `rounds` times per question (3 unless you give another number, at most
  20). Every request counts, refused ones too. When they are used up, the model is told to answer.

**Context size matters.** Many people run small models with 4,096 to 32,768 tokens of context. 4,096 tokens is
only about 14,000 characters, and everything counts: the system prompt, the question, every request and every
result. So:

1. **Keep `how` to one or two short lines.** garlic-queue refuses a helper whose line is over 400 characters
   (`garlic-queue modules` says so). Show the request's form and what comes back; leave out the rest.
2. **Return short results:** a sentence or a few lines, not pages. Round long numbers, list only what was asked.
3. **Know how results are cut.** Before every model call that could lead to another request, garlic-queue checks
   that the conversation plus a reserve fits the budget (the model's context window minus room for its reply). The
   reserve (`RESERVE` in `askloop.py`, about 750 characters) is room for one more request line and a closing
   message, so the loop can always end. Then:
   - each result is cut to the room that is left, and the cut is marked with
     `[cut to fit the model's context window]` (`CUT_NOTE`);
   - while more uses are left, one result gets at most half of the room, so one long result can't leave nothing
     for the next;
   - when under 300 characters would be left, the model isn't given a result at all: it is told to answer now.
   - With no size limit known, a result is still cut at 6,000 characters.
4. **If a result can be long** (a list, a table), ask for the room: `Helper(..., takes_room=True)` calls
   `solve(request, room)`, where `room` is how many characters your result may use (`None` when there is no limit).
   Give back less than that, cut at a whole line, and say what was left out. `logic.py` does this for truth tables
   (look at its `answer` function).

---

## Step 4: a walk through calculator.py

Open `garlic_queue/builtin_modules/calculator.py` next to this guide. Here is what each part does, from top to bottom.

**The docstring** (the text in triple quotes at the top) says what the module is for, what the model writes and
what it gets back. Write one for your modules too: it is the first thing the next person reads.

**The imports** are all from Python's standard library (`ast`, `math`, `operator`, `decimal`, `fractions`), plus
garlic-queue's `Helper`:

```python
from garlic_queue.modules import Helper
```

garlic-queue uses only the standard library, so it installs nothing. Keep modules that way too, or say in `ABOUT`
what they need.

**`NAME` and `ABOUT`** name the module in `garlic-queue modules`. `NAME` is at most 40 characters and `ABOUT` one
line of at most 200.

**The limits** are plain numbers at the top, so they are easy to find and change:

```python
MAX_LENGTH = 300      # characters in one expression
MAX_BITS = 2048       # the biggest number allowed along the way: about 617 decimal digits
MAX_DIGITS = 80       # longer numbers are shortened in results, ...
DECIMALS = 20         # significant digits shown of a decimal that never ends, such as 1/3
```

A module's own options belong here. `settings.toml` only knows garlic-queue's own settings (it ignores others,
with a note), so keep your module's options as constants at the top of its file.

**`HOW`** is the line the model reads. It shows the request's form and lists what works, in about 170 characters.

**`helper(settings)`** gives garlic-queue the helper:

```python
def helper(settings):
    return Helper("CALC", answer, HOW, rounds=4)
```

- `"CALC"` is the word the model writes.
- `answer` is the function that does the work (more on it below).
- `HOW` is the line for the model.
- `rounds=4` allows four uses per question, one more than usual, because sums often come in steps.
- `settings` are garlic-queue's settings (the model, the data folder and so on). The calculator doesn't need them.
  A module that can't work right now (say, a file it needs is missing) returns `None` instead of a helper, and the
  question is answered without it.
- garlic-queue calls `helper(settings)` once per question, so a helper may remember things within one question
  (the offline wiki remembers which articles it already gave).

**`TOOLS`** describes the MCP tool for agents. It has three parts: the tool's `name` (lower case, like `calc`), a
`description` (short: agents send every tool's description to their model with every request, so garlic-queue
refuses one over 1,500 characters as JSON), and an `inputSchema` saying which arguments it takes:

```python
"inputSchema": {"type": "object", "properties": {"expression": {"type": "string"}},
                "required": ["expression"]},
```

**`call(name, args)`** runs the tool. `name` is the tool's name (useful when a module has several tools) and
`args` the agent's arguments as a dict. It returns a dict, which the agent gets as JSON, and raises `ValueError`
with plain words for a bad request: the agent then gets those words as an error it can act on.

**`answer(request)`** is the helper's work. It calls `calculate` and writes the result as one short line, such as
`0.1 + 0.2 = 3/10 (exact) = 0.3`. The `Helper` puts `CALC_RESULT: ` in front. The tool and the helper share
`calculate`, so they always agree.

**`calculate(expression)`** cleans the text (a model may write `×` or end with `=`), checks the length, then reads
the expression with Python's own parser:

```python
tree = ast.parse(text, mode="eval")
```

`ast.parse` only *reads* the expression into a tree of parts (numbers, operators, function calls). It runs
nothing. Errors become plain words: `ZeroDivisionError` becomes "division by zero", and so on.

**`value_of(node, text)`** walks that tree and works out each part. This is the safety check: only numbers, the
names in `CONSTANTS` (`pi`, `e`), the operators in `UNARY` and `BINARY`, and the functions in `FUNCTIONS` are
allowed. Anything else, such as `__import__("os")` or `(1).__class__`, is refused with a message. The calculator
never uses `eval` or `exec`, which would run whatever the request says.

**`literal(node, text)`** turns a written number into an exact `Fraction`. A decimal such as `0.1` is read from
its own digits, because Python's floating-point `0.1` is not exactly one tenth. That is why `0.1 + 0.2` gives
exactly `3/10`.

**`checked(value)` and `power(base, exponent)`** keep every request quick. Every number along the way must fit in
`MAX_BITS` bits, and a power is refused *before* it is worked out when its result could not fit. So `2**10**10`
(a number with about three billion digits) is refused at once instead of filling your memory.

**`UNARY`, `BINARY`, `FUNCTIONS` and `CONSTANTS`** are tables of what is allowed. To add a function, write it and
add one line, for example `"hypot": (2, 2, math.hypot)` (it takes 2 to 2 numbers). Then add its name to `HOW`, so
the model knows about it.

**`written`, `short` and `decimal`** write the result: a fraction with its decimal, a whole number with its hex
form, or "about ..." when floating point was involved (square roots that don't come out even, `log`, `sin`, `pi`).
Very long numbers are shortened to their first and last digits, so they can't fill a small model's context.

`logic.py` is built the same way. It reads formulas with a small parser of its own, and it uses `takes_room=True`
to fit its truth tables into the room it is given.

---

## The exact interface

### What a module file may define

All of these are optional, but a module must add a helper, a tool, or both.

| Name | What it is |
|---|---|
| `NAME` | A short name, at most 40 characters. Default: the file name. |
| `ABOUT` | One line on what it does, at most 200 characters. |
| `helper(settings)` | Returns a helper for the model (use `Helper`), or `None` when it can't work now. |
| `TOOLS` | A list of MCP tool descriptions: dicts with `name`, `description` and `inputSchema`. |
| `call(name, args)` | Runs one of `TOOLS`: returns a dict (sent as JSON), raises `ValueError` for a bad request. Needed when there are `TOOLS`. |
| `check(settings)` | Returns `None` when the module is ready, or a short text saying what is missing (shown by `garlic-queue modules`). A module that isn't ready offers no helper and no tools. |

These names have these meanings in every module file, so don't use them for anything else. (That is why
`logic.py` calls its own checking function `analyze`, not `check`.)

### `Helper(word, solve, how, rounds=3, takes_room=False)`

| Argument | Meaning |
|---|---|
| `word` | The request word: 2 to 16 capital letters, digits or `_`, starting with a letter, such as `CALC`. |
| `solve` | `solve(request)` returns the result as text. Raise `ValueError("plain words")` for a request it can't do. |
| `how` | One or two short lines for the model: the request's form and what comes back. At most 400 characters with the rounds note. |
| `rounds` | Uses per question, 0 to 20. |
| `takes_room` | `True`: `solve(request, room)` also gets the characters its result may use (`None`: no limit). |

### What garlic-queue checks

`garlic-queue modules` reports each of these as a problem, and the module is left out until it is fixed:

- The file loads without an error.
- The helper's word has the right form and isn't taken: not `WIKI_LOOKUP` (the offline wiki), not `ORACLE_EXEC`
  (the console helper), and not the word of a module earlier in name order.
- A tool's name is 2 to 48 lower-case letters, digits or `_`, starting with a letter, and isn't taken: not one of
  garlic-queue's own tools (such as `ask_model`), and not a tool of a module earlier in name order.
- A tool has a `description` and an `inputSchema` with `"type": "object"`, and is at most 1,500 characters as JSON.

When two modules want the same word or tool name, the one whose file name comes first in alphabetical order keeps
it.

### When something goes wrong

- In `solve`: a `ValueError` goes to the model as `WORD_RESULT: not done: <your words>. Fix the request, or answer
  without it.` Any other error is a bug in the module: the model is told the module failed and answers without it,
  and the details go to garlic-queue's log (`garlic-queue logs`).
- In `call`: a `ValueError` goes to the agent as an error with your words. Any other error goes to the agent as
  "the <NAME> module failed (...)", and the details go to the log.
- In `helper` or `check`: `garlic-queue modules` shows the error, and the question is answered without the module.

### Writing a helper without `Helper`

`Helper` covers nearly every case. A helper can also be any object with what `garlic_queue/askloop.py` describes:
`word`, `rounds`, `none_left`, `prompt()`, `describe()`, `find(answer)`, `line(request)`, `label(request)` and
`run(request)` (or `run(request, room)` with `takes_room = True`), and optionally `question`. `garlic_queue/wiki.py`
(`WikiHelper`) is a full example. garlic-queue checks the same rules for such a helper, and a `prompt()` may be at
most 800 characters.

---

## Using modules

A question uses your modules only when you allow it, the same way as the offline wiki and the consoles:

- **The window:** on the Ask tab, tick **Let it use my modules**. The box shows once at least one module offers
  a helper. It applies to **Ask** and to **Answer it later**.
- **The command line:** `garlic-queue ask --modules "your question"`. To list your modules and check them:
  `garlic-queue modules`.
- **The queue:** add `"modules": true` to a question job, for example a file `job.json`:

  ```json
  {
    "kind": "qa",
    "prompt": "A tank holds 2.5 m³. How many liters is that, minus 10%?",
    "modules": true
  }
  ```

  and add it with `garlic-queue add --spec job.json`. The report says how many times each helper was used.
- **AI agents (MCP):** every module's tools are listed for agents automatically, next to garlic-queue's own
  tools. There is nothing to switch on. A module that isn't ready (its `check` says what is missing) isn't listed.
  Agents can also pass `"modules": true` to `ask_model` and `add_question`, so the model answering uses your
  modules' helpers too.

Modules, the offline wiki and the consoles can all be on at once. Each helper keeps its own rounds.

---

## Test your module

**The quick check** is `garlic-queue modules`: it loads every module and shows `[ ok ]`, `[note]` (fine, but not
offered now, for example not set up) or `[FAIL]` with the reason.

**A unit test** checks the answers themselves without any model. Save this as `test_days.py` in the `tests`
folder of your garlic-queue folder (change `MODULES` if your module is elsewhere), and run it from the garlic-queue
folder with `python3 -m unittest discover -s tests -p "test_days.py"`:

```python
import sys
import unittest
from pathlib import Path

GARLIC = Path(__file__).resolve().parent.parent       # the garlic-queue folder
MODULES = GARLIC / "modules"                         # where days.py is
sys.path.insert(0, str(GARLIC))
from garlic_queue import modules  # noqa: E402


class DaysTests(unittest.TestCase):
    def test_days(self):
        days = [m for m in modules.load([MODULES]) if m.file == "days.py"][0]
        self.assertIsNone(days.problem)
        helper = modules.helpers(None, [days])[0]
        request = helper.find("DAYS: 2024-01-01 to 2024-03-01")
        self.assertEqual(helper.run(request), "DAYS_RESULT: 60 days from 2024-01-01 to 2024-03-01")
        self.assertIn("not done", helper.run("2024-01-01"))


if __name__ == "__main__":
    unittest.main()
```

For a module with tools, also call `modules.call_tool("your_tool", {...}, [your_module])` and check the JSON text
it returns.

**A test with a pretend model** runs a whole question through the helper loop, with a function that plays the
model's part. `tests/test_modules.py` in garlic-queue has one (`test_ask_with_a_scripted_model`): its model first
writes `CALC: 0.1 + 0.2`, then answers with the result. Copy it and change the lines.

---

## Safety

- **A module is Python code that runs with your rights.** It can read and change your files and reach the network,
  like any program you run. garlic-queue only makes sure a broken module can't stop it; it does not fence a
  module in. Only add files you wrote or trust, as with the window's own tabs (panels).
- **A module shouldn't reach the network, write files or delete files** unless that is its stated job, and then
  its `ABOUT` should say so.
- **Treat requests as untrusted text.** The model writes them, and a question may come from an agent or a document.
  Read them with a parser and limits, as the calculator does, and never run them with `eval` or `exec`.
- **Results go to the model, and tool results go to agents.** Don't return keys, passwords or private data. If a
  module needs a key, read it from an environment variable and never put it in a result.
- **Keep it quick.** A question waits while your module works. Put limits on sizes and loops, like the
  calculator's `MAX_BITS`.
- **Sharing a module:** your modules folder is private, like your settings, so publishing garlic-queue never
  includes it. To share a module, share its file on purpose.

---

## Ideas for modules

Each of these is one small file, in the shape of `days.py` or `calculator.py`:

- **Unit converter:** `UNITS: 5 miles in km`, `UNITS: 350 F in C`.
- **Date math:** days between dates (step 2), the weekday of a date, a date plus 90 days.
- **Number bases:** `BASE: 255 to binary`, or a value as 8, 16, 32 or 64 bits, signed and unsigned.
- **Regular expression tester:** `REGEX: <pattern> | <text>` gives what matches. Limit the text's length.
- **Dictionary or glossary:** look a word up in a text file of your own terms.
- **Notes search:** find the lines in a folder of your notes that mention a word (read-only).
- **Time zones:** `TIME: 15:00 Tokyo in New York`, with Python's `zoneinfo`.
- **Checksums:** CRC-32 or SHA-256 of a short text, for checking file formats.
- **Statistics:** mean, median and standard deviation of a short list of numbers (Python's `statistics`).
- **A read-only database question:** one SQL `SELECT` against a local SQLite file you name in the module.
