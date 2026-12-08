"""Answers that may use helpers: the model asks for something with one line, gets the result back, and is asked again.

A helper is any object with:

    word          the request word, such as "WIKI_LOOKUP" (also the key in the returned counts)
    rounds        how many times the model may use it in one question (0 = not offered)
    none_left     what the model is told when it asks for more than that
    prompt()      the system prompt when it is the only helper
    describe()    one line for the system prompt when there are several
    find(answer)  the request in an answer (a request on a line of its own), or None
    line(request) the request as one line, kept in the conversation instead of the model's whole reply
    label(request) a short text for progress messages
    run(request)  the result text for the model; never raises. A helper with `takes_room = True` gets
                  run(request, room): the characters its result may use

The offline wiki (wiki.WikiHelper) and the console oracle (console_ask.ConsoleHelper) are the two that come with
garlic-queue.
"""

HELPERS_PROMPT = (
    "You have helpers. To use one, make your whole reply exactly one line in the form shown, then stop: write no "
    "answer in that reply. You will get the result back, then you can answer or use a helper again. If you don't "
    "need a helper, just answer the question.\n\n{lines}"
)
ALL_USED = "No helper uses are left. Answer the question now."
NO_ROOM = "There is no room for more helper results. Answer the question now."

# Size bookkeeping, in characters, so the conversation never outgrows budget_chars (the model's context window
# minus its reply). Every message also costs a little formatting in the model's chat template: the size check
# counts 8 tokens per message, which is at most 64 characters at up to 8 characters per token.
MESSAGE_COST = 64
LINE_MAX = 420           # longest request line kept (a wiki title is at most 200 characters, a console request 400)
CLOSING_MAX = 200        # longest "answer now" message
# Room always kept free: the model's next request line plus the closing message, so the loop can always end.
RESERVE = LINE_MAX + CLOSING_MAX + 2 * MESSAGE_COST
MIN_RESULT = 300         # a result cut shorter than this is useless: the model is told to answer instead
CUT_NOTE = "\n[cut to fit the model's context window]"


def conversation_size(messages):
    """The conversation's size as the budget counts it: its text plus MESSAGE_COST per message."""
    return sum(len(m["content"]) for m in messages) + MESSAGE_COST * len(messages)


def ask_with_helpers(chat, question, helpers, max_tokens=None, budget_chars=0, system="", on_use=None,
                     clean=None):
    """chat(messages, max_tokens) -> (answer, seconds); an answer of None (no answer at all) ends the loop.
    Returns (answer, total_seconds, uses), uses being {helper word: times used}.

    budget_chars: how many characters the whole conversation may reach (0 = no check). Room for the model's next
    request and a closing message is always kept free, each result is cut to fit what is left, and when nothing
    useful fits the model is told to answer now, so a helper never makes the conversation too big for the
    model's context window. When even the helpers' instructions leave no room for one result, the question is
    asked without helpers.
    on_use(word, label) is called before each use; clean(answer) prepares an answer for finding requests (for
    example to drop a thinking block)."""
    helpers = [h for h in helpers if h.rounds > 0]
    uses = {h.word: 0 for h in helpers}
    for h in helpers:
        if hasattr(h, "question"):          # helpers that use the question itself (the wiki picks parts by it)
            h.question = question
    plain = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": question}]
    if not helpers:          # nothing offered: don't invite requests
        answer, seconds = chat(plain, max_tokens)
        return answer, seconds, uses
    prompt = helpers[0].prompt() if len(helpers) == 1 else \
        HELPERS_PROMPT.format(lines="\n".join("- " + h.describe() for h in helpers))
    prompt += ("\n\n" + system) if system else ""
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    one_round = LINE_MAX + MIN_RESULT + 2 * MESSAGE_COST
    if budget_chars and conversation_size(messages) + one_round + RESERVE > budget_chars:
        # Not even one short result would fit: ask without helpers, so offering them never turns a question
        # that fits into one that's too large.
        answer, seconds = chat(plain, max_tokens)
        return answer, seconds, {h.word: 0 for h in helpers}
    # Every request counts, refused ones too, so a model that keeps asking can't loop for ever.
    requests_left = sum(h.rounds for h in helpers) + len(helpers)
    total = 0.0

    def finish(text):
        messages.append({"role": "user", "content": text[:CLOSING_MAX]})
        answer, seconds = chat(messages, max_tokens)
        return answer, total + seconds, uses

    def fits(extra):
        return not budget_chars or conversation_size(messages) + extra + RESERVE <= budget_chars

    while True:
        answer, seconds = chat(messages, max_tokens)
        total += seconds
        if answer is None:
            return None, total, uses
        text = clean(answer) if clean else answer
        helper, request = next(((h, r) for h in helpers for r in [h.find(text)] if r), (None, None))
        if helper is None:
            return answer, total, uses
        # Only the request is kept, not the model's whole reply.
        messages.append({"role": "assistant", "content": helper.line(request)[:LINE_MAX]})
        requests_left -= 1
        used_up = [h for h in helpers if uses[h.word] >= h.rounds]
        if requests_left < 0 or len(used_up) == len(helpers):
            return finish(helper.none_left if len(helpers) == 1 else ALL_USED)
        if helper in used_up:
            note = helper.none_left.replace("Answer the question now.",
                                            "Answer the question now, or use another helper.")[:CLOSING_MAX]
            if not fits(len(note) + MESSAGE_COST):
                return finish(NO_ROOM)
            messages.append({"role": "user", "content": note})
            continue
        if budget_chars:
            room = budget_chars - conversation_size(messages) - MESSAGE_COST - RESERVE
            if room < MIN_RESULT:
                return finish(NO_ROOM)
        uses[helper.word] += 1
        if on_use:
            on_use(helper.word, helper.label(request))
        if budget_chars and getattr(helper, "takes_room", False):
            # While more uses are left, one result takes at most half the room (see below); a helper that shares
            # its result between several items is told that size up front.
            share = min(room, max(2 * MIN_RESULT, room // 2)) if any(
                uses[h.word] < h.rounds for h in helpers) else room
            result = helper.run(request, share)
        else:
            result = helper.run(request)
        if budget_chars:
            # While more uses are left, one result takes at most half the room, so a long article can't leave
            # nothing for the next lookup or console run.
            if any(uses[h.word] < h.rounds for h in helpers):
                room = min(room, max(2 * MIN_RESULT, room // 2))
            if len(result) > room:
                result = result[:room - len(CUT_NOTE)] + CUT_NOTE
        messages.append({"role": "user", "content": result})
