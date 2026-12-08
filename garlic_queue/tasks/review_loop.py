"""Draft / review / compare / revise until converged.

Given an original text (usually code) and a goal ("port this to X", "make this thread-safe", ...):

  1. draft    the model writes a new version.
  2. pass k   two independent requests, each seeing only the original and the current draft:
                a. review   - does the draft meet the goal, and what could break?
                b. compare  - line by line, does the draft behave like the original?
              Each must end with "VERDICT: CLEAN" or "VERDICT: ISSUES". An unclear verdict counts as ISSUES.
  3. revise   if either check found issues, a new request revises the draft with both findings; next pass.

Converged = `clean_passes_needed` passes in a row where both checks say CLEAN (default 2).
After `max_passes` without that, the job ends "unsure". The output is a DRAFT for a human to check.

Optional `forbidden_patterns` (regexes): a mechanical check. A draft that still matches one never counts as CLEAN,
whatever the model says. Optional `redact_patterns`: regexes replaced by placeholders before anything is sent.
"""
import re

from ..textio import code_block_of, fence_for, read_text_file  # noqa: F401 (code_block_of re-exported)

VERDICT = re.compile(r"VERDICT:\s*\**\s*(CLEAN|ISSUES)", re.IGNORECASE)

# {fence} is chosen per request to be longer than any backtick run in the quoted texts (see textio.fence_for),
# so an original or draft that itself contains ``` can't break the prompt.
#
# Every request starts with the same text: the original, then (after the first draft) the current draft, and only
# then the instructions. Servers keep what they already read of the last request (llama.cpp, LM Studio, Ollama and
# Garlic LLM all reuse a matching start), so the review, compare and revise of one draft read the long part once.
# On slow hardware that is most of a request's time. Instructions after the material also suit small models.
ORIGINAL_PART = """Original:
{fence}
{original}
{fence}
"""
DRAFT_PART = ORIGINAL_PART + """
Draft:
{fence}
{draft}
{fence}
"""

DRAFT = ORIGINAL_PART + """
Goal: {goal}

Rewrite the original above to meet the goal. Keep its behavior identical unless the goal says otherwise.
Reply with the full new version in one fenced code block, then a short list of risks."""

REVIEW = DRAFT_PART + """
Goal: {goal}

Review the draft against the goal. List concrete problems only (wrong behavior, missed cases, unsafe changes).
End with exactly one line: VERDICT: CLEAN or VERDICT: ISSUES."""

COMPARE = DRAFT_PART + """
Compare the draft with the original line by line. Does the draft behave identically for every input,
apart from what this goal intends: {goal}
List every difference you find. End with exactly one line: VERDICT: CLEAN or VERDICT: ISSUES."""

REVISE = DRAFT_PART + """
Goal: {goal}

Two independent checks found problems in the draft. Fix them. Reply with the full revised version in one fenced
code block.

Review findings:
{review}

Comparison findings:
{compare}"""


def verdict_of(answer):
    found = VERDICT.findall(answer or "")
    return found[-1].upper() if found else "ISSUES"


MAX_PATTERNS, MAX_PATTERN_CHARS = 50, 500


