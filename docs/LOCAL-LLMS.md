# Using garlic-queue with LM Studio, Ollama, Cline, Gemini and other models

garlic-queue works with any program that offers an **OpenAI-compatible chat API**. Most model apps can do this,
including LM Studio, Ollama, llama.cpp and vLLM. So can cloud services such as Google's Gemini API. This guide
starts from nothing and covers each one, step by step.

You only need **one** of these. If you're unsure, start with **LM Studio**: it's free, it has a normal window with
buttons, and it runs on Windows, macOS and Linux. Starting from nothing, or using **Garlic LLM on a PS4**? Follow
[START-HERE.md](START-HERE.md) instead: it covers both, step by step.

> **Commands here are written as `garlic-queue ...`.** If you use the no-install launcher from the README's quick
> start, type `.\garlic.bat ...` (Windows PowerShell) or `./garlic.sh ...` (macOS and Linux) instead, in a
> terminal opened in the garlic-queue folder.

The same three settings are filled in every time, in the settings file that `garlic-queue init` makes (README
step 5):

| Setting | What it is | Example |
|---|---|---|
| `base_url` | the address of the model's API | `http://localhost:1234/v1` |
| `model` | which model to use; some servers need it, some ignore it | `google/gemma-3-4b` |
| `context_tokens` | how much text the model can take at once | `8192` |

Every setting is already in that file: **change the existing line**, don't add a second copy (garlic-queue
stops with a clear message if a setting appears twice). After any change, run `garlic-queue doctor`.

