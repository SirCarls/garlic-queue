"""Log triage: the SCRIPT decides the verdict, the model only summarizes.

A model can misread a log, so it never decides pass or fail. Rules in the job spec decide it:

    exit_code          the program's exit code, if known (non-zero -> FAIL)
    fail_patterns      regexes; any match -> FAIL
    warn_patterns      regexes; any match (and no FAIL) -> WARN
    otherwise          PASS

The matching lines (plus a few lines of context, the head and the tail) are scrubbed of things that look like
paths, IP addresses, e-mail addresses and long tokens, and sent with the verdict already stated. The model is told
not to change it. The report keeps the verdict and the facts from the script separate from the model's summary.
"""
import os
import re

from ..textio import read_text_file

# Order matters: the most specific patterns first. A path runs to the end of the line or the next quote, because
# folder names often contain spaces ("C:\Users\Jane Doe\...").
SCRUBBERS = [
    (re.compile(r"(?i)\b(bearer|basic)(\s+)[^\s\"']+"), r"\1\2<secret>"),
    (re.compile(r"(?i)\b(token|api[_-]?key|password|passwd|secret)(\s*[:=]\s*)[^\s\"',;]+"), r"\1\2<secret>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+"), "<url>"),
    (re.compile(r"(?:\b[A-Za-z]:[\\/]|\\\\)[^\"'<>|\r\n]*"), "<path>"),
    (re.compile(r"(?<![\w.~])~?/[\w.-]+(?:/[^\"'<>\r\n]*)?"), "<path>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    # IPv6: needs a letter a-f and either "::" or all 8 groups, so clock times like 12:30:45 stay readable.
    (re.compile(r"(?i)(?<![\w:])(?=[0-9a-f:]*[a-f])(?=[0-9a-f:]*::|(?:[0-9a-f]{1,4}:){7})(?:[0-9a-f]{0,4}:){2,7}"
                r"[0-9a-f]{0,4}(?![\w:])"), "<ip>"),
    (re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{20,}\b"), "<token>"),
]

SUMMARY_PROMPT = """These are selected lines from a log. A script has already decided the verdict: {verdict}.
Do not change or question the verdict. Write 2 to 5 short lines on the key facts (what failed or stood out, and
where). Do not invent anything that is not in the lines.

Script facts:
{facts}

Lines:
{lines}"""


def scrub(line):
    for pattern, placeholder in SCRUBBERS:
        line = pattern.sub(placeholder, line)
    return line


def judge(lines, exit_code=None, fail_patterns=(), warn_patterns=(), context=2, head=5, tail=20, limit=120):
    """Returns (verdict, facts, picked_lines). Pure function: no model involved."""
    fails = [re.compile(p) for p in fail_patterns]
    warns = [re.compile(p) for p in warn_patterns]
    fail_hits, warn_hits = [], []
    for i, line in enumerate(lines):
        if any(p.search(line) for p in fails):
            fail_hits.append(i)
        elif any(p.search(line) for p in warns):
            warn_hits.append(i)
    if (exit_code not in (None, 0)) or fail_hits:
        verdict = "FAIL"
    elif warn_hits:
        verdict = "WARN"
    else:
        verdict = "PASS"
    facts = [f"verdict {verdict}",
             f"exit code {exit_code if exit_code is not None else 'unknown'}",
             f"{len(lines)} lines, {len(fail_hits)} fail matches, {len(warn_hits)} warn matches"]
    # What reaches the model, most important first: the lines around FAIL matches, then WARN matches, then the
    # end and the start of the log. If that's more than `limit` lines, the less important ones are left out.
    n = len(lines)
    tail, head, limit = max(0, tail), max(0, head), max(1, limit)

    def window(i):
        return range(max(0, i - context), min(n, i + context + 1))
    groups = [[j for i in fail_hits for j in window(i)], [j for i in warn_hits for j in window(i)],
              list(range(max(0, n - tail), n)), list(range(min(head, n)))]
    keep = set()
    for group in groups:
        for j in group:
            if len(keep) >= limit:
                break
            keep.add(j)
    picked, previous = [], None
    for i in sorted(keep):
        if previous is not None and i != previous + 1:
            picked.append("...")     # marks a gap; not counted in `limit`
        picked.append(scrub(lines[i].rstrip("\n")))
        previous = i
    return verdict, facts, picked


class LogTriageTask:
    kind = "triage"

    MAX_LOG_BYTES = 200_000_000
    MAX_LINE_CHARS = 500

    def start(self, spec):
        from .review_loop import check_patterns
        text = spec.get("log_text")
        if text is None:
            if not spec.get("log"):
                raise ValueError("a triage job needs 'log' (a file path) or 'log_text'")
            try:
                size = os.path.getsize(spec["log"])
            except OSError:
                raise ValueError(f"no file named {spec['log']} (check the name and the folder you're in)") from None
            if size > self.MAX_LOG_BYTES:
                raise ValueError(f"the log is {size // 1_000_000} MB; the limit is {self.MAX_LOG_BYTES // 1_000_000} MB "
                                 "(split it or keep only the part you need)")
            text = read_text_file(spec["log"])   # UTF-8 or UTF-16 (PowerShell 5's `>`), so patterns match
        if not isinstance(text, str):
            raise ValueError("'log_text' must be text")
        exit_code = spec.get("exit_code")
        if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
            raise ValueError("exit_code must be a whole number")
        summarize = spec.get("summarize", True)
        if not isinstance(summarize, bool):
            raise ValueError("summarize must be true or false (without quotes)")
        verdict, facts, picked = judge(text.splitlines(), exit_code,
                                       check_patterns(spec, "fail_patterns"), check_patterns(spec, "warn_patterns"))
        # One giant line (minified output, a dumped buffer) must not crowd out the rest of what the model is shown.
        picked = [line if len(line) <= self.MAX_LINE_CHARS else line[:self.MAX_LINE_CHARS] + " [...]"
                  for line in picked]
        return {"verdict": verdict, "facts": facts, "picked": picked, "summary": None,
                "summarize": summarize,
                "name": spec.get("name") or (os.path.basename(spec["log"]) if spec.get("log") else "log")}

    def step(self, state, llm):
        if state["summarize"]:
            state["summary"] = self._summary(state, llm)
        state["status"] = "done"

    def _summary(self, state, llm):
        """The model's summary, fitted to the context window: lines are left out from the end until the request
        fits. The verdict never depends on it, so if even a few lines don't fit, the job finishes without one."""
        from ..client import PromptTooLarge
        room = llm.room_chars() if hasattr(llm, "room_chars") else None    # None: size unknown, don't trim
        lines = list(state["picked"])

        def prompt_for(lines):
            return SUMMARY_PROMPT.format(verdict=state["verdict"], facts="\n".join(state["facts"]),
                                         lines="\n".join(lines))
        while room is not None and lines and len(prompt_for(lines)) > room:
            lines = lines[: max(0, len(lines) * 3 // 4 - 1)]
        if not lines:
            state["summary_note"] = "no model summary: the model's context window is too small for these lines"
            return None
        if len(lines) < len(state["picked"]):
            state["summary_note"] = (f"the model was shown {len(lines)} of the {len(state['picked'])} lines below, "
                                     "to fit its context window")
        try:
            return llm([{"role": "user", "content": prompt_for(lines)}], topic=f"log triage ({state['verdict']})")
        except PromptTooLarge:
            state["summary_note"] = "no model summary: the request didn't fit the model's context window"
            return None

    def report(self, state):
        out = [f"# {state['verdict']}  {state['name']}", "", *[f"- {f}" for f in state["facts"]], ""]
        if state.get("summary_note"):
            out += [f"Note: {state['summary_note']}.", ""]
        if state.get("summary"):
            out += ["## Model summary (the verdict above is the script's, not the model's)", "", state["summary"], ""]
        out += ["## Lines considered", "", "```", *state["picked"], "```", ""]
        return "\n".join(out)