def bounded_int(spec, key, default, low, high):
    try:
        value = int(spec.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a whole number") from None
    if not low <= value <= high:
        raise ValueError(f"{key} = {value} is outside {low}..{high}")
    return value


def check_patterns(spec, key):
    """Every pattern list: at most 50 patterns of at most 500 characters, each a valid regular expression."""
    patterns = spec.get(key) or []
    if isinstance(patterns, str):
        patterns = [patterns]
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ValueError(f"{key} must be a list of text patterns, like [\"FAILED\", \"Traceback\"]")
    if len(patterns) > MAX_PATTERNS:
        raise ValueError(f"{key}: at most {MAX_PATTERNS} patterns")
    for p in patterns:
        if len(p) > MAX_PATTERN_CHARS:
            raise ValueError(f"{key}: a pattern is longer than {MAX_PATTERN_CHARS} characters")
        try:
            compiled = re.compile(p)
        except re.error as e:
            raise ValueError(f"{key}: {p!r} isn't a valid pattern ({e})") from None
        if compiled.fullmatch(""):
            raise ValueError(f"{key}: {p!r} also matches empty text, so it would match everywhere")
    return list(patterns)


def redact(text, patterns):
    """Replaces every match of each pattern with a placeholder (REDACTED_0, REDACTED_1, ...)."""
    for i, pattern in enumerate(patterns or []):
        text = re.sub(pattern, f"REDACTED_{i}", text)
    return text


class ReviewLoopTask:
    kind = "review"
    MAX_FINDING_CHARS = 3000

    def start(self, spec):
        original = spec.get("original")
        if original is None and spec.get("file"):
            original = read_text_file(spec["file"])
        if not isinstance(original, str) or not original.strip():
            raise ValueError("a review job needs 'original' text or a readable 'file'")
        goal = spec.get("goal") or ""
        if not isinstance(goal, str):
            raise ValueError("'goal' must be text")
        goal = goal.strip()
        if not goal:
            raise ValueError("a review job needs a 'goal'")
        max_passes = bounded_int(spec, "max_passes", 5, 1, 50)
        clean_needed = bounded_int(spec, "clean_passes_needed", min(2, max_passes), 1, 10)
        if clean_needed > max_passes:
            raise ValueError(f"clean_passes_needed ({clean_needed}) can't be more than max_passes ({max_passes})")
        return {"goal": goal, "original": redact(original, check_patterns(spec, "redact_patterns")),
                "forbidden_patterns": check_patterns(spec, "forbidden_patterns"),
                "max_passes": max_passes,
                "clean_passes_needed": clean_needed,
                "max_draft_chars": bounded_int(spec, "max_draft_chars", 0, 0, 10_000_000),
                "draft": None, "pending": "draft", "passes": 0, "clean_run": 0, "steps": []}

    def _mechanical_problems(self, state):
        return [p for p in state["forbidden_patterns"] if state["draft"] and re.search(p, state["draft"])]

    def _ask(self, state, kind, template, llm, **extra):
        draft = state["draft"] or ""
        prompt = template.format(goal=state["goal"], original=state["original"], draft=draft,
                                 fence=fence_for(state["original"], draft), **extra)
        answer = llm([{"role": "user", "content": prompt}], topic=f"review loop: {kind}")
        record = {"kind": kind, "answer": answer}
        if kind in ("review", "compare"):
            record["verdict"] = verdict_of(answer)
            left = self._mechanical_problems(state)
            if left and record["verdict"] == "CLEAN":
                record["verdict"] = "ISSUES"
                record["answer"] += ("\n\n(mechanical check: the draft still matches " + ", ".join(left)
                                     + " -> counted as ISSUES)")
        state["steps"].append(record)
        return record

    def step(self, state, llm):
        if state["max_draft_chars"] and state["draft"] and len(state["draft"]) > state["max_draft_chars"]:
            state["status"] = "unsure"
            state["note"] = "the draft outgrew max_draft_chars"
            return
        pending = state["pending"]
        room = llm.room_chars() if hasattr(llm, "room_chars") else None    # None: size unknown, don't check
        if room is not None and not self._fits(state, pending, room):
            return
        if pending == "draft":
            r = self._ask(state, "draft", DRAFT, llm)
            block = code_block_of(r["answer"])
            if block is None:
                raise ValueError("the draft answer had no code block")
            state["draft"], state["pending"] = block, "review"
        elif pending == "review":
            self._ask(state, "review", REVIEW, llm)
            state["pending"] = "compare"
        elif pending == "compare":
            self._ask(state, "compare", COMPARE, llm)
            state["passes"] += 1
            checks = [s for s in state["steps"] if "verdict" in s][-2:]
            clean = len(checks) == 2 and all(s["verdict"] == "CLEAN" for s in checks)
            state["clean_run"] = state["clean_run"] + 1 if clean else 0
            # The next step is recorded even when the job ends here, so `retry` continues from the right place.
            state["pending"] = "review" if clean else "revise"
            if state["clean_run"] >= state["clean_passes_needed"]:
                state["status"] = "done"
                state["note"] = "converged"
            elif state["passes"] >= state["max_passes"]:
                state["status"] = "unsure"
        elif pending == "revise":
            checks = [s for s in state["steps"] if "verdict" in s][-2:]
            each = self.MAX_FINDING_CHARS
            if room is not None:   # the findings get what the original and the draft leave free, never more than the cap
                each = max(300, min(each, (room - self._size(state, REVISE)) // 2))
            r = self._ask(state, "revise", REVISE, llm,
                          review=checks[0]["answer"][-each:],
                          compare=checks[1]["answer"][-each:])
            block = code_block_of(r["answer"])
            if block is None:
                raise ValueError("the revise answer had no code block")
            state["draft"], state["pending"] = block, "review"

    @staticmethod
    def _size(state, template, draft=None):
        """Characters of a request built from template, with the findings left empty."""
        draft = state["draft"] if draft is None else draft
        return len(template.format(goal=state["goal"], original=state["original"], draft=draft or "",
                                   fence=fence_for(state["original"], draft or ""), review="", compare=""))

    def _fits(self, state, pending, room):
        """Checks the next request against the context window before sending it.

        Before the first call, the job must leave room for a review with a draft as long as the original; if not,
        it is "too large" at once, before any call is spent. Later, a draft that has grown too big to check ends
        the job as "unsure" with its last draft kept, instead of failing."""
        from ..client import PromptTooLarge
        if pending == "draft":
            if self._size(state, REVIEW, draft=state["original"]) > room:
                needed = self._size(state, REVIEW, draft=state["original"])
                raise PromptTooLarge(int(needed / 3.5) + 1, int(room / 3.5))
            return True
        template = {"review": REVIEW, "compare": COMPARE, "revise": REVISE}[pending]
        extra = 600 if pending == "revise" else 0     # the smallest findings a revise is sent with
        if self._size(state, template) + extra > room:
            state["status"] = "unsure"
            state["note"] = "the draft grew too big for the model's context window"
            return False
        return True

    def on_retry(self, state):
        """Called by `retry`: an "unsure" review gets two more passes, continuing with the right next step."""
        if state["passes"] >= state["max_passes"]:
            state["max_passes"] = min(50, state["passes"] + 2)
        state.pop("note", None)

    def report(self, state):
        out = [f"## Goal\n\n{state['goal']}\n",
               f"Result: **{state.get('note') or state.get('status')}** after {state['passes']} pass(es). "
               "This is a draft: check it yourself before using it.\n",
               "## Final draft\n", fence_for(state.get("draft")), state.get("draft") or "(none)",
               fence_for(state.get("draft")) + "\n", "## Steps\n"]
        for i, s in enumerate(state["steps"], 1):
            v = f" - {s['verdict']}" if "verdict" in s else ""
            out.append(f"### {i}. {s['kind']}{v}\n\n{s['answer']}\n")
        return "\n".join(out)