Prefer clicking to editing? `garlic-queue setup` (or double-clicking `garlic.bat`, or `./garlic.sh`) opens a window
whose **Connect** tab does it all with one button: **Find it on this computer** looks for LM Studio, Ollama or
llama.cpp, picks the model, asks a test question and saves the settings; for a PS4 or another computer, type its
address and press **Connect** (README step 5). It tells you in plain words what works and what doesn't. The three
settings themselves are under **Show advanced settings**. For Garlic LLM, use those advanced settings and leave
`model` empty ([START-HERE.md, Part 7A](START-HERE.md#part-7a-connect-to-garlic-llm-on-a-ps4)): **Connect** saves
the first model the server lists, and on Garlic's package with both models, naming the one that isn't running
makes the PS4 switch to it.

## Contents

1. [Which model should I use?](#1-which-model-should-i-use)
2. [LM Studio (easiest)](#2-lm-studio-easiest)
3. [Ollama](#3-ollama)
4. [llama.cpp, vLLM and other servers](#4-llamacpp-vllm-and-other-servers)
5. [Google Gemini (cloud)](#5-google-gemini-cloud)
6. [Other cloud services](#6-other-cloud-services)
7. [Cline: an AI coding agent in VS Code](#7-cline-an-ai-coding-agent-in-vs-code)
8. [Giving an agent tools: MCP servers and REA](#8-giving-an-agent-tools-mcp-servers-and-rea)
9. [Getting the context size right](#9-getting-the-context-size-right)
10. [Thinking models: should thinking be on?](#10-thinking-models-should-thinking-be-on)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. Which model should I use?

A model has to fit in your computer's memory. On a graphics card it uses video memory (VRAM); otherwise it uses
normal memory (RAM), which works but is slower. As a rough guide for the common "Q4" download size:

| Your graphics card memory (or RAM) | Try a model of about | Examples |
|---|---|---|
| no graphics card, 8 GB RAM | 1 to 4 billion parameters ("1B" to "4B") | Gemma 3 1B or 4B |
| 6 to 8 GB | 4B to 8B | Gemma 3 4B |
| 12 to 16 GB | 12B to 14B | Gemma 3 12B |
| 24 GB or more | 27B to 32B | Gemma 3 27B |

Gemma is Google's free, open model family. Its download sizes are listed on
[Ollama's Gemma 3 page](https://ollama.com/library/gemma3), for example 3.4 GB for 4B and 17 GB for 27B. Newer
families come out often, and any chat model works with garlic-queue. Bigger models answer better but slower.

**A word on replacing a big cloud model** (such as Claude) with a local one: a small local model is good at short
questions, first drafts, summaries, and checking a log or a file against a list. It is much weaker at long,
many-step work, and it makes more mistakes with more confidence. That's why garlic-queue has a review loop (it
checks drafts more than once), a triage task where the script decides the verdict and not the model, and a tally
so you can see how often the model was right (`garlic-queue verdict` and `garlic-queue tally`). Use the local model
for the easy, repetitive work, and check what matters.

---

## 2. LM Studio (easiest)

LM Studio is a free desktop app that downloads and runs models. Official docs: <https://lmstudio.ai/docs>.

### 2.1 Install it and get a model

1. Download LM Studio from <https://lmstudio.ai/> and install it like any other app.
2. Open it. Use its search (the magnifying glass) to find a model, for example **Gemma 3 4B**, and click
   **Download**. LM Studio suggests a version that fits your computer.
3. Load the model. When you load it, you can set its **context length**. Write that number down for step 2.4.

### 2.2 Start the server

1. Open the **Developer** tab.
2. Switch **Start server** on. LM Studio shows the address, normally `http://localhost:1234`.

Or, from a terminal, if you have LM Studio's `lms` command:

```bash
lms server start
```

([LM Studio server docs](https://lmstudio.ai/docs/developer/core/server))

### 2.3 Find the model's name

In a terminal (on Windows use PowerShell, and type `curl.exe` instead of `curl`):

```bash
curl http://localhost:1234/v1/models
```

Each `"id"` in the answer is a model name you can use, something like `"google/gemma-3-4b"`. You can also copy it from
the Developer tab.

### 2.4 Tell garlic-queue

In your garlic-queue settings file:

```toml
base_url = "http://localhost:1234/v1"
model = "google/gemma-3-4b"      # use the id you found in step 2.3
context_tokens = 8192            # the context length you chose in step 2.1
```

Then:

```bash
garlic-queue doctor
```

### 2.5 Optional LM Studio settings

All of these are in the Developer tab's server settings
([docs](https://lmstudio.ai/docs/developer/core/server/settings)):

- **Just in Time Model Loading**: LM Studio loads the named model by itself when a question arrives. Handy, but the
  first question then waits while the model loads. If it runs out of time, raise `timeout_seconds`.
- **Require Authentication**: makes LM Studio ask for a key. Put the key in the `GARLIC_QUEUE_API_KEY` environment
  variable (README step 5), never in the settings file.
- **Serve on Local Network**: lets other computers in your home use this server. Only turn it on if you need it,
  and then also turn on Require Authentication. On the other computer, use this computer's network address
  instead of `localhost`.
- **Thinking**: for models LM Studio knows can "think" (Qwen3, DeepSeek-R1 and similar), it shows a thinking switch
  for that model. Whether to leave it on is in [section 10](#10-thinking-models-should-thinking-be-on).

---

## 3. Ollama

Ollama runs models from a terminal and in the background. Docs: <https://docs.ollama.com/>.

1. Install it from <https://ollama.com/download>.
2. Download a model, for example Gemma 3 4B:

   ```bash
   ollama pull gemma3:4b
   ```

   `ollama list` shows what you have. The name in its first column is the model name.
3. Ollama starts its server by itself after installing. Its OpenAI-compatible address is
   `http://localhost:11434/v1` ([docs](https://docs.ollama.com/api/openai-compatibility)).
4. In your garlic-queue settings file:

   ```toml
   base_url = "http://localhost:11434/v1"
   model = "gemma3:4b"           # Ollama needs the model name
   context_tokens = 4096         # see below
   ```

   No key is needed.
5. Run `garlic-queue doctor`.

**Ollama's context size is small by default.** It depends on your graphics card memory: 4096 tokens below 24 GB
([Ollama's context length docs](https://github.com/ollama/ollama/blob/main/docs/context-length.mdx)). Ollama
quietly drops what doesn't fit, so garlic-queue must know the real number. To give the model more room, start
Ollama with a bigger context, then put the same number in `context_tokens`:

- **Ollama app**: raise the context length slider in its settings.
- **Linux or macOS terminal**:

  ```bash
  OLLAMA_CONTEXT_LENGTH=16384 ollama serve
  ```

- **Windows**: quit Ollama from the tray, add a user environment variable `OLLAMA_CONTEXT_LENGTH` with the value
  `16384` (Settings → System → About → Advanced system settings → Environment Variables), and start Ollama again.

More context needs more memory. If the model becomes very slow, go back to a smaller number.

---

## 4. llama.cpp, vLLM and other servers

- **llama.cpp's `llama-server`**: use `base_url = "http://localhost:8080"`. It reports its context size, so you can
  leave `context_tokens = 0`. Docs: <https://github.com/ggml-org/llama.cpp/tree/master/tools/server>.
- **vLLM**: use `base_url = "http://localhost:8000/v1"` and the model name you served. It also reports its context
  size.
- **Anything else** that says "OpenAI-compatible": use the address it gives you. You can write it with or without
  `/v1` at the end; garlic-queue adds `/v1` only when the address doesn't already name an API version. If you're
  given a full address ending in `/chat/completions`, that works too.

---

## 5. Google Gemini (cloud)

Gemini runs on Google's computers, not yours. **Everything you send goes to Google.** On the free tier, Google's
pricing page says your content may be used to improve its products; on the paid tier it says it isn't
([Gemini API pricing](https://aistudio.google.com/docs/pricing)). Don't send private files, logs with
personal information, or anything you aren't allowed to share. (The log triage task removes keys, emails,
addresses and paths before sending, but check your logs yourself too.)

1. Get an API key at <https://aistudio.google.com/apikey> (you sign in with a Google account).
2. Put the key in an environment variable with the hidden prompt from README step 5. Gemini's key is a secret like
   a password: never put it in the settings file, a job file, or a message. You can keep Google's usual variable
   name by telling garlic-queue which one to read:

   ```toml
   api_key_env = "GEMINI_API_KEY"
   ```

   and then, on Linux:

   ```bash
   read -rs -p "Gemini API key: " GEMINI_API_KEY && export GEMINI_API_KEY && echo
   ```

   or in PowerShell 7:

   ```powershell
   $env:GEMINI_API_KEY = Read-Host "Gemini API key" -MaskInput
   ```

3. In your garlic-queue settings file:

   ```toml
   base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
   model = "gemini-4-hydrogen"         # the name in Google's examples in December 2026
   context_tokens = 100000
   timeout_seconds = 120
   ```

   Model names change often. Copy a current one from Google's
   [OpenAI compatibility page](https://aistudio.google.com/docs/openai) or its
   [pricing page](https://aistudio.google.com/docs/pricing), which also says which models have a free tier. Gemini models take far more than
   100000 tokens, but a smaller limit keeps each question (and its cost) reasonable. Raise it if you need to; the
   allowed range is in [LIMITS.md](LIMITS.md).
4. Run `garlic-queue doctor`.

The free tier has rate limits. When the queue gets HTTP 429 ("too many requests") it waits and tries again by
itself; to hit the limit less often, raise `pause_seconds` in the `[queue]` section so jobs wait longer between
calls.

---

## 6. Other cloud services

Most cloud model services offer an OpenAI-compatible address. Settings follow the same pattern as Gemini: their
address in `base_url`, their model name in `model`, the key in an environment variable named by `api_key_env`, and
a `context_tokens` you're happy to pay for. Look for "OpenAI compatibility" or "OpenAI SDK" in the service's docs.
The same privacy warning applies: what you send leaves your computer.

---

## 7. Cline: an AI coding agent in VS Code

[Cline](https://docs.cline.bot/) is a free AI coding agent inside VS Code. It reads and edits files and runs
terminal commands, each with your approval. There are two separate ways to use it with this project, and you can
use both.

### 7.1 Install Cline

1. Install VS Code from <https://code.visualstudio.com/>.
2. In VS Code open **Extensions** (Ctrl+Shift+X; Cmd+Shift+X on a Mac), search for **Cline** and click
   **Install** ([install guide](https://docs.cline.bot/getting-started/installing-cline)).
3. Click the Cline icon in the left bar to open it.

### 7.2 Way 1: run Cline on a local model instead of a cloud model

Here your local model is Cline's brain, so nothing leaves your computer.

1. Start LM Studio's server (section 2) or Ollama (section 3).
2. In Cline's settings, set **API Provider** to **LM Studio** or **Ollama**, and pick your model from the list. If
   your server isn't in the list, choose **OpenAI Compatible** and fill in **Base URL** (for example
   `http://localhost:1234/v1`), **Model**, and an **API Key** (any text, such as `local`, if your server doesn't
   need one) ([Cline's local model guide](https://docs.cline.bot/running-models-locally/overview)).
3. Agents send very long instructions, so give the model a big context: Ollama recommends at least 64000 tokens for
   coding tools ([source](https://github.com/ollama/ollama/blob/main/docs/context-length.mdx)). That needs a
   bigger graphics card. Cline's docs also suggest turning on **Use Compact Prompt** for local models.

Expect less than from a large cloud model: keep each task small and clear, and review every change Cline proposes.

### 7.3 Way 2: let an agent hand small questions to garlic-queue

Here the agent (Cline on any model, including Claude, or another agent such as Claude Code) keeps doing the main
work, but sends routine questions to your local model through garlic-queue, and checks the answer. This saves your
cloud usage and keeps a tally of how often the local model was right. It's how this tool was first used.

**The easy way: add garlic-queue to Cline as a tool** (an MCP server; section 8.1 has the steps). Cline then sees
tools named `ask_model`, `add_review`, `get_result` and so on, and uses them like any other tool. Nothing else needs
to be running: garlic-queue works through its queue by itself while Cline is open.

**The other way: commands in the terminal.** Cline reads project rules from a `.clinerules/` folder in your project
([Cline rules](https://docs.cline.bot/customization/cline-rules)). Make that folder and put a file called
`garlic-queue.md` in it, with this text (change it to suit you):

```markdown
# Local model helper (garlic-queue)

A local model is available through the `garlic-queue` command. Use it for routine work so the main model's
usage is saved:

- Short factual or math questions: `garlic-queue ask "question"`. Long input: write it to a file and use
  `garlic-queue ask '@file.txt'`.
- A draft that needs checking: `garlic-queue add review --file path --goal "..."`, then `garlic-queue run --once`
  (it stops when the queue is empty) and read the result with `garlic-queue show <job>`.
- A long log: `garlic-queue add triage --log path --exit-code N`. The script decides pass or fail; the model only
  writes the summary.

Rules:
- Always check the local model's answer before using it. Then record it:
  `garlic-queue verdict <call number> right` (or `wrong` or `partly`).
- Never send secrets, keys, passwords or personal information to it.
- If `garlic-queue doctor` shows a [FAIL], do the work yourself and say the helper is down.
```

Other agents read their rules from other files: Claude Code reads `CLAUDE.md`, and many agents read `AGENTS.md`.
The same text works there. Cline asks before running each command unless you allow it to run them on its own.

If you added garlic-queue as a tool (section 8.1), a shorter rule file is enough:

```markdown
# Helper model (garlic-queue tools)

Hand routine work to the garlic-queue tools to save the main model's effort:
- ask_model: short questions (explain this function, is this math right). Wait for the answer; if it says the
  model is still answering, fetch the answer later with get_result and the job id it gives.
- add_review: tidy or port one function; add_log_triage: summarize a long log. Collect results later with
  list_jobs and get_result, and keep working meanwhile.
- The helper's answers are drafts: check them before using them.
- Never send secrets, keys, passwords or personal information.
- If a garlic-queue tool reports a problem, do the work yourself and say the helper is down.
```

---

## 8. Giving an agent tools: MCP servers and REA

### What an MCP server is

A model on its own can only read text and write text. It can't open a file, search a program or run anything.
**MCP** (the [Model Context Protocol](https://modelcontextprotocol.io/)) is an open standard that gives an AI app
**tools**. An **MCP server** is a small program that offers some tools, for example "read this file" or "search
this database". The AI app (the **MCP client**) shows the model the list of tools. When the model asks to use one,
the app runs it and hands the result back to the model.

Cline, Claude Code, Claude Desktop and recent versions of LM Studio can all act as MCP clients. You add a server
in the app's MCP settings; each app's docs show how ([Cline](https://docs.cline.bot/),
[LM Studio](https://lmstudio.ai/docs)). Many free servers are listed at
<https://github.com/modelcontextprotocol/servers>.

**garlic-queue is an MCP server too** (`garlic-queue mcp`): it gives an agent tools to ask your helper model
questions and to queue longer jobs for it. Section 8.1 shows how to add it.

### 8.1 Add garlic-queue as a tool in Cline or LM Studio

What you get: the agent's own model (in Cline: any model, cloud or local; in LM Studio: the model you loaded on
your PC) does the main work, and hands questions and long, repetitive jobs to your **helper model**, the server in
your garlic-queue settings (for example a PS4 running Garlic LLM, or a second model). The tools:

| Tool | What it does |
|---|---|
| `ask_model` | asks one question and waits for the answer; past about 50 seconds it returns a job id instead, and the answer is kept for `get_result` |
| `add_question`, `add_review`, `add_log_triage` | queue a job (the same jobs as `garlic-queue add`) and return its id |
| `list_jobs` | shows the jobs and their status |
| `get_result` | gives a finished job's answer, final draft or report |
| `oracle_status`, `oracle_selftest`, `oracle_exec`, `oracle_compare`, `oracle_sweep` | only when the PS3 / Xbox 360 instruction oracle is set up (README section 9b): run instructions on the real consoles and get the exact result bits |

While the agent app has garlic-queue open, garlic-queue also works through the queue in the background. (If a
`garlic-queue run` is already going, it leaves the queue to that one.)

**First** set garlic-queue up and check it (README steps 1 to 6: the window's **Connect** tab, then `doctor` says "All set.").
**Then** add one entry to the app's MCP settings file. Change the folder to where you unzipped garlic-queue.

**Windows:**

```json
{
  "mcpServers": {
    "garlic-queue": {
      "command": "py",
      "args": ["-3", "-m", "garlic_queue", "mcp"],
      "env": { "PYTHONPATH": "C:\\path\\to\\garlic-queue" }
    }
  }
}
```

(In this file every `\` in a Windows folder name is written twice, as shown. If `py` isn't found, use
`"command": "python"` and leave out `"-3"`.)

**macOS and Linux:**

```json
{
  "mcpServers": {
    "garlic-queue": {
      "command": "/path/to/garlic-queue/garlic.sh",
      "args": ["mcp"]
    }
  }
}
```

If the file already has an `"mcpServers"` section with other servers in it, add only the `"garlic-queue": { ... }`
part inside it, with a comma after the server before it.

**Where the file is:**

- **Cline**: click the **MCP Servers** icon at the top of Cline's panel, then **Configure** → **Configure MCP
  Servers**. That opens `cline_mcp_settings.json` ([Cline's MCP docs](https://docs.cline.bot/mcp/mcp-overview)).
  Cline asks before each tool use; you can allow chosen tools to run without asking. A slow helper (a PS4) is
  fine: when an answer takes longer than about 50 seconds, `ask_model` returns a job id before Cline gives up, and the
  answer is kept for `get_result`. Every request garlic-queue receives gets a reply, and it keeps answering pings
  while the model works.
- **LM Studio** (version 0.3.17 or newer): in the chat view, open the **Program** tab in the right-hand sidebar,
  then **Install** → **Edit mcp.json** ([LM Studio's MCP docs](https://lmstudio.ai/docs/app/mcp)). Load a model
  that supports tool use; LM Studio asks before each tool call.

**If your helper server needs a key:** the agent app starts garlic-queue, so the key's environment variable must
be set where the app can see it. On Windows, set `GARLIC_QUEUE_API_KEY` as a user environment variable (README
step 5) and restart the app. On Linux, set the key in a terminal (README step 5) and start the app from that same
terminal (`code` for VS Code, `lm-studio` or the AppImage's name for LM Studio). **Never put the key itself in
the MCP settings file.**

**Check it:** in Cline's MCP Servers panel, garlic-queue should show a green dot and its six tools. Then ask the
agent: "Use the ask_model tool to ask: what is 17 times 23?". If it fails, the panel (Cline) or the Program tab
(LM Studio) shows garlic-queue's message; `garlic-queue doctor` in a terminal says what to fix.

### What REA is

**REA** ("Reverse Engineer Anything", <https://github.com/morluto/rea>, MIT license) is one such MCP server, for
**reverse engineering**: working out how a program works when you only have the finished program, not its source
code. It gives an agent tools to open a program file, list its functions, show their machine code or a readable
C-like version ("decompiled" code), find text inside it, and follow which function calls which. It doesn't do
this alone: for native programs it drives a separate disassembler that you install yourself, such as Ghidra,
Hopper or IDA Pro, or the free command-line tools objdump and Rizin. Its README has the install steps.

A typical split of work:

- **REA** answers facts about the program: "which functions call this one?", "show me this function".
- **The agent's main model** decides what to look at next and checks the conclusions.
- **garlic-queue** takes the routine follow-up questions, such as "explain what this short piece of decompiled
  code does", or a review loop that tidies a long draft.

### Before you add any MCP server

- **An MCP server runs on your computer with your permissions.** Only add servers you trust, from their official
  page, and read what each tool does.
- **Keep the approval prompts on.** Cline and the other clients ask before each tool use; that's your chance to
  say no.
- **Reverse engineer only programs you're allowed to.** Software licenses and the law in your country may limit
  it.
- **Small local models are weaker at using tools.** They pick the wrong tool or the wrong inputs more often than
  big cloud models. Start with one server and small tasks.
- **garlic-queue's tools only talk to the model server in your settings and read files you name** (for
  `add_review` and `add_log_triage`). They never run commands. Its answers are a model's drafts: the agent should
  check them.

---

## 9. Getting the context size right

The "context" is how much text the model can take at once: your question, any file you send, and its answer.
garlic-queue checks every question against it **before** sending, so nothing is cut off without warning.

- llama.cpp and vLLM report it, so leave `context_tokens = 0`.
- LM Studio, Ollama and cloud services don't report it here, so garlic-queue assumes `fallback_context_tokens`
  (4096). Set `context_tokens` to the number you chose in LM Studio, `OLLAMA_CONTEXT_LENGTH` for Ollama, or the
  limit you want for a cloud service.
- If you set it higher than the server really has, the server may drop part of your question without saying so.
  If you set it lower, garlic-queue refuses big questions it could have sent. When unsure, set it a little low.
- `garlic-queue doctor` shows the number in use and where it came from.

Allowed values for every setting: [LIMITS.md](LIMITS.md).

---

## 10. Thinking models: should thinking be on?

### What "thinking" is

Some models write out their reasoning before they answer. They are called thinking or reasoning models: Qwen3 and
newer, DeepSeek-R1, gpt-oss, Magistral, and Gemini 2.5 and newer, among others. The server sends the reasoning either inside
the answer, wrapped in `<think>` ... `</think>`, or in a separate field (`reasoning_content`) next to it. Thinking makes answers better on hard questions, but it is
slow, and it uses up reply tokens: a model can think for thousands of tokens before it writes one word of answer.

### What garlic-queue does about it

- `strip_thinking = true` (the default) removes the thinking part, so reports, drafts and `ask` answers contain only
  the answer. Leave it on. Turn it off only if you want to read the reasoning.
- Reasoning in a separate `reasoning_content` field is never read: garlic-queue uses only the answer field, so
  nothing to set. On most servers that thinking still counts against `max_reply_tokens` (Garlic LLM is an
  exception: there it has its own limit, see the table below).
- If a reply hits the `max_reply_tokens` limit, garlic-queue never saves it as a finished answer. Out of tokens while
  still thinking: `the model used all N reply tokens before answering`. Out of tokens partway through the answer:
  `the answer was cut off`. Either way the job is tried again later, and the fix is more reply tokens or less
  thinking (below).
- `reasoning_effort` (empty by default) asks the server how hard to think: `none`, `minimal`, `low`, `medium` or
  `high`. Empty means garlic-queue doesn't send it at all, and the server's own setting decides. Not every server
  honors it; the table below says which do. Some servers think only when the field is sent, and then treat every
  value except `none` as "on": if thinking seems to change nothing, check one reply's token count (below).

### Should it be on? A rule of thumb

| Job | Thinking | Why |
|---|---|---|
| `review` loops, checking math or logic, explaining tricky code, finding a bug | **On** | this is where it earns its time |
| Summarizing logs (`triage`), quick questions, renaming, writing comments, the `doctor` and Connect-tab test | **Off** | the answer is simple; thinking only makes it slow and can eat the whole reply budget |
| Not sure | On, with room | correct but slow beats fast but wrong |

When thinking is on, give it room:

- Raise `max_reply_tokens` to at least 4000 (8000 for hard reviews). On most servers thinking counts against it.
- The context window must hold the question **and** that many reply tokens, so raise the model's context length in
  the app and `context_tokens` to match ([section 9](#9-getting-the-context-size-right)). garlic-queue refuses a
  setting where the reply alone would fill the window.
- Raise `timeout_seconds` on slow hardware: a long think on a small computer can take minutes.

You can mix both. `--think` sets thinking for one job, whatever the settings file says:

```bash
garlic-queue add review --file f.c --goal "..." --think high     # a hard job: think
garlic-queue add triage --log build.log --think none              # a quick job: don't
garlic-queue ask "What does this error mean?" --think none
```

It sends `reasoning_effort`, so it works on the servers the table below marks for that. If a job is cut off,
garlic-queue says so instead of saving a broken answer.

### How to switch it in each app

| App | Turn thinking off | Notes |
|---|---|---|
| LM Studio | the model's thinking switch (shown only for models it recognizes as thinking models) | Its Developer settings can also send the reasoning in a separate field (`reasoning_content`); garlic-queue reads only the answer, so that is fine either way. Switching thinking off through the API is not reliable in LM Studio, so use the switch in the app. |
| Ollama | `reasoning_effort = "none"` in garlic-queue; or `ollama run <model> --think=false` when you chat by hand | Ollama's OpenAI-compatible address (the one garlic-queue uses) honors `reasoning_effort` ([docs](https://docs.ollama.com/api/openai-compatibility), [thinking](https://docs.ollama.com/capabilities/thinking)). |
| llama.cpp (`llama-server`) | start it with `--reasoning-budget 0`, or set `reasoning_effort = "none"` | Behavior depends on the model's chat template and the llama.cpp version; check one answer by hand after changing it. |
| Gemini | `reasoning_effort = "none"` works only on the Flash models | Pro and Gemini 3 models always think; `low`, `medium` and `high` set how much ([docs](https://ai.google.dev/gemini-api/docs/openai)). |
| Garlic LLM (PS4) | off by default; the console's think switch (R3 or touchpad) | A request can also choose for itself: end the last message with `/think` or `/no_think`. Thinking comes back in `reasoning_content`, so garlic-queue never sees it. Here `max_tokens` counts the answer only; thinking has its own limit (512, 1024 or 4096 tokens, set in the console's Conversation settings), but it still fills the context window, so set `safety_margin_tokens` at least as high as that limit. Leave `context_tokens = 0`: garlic-queue reads the real size from the PS4. A PS4 reads long questions slowly (about 8 minutes for 30,000 tokens on a base model), so set `timeout_seconds = 1800` for big jobs. garlic-queue starts every review request with the same code, so the PS4 reads it once per draft instead of three times; using the PS4's own chat while a queue runs throws that away. Its API description (`http://<console address>:8080/openapi.json`) also lists `reasoning_effort`: `none` or `minimal` means no thinking, any other value means thinking; with none of these sent, the console's switch decides. `max_tokens` can be at most 16384 there, so keep `max_reply_tokens` at or below that ([README](https://github.com/leonardo-alegria/garlic-llm), [site](https://garlicllm.dev/)). |
| Others (vLLM, cloud services) | see the service's documentation for `reasoning_effort` | If the server rejects the field (HTTP 400), set `reasoning_effort = ""`. |

Some models also obey a word in the question: Qwen3 models skip thinking when a message ends with `/no_think`.
That is a feature of the model, not of garlic-queue, and newer models may not support it.

### How to tell whether it is on

Set `strip_thinking = false` for one run, ask something with `garlic-queue ask`, and look for `<think>` text at the
start of the answer. Set it back to `true` afterward.

When the server sends thinking in a separate field, it never shows in the answer. Then ask a short question such as
"What is 17 * 23? Answer with the number only." and look at the time taken, or the server's log: a few tokens and
under a second or two means no thinking; hundreds of tokens and several seconds for a three-digit answer means the
model thought first.

---

## 11. Troubleshooting

| What you see | What to do |
|---|---|
| `cannot reach ...` | The server isn't running, or the address is wrong. Start LM Studio's server or Ollama, and check `base_url` (port 1234 for LM Studio, 11434 for Ollama). |
| HTTP 404 | Wrong address or model name. Check `base_url`, and check `model` against `curl <address>/models`. |
| HTTP 401 or 403 | The server wants a key, or refused yours. Set the environment variable named by `api_key_env`, then open a new terminal if you set it in Windows settings. |
| HTTP 429, 502, 503 or 504, or `waiting for the server` in `garlic-queue list` | The server is busy, rate limited, loading a model, or not running. The queue doesn't count this against the job: it waits (15 s, then longer, up to 10 minutes) and tries again. For a cloud free tier, also raise `pause_seconds`. |
| `too large` before sending | The question doesn't fit the context. Send less, or raise the model's context and `context_tokens` together. |
| Timed out | The model is slow, or still loading. Raise `timeout_seconds`, or use a smaller model. |
| Answers are cut off or forget the start | `context_tokens` is higher than the server's real context. Lower it to match. |
| Answers start with "thinking" text | Leave `strip_thinking = true` (the default). |
| `the model used all N reply tokens before answering` | A thinking model ran out of reply tokens while thinking. Raise `max_reply_tokens` (and the context to match), or turn thinking down ([section 10](#10-thinking-models-should-thinking-be-on)). |
| HTTP 400 that mentions `reasoning_effort` | The server doesn't know that field, or not that value. Set `reasoning_effort = ""`. |

Still stuck? Run `garlic-queue doctor` and `garlic-queue config` and read every line; neither ever shows your key.
