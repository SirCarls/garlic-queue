"""Answers that may use helpers: the model asks for something with one line, gets the result back, and is asked again.

Tuned for small local LLMs (1B-8B parameters, 4K-8K context windows) and PS4 Garlic-LLM:
- Progressive helper budget fitting (`fit_helpers_to_budget`): NEVER silently drops ALL helpers
  when 15-25 built-in modules are loaded on a 4K-8K model; preserves priority helpers
  (`WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`) first and trims excess helpers gracefully.
- Append-only KV-cache protection (`append_only=True` or any helper setting `append_only=True`):
  trims incoming results BEFORE appending and never mutates earlier messages in-place,
  preventing 8-23 minute PS4 Garlic-LLM re-prefills.
- Runaway hallucination breaker: caps total rounds (`max_total_rounds=12`) and stops cleanly
  after 3 consecutive helper errors (`not done:` / `not run`) so small models cannot loop 70+ turns.
- Automatically ignores `<think>...</think>` blocks (case-insensitive) when scanning for helper requests.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Sequence

from .client import PromptTooLarge

HELPERS_PROMPT = (
    "You have helpers. To use one, reply ONLY with one command line in the exact form below and nothing else. "
    "You will receive the result, then you can answer or call another helper. "
    "If you don't need a helper, just answer directly.\n\n{lines}"
)
ALL_USED = "No helper uses are left. Answer the question now using what you have."
NO_ROOM = "Context window is nearly full. Answer the question now using what you have."
DUPLICATE_NOTE = "You already received that exact helper result above. Answer the question now using it."
ERROR_LIMIT_NOTE = "Too many invalid helper requests in a row. Answer the question now directly."

MESSAGE_COST = 64
LINE_MAX = 420
CLOSING_MAX = 200
RESERVE = LINE_MAX + CLOSING_MAX + 2 * MESSAGE_COST
MIN_RESULT = 260
MAX_TOTAL_ROUNDS_DEFAULT = 12
MAX_CONSECUTIVE_ERRORS = 3
CUT_NOTE = "\n[cut to fit context]"

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_PRIORITY_WORDS = ("WIKI_LOOKUP", "ORACLE_EXEC", "CALC", "LOGIC")
_ERROR_RESULT_MARKERS = ("not done:", "not run (", "module failed (")


def _strip_think_for_scan(text: str | None) -> str:
    """Removes <think>...</think> blocks (case-insensitive) before looking for helper commands."""
    s = _THINK_RE.sub("", str(text or ""))
    low = s.lower()
    if "</think>" in low:
        idx = low.rfind("</think>")
        s = s[idx + len("</think>") :]
    return s.strip()


def conversation_size(messages: Sequence[dict[str, Any]]) -> int:
    """The conversation's size as the budget counts it: its text plus MESSAGE_COST per message."""
    return sum(len(str(m.get("content") or "")) for m in messages) + MESSAGE_COST * len(messages)


def _compact_older_results(messages: list[dict[str, Any]], target_size: int) -> bool:
    """Shrinks earlier helper result messages (keeping system, original question, and the newest result intact)
    so multi-round exchanges stay comfortably inside a small local LLM's context window."""
    if conversation_size(messages) <= target_size:
        return False
    helper_indices = [i for i in range(2, len(messages) - 1) if messages[i].get("role") == "user"]
    changed = False
    for cap in (480, 240, 140):
        for i in helper_indices:
            content = str(messages[i].get("content") or "")
            if len(content) > cap:
                messages[i] = {"role": "user", "content": content[: cap - len(CUT_NOTE)].rstrip() + CUT_NOTE}
                changed = True
            if conversation_size(messages) <= target_size:
                return True
    return changed


