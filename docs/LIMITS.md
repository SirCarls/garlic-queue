# Limits: every number garlic-queue accepts, and why

Every setting, command option and job field that takes a number has an allowed range. If you give a value outside
it, garlic-queue refuses straight away with a message that names the setting and the range, instead of failing
hours later in the middle of a queue. This page lists them all.

Quick check of your own settings at any time:

```bash
garlic-queue doctor
```

---

## 1. The model's own limits (the most important ones)

Every model can only handle a certain amount of text at once. This is its **context window**, measured in
**tokens**. A token is a piece of a word, roughly 3 to 4 characters of English (code and other languages use
more tokens per character).

The context window has to hold **the question and the answer together**:

```
 ┌──────────────────────────── context window (for example 8192 tokens) ────────────────────────────┐
 │  your question (the prompt)              │  room for the answer           │  safety margin        │
 │  = what's left                           │  = max_reply_tokens (1500)     │  = safety_margin (256)│
 └──────────────────────────────────────────┴────────────────────────────────┴───────────────────────┘
```

So the biggest question garlic-queue will send is:

```
question budget = context window - max_reply_tokens - safety_margin_tokens
```

Example: an 8192-token window with the defaults leaves 8192 - 1500 - 256 = **6436 tokens** for the question, about
6436 x 3.5 = **22,500 characters**. `garlic-queue doctor` prints these numbers for your server.