class AskLoopBudgetGuard:
    """OOP budget fitter ensuring 4K-8K models keep core helpers even when 20+ modules exist."""

    @staticmethod
    def _priority_rank(helper: Any) -> tuple[int, str]:
        word = str(getattr(helper, "word", "")).upper()
        if word in _PRIORITY_WORDS:
            return (_PRIORITY_WORDS.index(word), word)
        return (len(_PRIORITY_WORDS), word)

    @classmethod
    def fit_helpers(
        cls,
        helpers: Sequence[Any],
        question: str,
        *,
        budget_chars: int,
        system: str = "",
    ) -> tuple[list[Any], list[str]]:
        """Return `(fitted_helpers, dropped_words)` that leave at least `one_round + RESERVE` room."""
        active = [h for h in helpers if getattr(h, "rounds", 0) > 0]
        if not active or not budget_chars:
            return active, []

        one_round = LINE_MAX + MIN_RESULT + 2 * MESSAGE_COST
        sys_extra = (len(system) + 2) if system else 0
        q_cost = len(str(question or "")) + 2 * MESSAGE_COST + one_round + RESERVE + sys_extra

        # Fast-path: check if all helpers already fit
        full_prompt = (
            active[0].prompt()
            if len(active) == 1
            else HELPERS_PROMPT.format(lines="\n".join("- " + h.describe() for h in active))
        )
        if len(full_prompt) + q_cost <= budget_chars:
            return active, []

        # Progressive fit in priority order (never silently drop everything if at least 1 fits)
        ordered = sorted(active, key=cls._priority_rank)
        kept: list[Any] = []
        dropped: list[str] = []
        base_wrapper = len(HELPERS_PROMPT.format(lines=""))
        used = base_wrapper
        for h in ordered:
            desc_line_len = len("- " + h.describe()) + 1
            candidate_sys = len(h.prompt()) if not kept else (used + desc_line_len)
            if candidate_sys + q_cost <= budget_chars:
                kept.append(h)
                used += desc_line_len
            else:
                dropped.append(str(getattr(h, "word", "")))

        # Re-verify single kept helper against its own .prompt()
        if len(kept) == 1 and len(kept[0].prompt()) + q_cost > budget_chars:
            dropped.insert(0, str(getattr(kept[0], "word", "")))
            return [], dropped
        return kept, dropped


def fit_helpers_to_budget(
    helpers: Sequence[Any],
    question: str,
    *,
    budget_chars: int,
    system: str = "",
) -> tuple[list[Any], list[str]]:
    """Module-level convenience wrapper for `AskLoopBudgetGuard.fit_helpers`."""
    return AskLoopBudgetGuard.fit_helpers(helpers, question, budget_chars=budget_chars, system=system)


class AskLoopEngine:
    """OOP ask-loop executor with budget fitting, append-only KV-cache mode, and error-loop breaker."""

    def __init__(
        self,
        *,
        max_total_rounds: int = MAX_TOTAL_ROUNDS_DEFAULT,
        max_consecutive_errors: int = MAX_CONSECUTIVE_ERRORS,
        append_only: bool = False,
    ) -> None:
        self.max_total_rounds = max(1, int(max_total_rounds))
        self.max_consecutive_errors = max(1, int(max_consecutive_errors))
        self.append_only = bool(append_only)

    def run(
        self,
        chat: Callable[..., tuple[str | None, float]],
        question: str,
        helpers: Sequence[Any],
        *,
        max_tokens: int | None = None,
        budget_chars: int = 0,
        system: str = "",
        on_use: Callable[[str, str], None] | None = None,
        clean: Callable[[str], str] | None = None,
    ) -> tuple[str | None, float, dict[str, int]]:
        all_active = [h for h in helpers if getattr(h, "rounds", 0) > 0]
        uses = {h.word: 0 for h in all_active}
        for h in all_active:
            if hasattr(h, "question"):
                h.question = question

        plain = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": question}]
        if not all_active:
            answer, seconds = chat(plain, max_tokens)
            return answer, seconds, uses

        fitted, _dropped = AskLoopBudgetGuard.fit_helpers(
            all_active, question, budget_chars=budget_chars, system=system
        )
        if not fitted:
            answer, seconds = chat(plain, max_tokens)
            return answer, seconds, uses

        # Auto-enable append-only KV-cache protection if any helper requests it (e.g., PS4 Garlic-LLM)
        kv_append_only = self.append_only or any(bool(getattr(h, "append_only", False)) for h in fitted)

        prompt = (
            fitted[0].prompt()
            if len(fitted) == 1
            else HELPERS_PROMPT.format(lines="\n".join("- " + h.describe() for h in fitted))
        )
        prompt += ("\n\n" + system) if system else ""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": question},
        ]

        requests_left = min(self.max_total_rounds, sum(h.rounds for h in fitted) + len(fitted))
        seen_requests: set[tuple[str, str]] = set()
        consecutive_errors = 0
        total = 0.0

        def safe_chat(msgs: list[dict[str, Any]]) -> tuple[str | None, float]:
            try:
                return chat(msgs, max_tokens)
            except PromptTooLarge:
                if len(msgs) <= 2:
                    raise
                if not kv_append_only:
                    compacted = _compact_older_results(msgs, max(MIN_RESULT, int(conversation_size(msgs) * 0.65)))
                else:
                    compacted = False
                if not compacted:
                    last = msgs[-1]
                    if last.get("role") == "user" and len(str(last.get("content") or "")) > MIN_RESULT:
                        half = max(MIN_RESULT, len(str(last["content"])) // 2)
                        msgs[-1] = {
                            "role": "user",
                            "content": str(last["content"])[: half - len(CUT_NOTE)] + CUT_NOTE,
                        }
                return chat(msgs, max_tokens)

        def finish(text: str) -> tuple[str | None, float, dict[str, int]]:
            messages.append({"role": "user", "content": text[:CLOSING_MAX]})
            if budget_chars and not kv_append_only:
                _compact_older_results(messages, budget_chars)
            answer, seconds = safe_chat(messages)
            return answer, total + seconds, uses

        def fits(extra: int) -> bool:
            return not budget_chars or conversation_size(messages) + extra + RESERVE <= budget_chars

        while True:
            answer, seconds = safe_chat(messages)
            total += seconds
            if answer is None:
                return None, total, uses
            text = clean(answer) if clean else _strip_think_for_scan(answer)
            helper, request = next(((h, r) for h in fitted for r in [h.find(text)] if r), (None, None))
            if helper is None:
                return answer, total, uses

            messages.append({"role": "assistant", "content": helper.line(request)[:LINE_MAX]})
            requests_left -= 1

            used_up = [h for h in fitted if uses[h.word] >= h.rounds]
            if requests_left <= 0 or len(used_up) == len(fitted):
                return finish(helper.none_left if len(fitted) == 1 else ALL_USED)
            if helper in used_up:
                note = helper.none_left.replace(
                    "Answer the question now.",
                    "Answer the question now, or use another helper.",
                )[:CLOSING_MAX]
                if not fits(len(note) + MESSAGE_COST):
                    return finish(NO_ROOM)
                messages.append({"role": "user", "content": note})
                continue

            req_key = (helper.word, " ".join(str(request).lower().split()))
            if req_key in seen_requests:
                if not fits(len(DUPLICATE_NOTE) + MESSAGE_COST):
                    return finish(DUPLICATE_NOTE)
                messages.append({"role": "user", "content": DUPLICATE_NOTE})
                continue
            seen_requests.add(req_key)

            room = 0
            if budget_chars:
                room = budget_chars - conversation_size(messages) - MESSAGE_COST - RESERVE
                if room < MIN_RESULT and not kv_append_only:
                    _compact_older_results(messages, budget_chars - MIN_RESULT - MESSAGE_COST - RESERVE)
                    room = budget_chars - conversation_size(messages) - MESSAGE_COST - RESERVE
                if room < MIN_RESULT:
                    return finish(NO_ROOM)

            uses[helper.word] += 1
            if on_use:
                on_use(helper.word, helper.label(request))
            if budget_chars and getattr(helper, "takes_room", False):
                share = (
                    min(room, max(2 * MIN_RESULT, room // 2))
                    if any(uses[h.word] < h.rounds for h in fitted)
                    else room
                )
                result = helper.run(request, share)
            else:
                result = helper.run(request)

            result = str(result or "")
            low_res = result.lower()
            if any(marker in low_res for marker in _ERROR_RESULT_MARKERS):
                consecutive_errors += 1
            else:
                consecutive_errors = 0

            if budget_chars:
                if any(uses[h.word] < h.rounds for h in fitted):
                    room = min(room, max(2 * MIN_RESULT, room // 2))
                if len(result) > room:
                    cut = result[: max(0, room - len(CUT_NOTE))]
                    sp = cut.rfind(" ")
                    if sp > len(cut) * 2 // 3:
                        cut = cut[:sp]
                    result = cut.rstrip() + CUT_NOTE
            messages.append({"role": "user", "content": result})

            if consecutive_errors >= self.max_consecutive_errors:
                return finish(ERROR_LIMIT_NOTE)


def ask_with_helpers(
    chat: Callable[..., tuple[str | None, float]],
    question: str,
    helpers: Sequence[Any],
    max_tokens: int | None = None,
    budget_chars: int = 0,
    system: str = "",
    on_use: Callable[[str, str], None] | None = None,
    clean: Callable[[str], str] | None = None,
    *,
    append_only: bool = False,
    max_total_rounds: int = MAX_TOTAL_ROUNDS_DEFAULT,
) -> tuple[str | None, float, dict[str, int]]:
    """chat(messages, max_tokens) -> (answer, seconds); an answer of None ends the loop.
    Returns (answer, total_seconds, uses), uses being {helper word: times used}."""
    engine = AskLoopEngine(max_total_rounds=max_total_rounds, append_only=append_only)
    return engine.run(
        chat,
        question,
        helpers,
        max_tokens=max_tokens,
        budget_chars=budget_chars,
        system=system,
        on_use=on_use,
        clean=clean,
    )