**Where the context window comes from:** garlic-queue asks the server (llama.cpp, vLLM and Garlic LLM report it). If the server doesn't
say, it uses `fallback_context_tokens` (4096). If you know the real number, set `context_tokens` to it. Your
server's own documentation or settings screen shows it; for Garlic LLM, see its README
(<https://github.com/leonardo-alegria/garlic-llm#readme>). Setting it higher than the server really has doesn't
help: the server would then refuse or cut off big questions.

**What happens when something is too big:** it is never sent. `ask` prints `not sent: prompt is about N tokens;
the budget is M`, and a queued job ends with the status `too large` while the queue moves on. To fix it, make
the input smaller (split a big file into pieces and add each one), or lower `max_reply_tokens` or `wiki_max_chars`.

Each task also fits itself to the window, so a long job doesn't fail halfway:

- **review**: before its first call, a job checks that a review of a draft as long as the original will fit. If
  not, it ends `too large` at once, before using any model time. If a draft later grows too big to check, the job
  ends `unsure` and keeps its last draft. The review findings passed to a revise are shortened to fit.
- **triage**: each log line is cut to 500 characters, and the model is shown only as many lines as fit. The report
  says when lines were left out. The PASS/WARN/FAIL verdict never depends on the model, so it's always there.
- **ask --wiki**: each article excerpt is cut to what's left of the window; when nothing more fits, the model is
  told to answer.

**Token counts are estimates.** garlic-queue counts characters and divides by `chars_per_token` (3.5) instead of
running the model's own counter, so it errs on the safe side. If you still see the server refuse borderline
questions, lower `chars_per_token` (for example to 3.0) or raise `safety_margin_tokens`.

**Review jobs need the most room**, because each request contains the original *and* the current draft (and a
revision also carries both checks' findings, up to 3000 characters each). As a rule of thumb, a review job's input
should be under a quarter of the question budget.

---

## 2. Settings (the settings file and environment variables)

| Setting | Default | Allowed | Notes |
|---|---|---|---|
| `base_url` | `http://localhost:8080` | must start with `http://` or `https://` | |
| `model` | empty | any name your server knows | empty = the server's loaded model |
| `api_key_env` | `GARLIC_QUEUE_API_KEY` | letters, digits and `_`, not starting with a digit | the *name* of the variable, never the key itself |
| `timeout_seconds` | 300 | 5 to 3600 | per answer; slow hardware with long answers may need more |
| `temperature` | 0.2 | 0.0 to 2.0 | above about 1 answers get erratic |
| `max_reply_tokens` | 1500 | 16 to 32768 | must also leave room in the context window (see the rule below) |
| `strip_thinking` | true | true or false | |
| `reasoning_effort` | empty | empty, none, minimal, low, medium, high | empty = not sent; thinking uses reply tokens, so raise `max_reply_tokens` when it's on |
| `enable_thinking` | empty | empty, on, off (true and false work too) | empty = not sent; the model's own template switch |
| `thinking_tokens` | 0 | 0 to 32768 | added to every request's reply tokens unless thinking is off; counts against the context window like `max_reply_tokens` |
| `api_key_file` | empty | a file | first line is the key; used only when the `api_key_env` variable is unset |
| `server_name` | empty | up to 24 characters | |
| `backend` | empty | `cmd:...`, `mcp:...#tool[#argument]`, `openai:address[#model]` | README section 9d |
| `health_path` | empty | empty, or a plain path starting with `/` (no `?`, `#` or spaces) | |
| `slots` | 1 | 1 to 16 | per server |
| `slot_wait_seconds` | 600 | 0 to 7200 | |
| `retries` | 0 | 0 to 3 | per server too: after an HTTP 503 or a dropped connection |
| `top_p` | 0 (not sent) | 0.0 to 1.0 | per server: pick only from the likeliest words adding up to this share |
| `top_k` | 0 (not sent) | 0 to 1000 | per server: pick only from this many likeliest words |
| `presence_penalty` | 0 (not sent) | -2.0 to 2.0 | per server: above 0 discourages repeating itself |
| heat report (`thermal_path`) | off | read at most every 15 s | per server: a stopped laptop is skipped, a slowed one asked after cooler ones |
| `slots_dir` | `slots` in the data folder | a folder you can write to | |
| `[servers.NAME]` | none | name: a letter, then up to 31 letters, digits, `-` or `_`; not `main` | may set only the per-server settings listed in README section 9e; each is checked with the same limits as above |
| `context_tokens` | 0 | 0, or 512 to 1048576 | 0 = ask the server |
| `fallback_context_tokens` | 4096 | 512 to 1048576 | |
| `chars_per_token` | 3.5 | 1.0 to 8.0 | lower = more cautious |
| `safety_margin_tokens` | 256 | 0 to 8192 | |
| `max_input_chars` | 0 | 0 to 10000000 | 0 = no extra limit |
| `data_dir` | `data` in the garlic-queue folder | a folder you can write to | a relative path counts from the settings file's folder |
| `pause_seconds` | 5 | 0 to 3600 | between queue requests |
| `max_failures` | 3 | 1 to 100 | failed requests in a row before a job is marked failed |
| `wiki_zim` | empty (off) | a `.zim` file | `garlic-queue wiki use` checks and sets it |
| `wiki_max_chars` | 4000 | 200 to 100000 | per article looked up |
| `wiki_rounds` | 3 | 0 to 10 | lookups per question |
| `oracle_rounds` | 4 | 0 to 20 | instructions the model may run on the consoles per question (`ask --consoles`) |
| `tool_profile` | `all` | `all`, `none`, or `xbox`, `x360`, `ps3` comma-separated | helper tools listed to MCP agents |
| `match_cases` | 20000 | 100 to 10000000 | random inputs `match_check` runs each candidate on (an agent may ask for 1 to 10000000) |
| `match_timeout_seconds` | 1800 | 30 to 14400 | for the compile, and again for the run, of one `match_check` |
| `match_check` candidate | | at most 200,000 characters | one function's C++ |

**Lookups and console runs always fit.** With `--wiki` or `--consoles` the conversation grows with every result.
garlic-queue keeps it inside the same budget as above: room for the model's next request (420 characters) and a
closing "answer now" message is always kept free, each result is cut to the room left (and to half of it while
more uses are allowed), and a result that would be shorter than 300 characters isn't fetched at all: the model is
told to answer instead. If the helpers' instructions alone wouldn't leave room for one result, the question is
asked without them. So `wiki_max_chars`, `wiki_rounds` and `oracle_rounds` can't make a question too large; on a
small model they just mean shorter excerpts.

**The rule that ties them together:** `max_reply_tokens + safety_margin_tokens` must be **less than** the context
window (`context_tokens`, or `fallback_context_tokens` when that is 0). Otherwise no question would fit, and
garlic-queue refuses to start. If the server later reports a smaller window than you expected, `doctor` says so,
and nothing is sent until the numbers fit.

Environment variables (`GARLIC_QUEUE_TIMEOUT`, `GARLIC_QUEUE_CONTEXT_TOKENS`, ...) follow the same limits.

---

## 3. Command options

| Command and option | Default | Allowed |
|---|---|---|
| `ask --max-tokens` | `max_reply_tokens` | 16 to 32768 |
| `ask --think`, `add --think` | the `reasoning_effort` setting | `none`, `minimal`, `low`, `medium`, `high` |
| `ask --server` | any free server | `main` or a `[servers.NAME]` name |
| `add --priority` | 0 | -1000 to 1000 (higher runs first within its track) |
| `add --track` | `main` | 1 to 40 characters: letters, digits, `-`, `_`, `.` |
| `add --max-passes` | 5 | 1 to 50 |
| `add --exit-code` | none | any whole number a program can return |
| `add --forbid`, `--fail-pattern`, `--warn-pattern` | none | up to 50 of each, each up to 500 characters, each a valid regular expression |
| `run --idle` | 30 | 1 to 3600 seconds |
| `run --max-steps` | 0 (no limit) | 0 to 1000000 |
| `verdict <call>` | | a call number from the tally; the note is cut to 80 characters |
| `wiki get --chars` | 1500 | 100 to 100000 |
| `wiki search --limit` | 10 | 1 to 100 |

---

## 4. Job files (`add --spec job.json`)

The same limits as the options above, plus:

| Job type | Field | Allowed |
|---|---|---|
| all | `kind` | `qa`, `review` or `triage` |
| all | `reasoning_effort` | `none`, `minimal`, `low`, `medium`, `high` (this job's thinking; leave it out to use the setting) |
| `qa` | `prompt` | not empty; must fit the question budget (section 1) |
| `qa` | `max_tokens` | 16 to 32768 |
| `review` | `goal`, and `original` or `file` | not empty |
| `review` | `max_passes` | 1 to 50 (default 5) |
| `review` | `clean_passes_needed` | 1 to 10, and not more than `max_passes` (default 2, or 1 when `max_passes` is 1) |
| `review` | `max_draft_chars` | 0 to 10000000 (0 = no limit) |
| `review` | `forbidden_patterns`, `redact_patterns` | up to 50 valid regular expressions of up to 500 characters |
| `triage` | `log` | a file up to 200 MB (or `log_text`) |
| `triage` | `exit_code` | a whole number |
| `triage` | `fail_patterns`, `warn_patterns` | up to 50 valid regular expressions of up to 500 characters |

A job is checked when you add it, so a mistake shows up immediately, not when the runner reaches it.

---

## 5. Fixed limits inside garlic-queue

These aren't settings; they keep things fast and tidy.

| What | Limit |
|---|---|
| Requests at a time | one per free server slot: one with a single server, more with `slots` or `[servers.NAME]` (README section 9e) |
| Server health answers | asked with a 3-second limit; "on" is trusted for 30 seconds, "off" for 60 |
| Backends inside backends | 3 levels (a backend that runs garlic-queue that runs a backend...), then refused |
| Runners per data folder | one; a running runner signs its lock at least every 30 seconds while waiting; a crashed runner's lock clears itself after 10 minutes (or twice `timeout_seconds`, whichever is longer) |
| Failures before a job is marked `failed` | `max_failures` in a row; any successful request resets the count |
| Log triage: lines sent to the model | at most 120 (plus `...` lines marking gaps), chosen in this order: 2 lines around each FAIL match, then around each WARN match, then the last 20, then the first 5 |
| Server redirects | never followed (that would send your key to another address); the message names the new address |
| Key hiding in output | keys of 8 characters or more; shorter placeholder keys (some servers accept any word) aren't secret |
| Review: findings passed into a revision | the last 3000 characters of each check |
| Tally: topic text | 200 characters |
| Tally: verdict note | 80 characters |
| Wiki: article title asked for | 200 characters |
| Wiki: redirects followed | 10 in a row |
| Wiki: articles per request | 3 (`WIKI_LOOKUP: A | what; B | what; C | what`) |
| Wiki: article text per question | each excerpt is cut so the whole conversation stays inside the question budget; when nothing more fits, the model is told to answer with what it has |

---

## 6. If you hit a limit

| Message | What to do |
|---|---|
| `setting out of range: ...` | change the named setting in your settings file to a value inside the range shown |
| `... leave no room for the question ...` | lower `max_reply_tokens` (for example to 800), or set the right `context_tokens` |
| `not sent: prompt is about N tokens` / status `too large` | make the input smaller or split it; or lower `max_reply_tokens` / `wiki_max_chars` |
| `... is outside the allowed range ...` on a command | use a number inside the range shown |
| `isn't a valid pattern` | fix the regular expression (a plain word with no special characters always works) |
| `the log is N MB` | keep only the part of the log you need |
