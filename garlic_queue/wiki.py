"""Optional offline-wiki plugin: look up articles in a local .zim file (Kiwix format), read-only.

Needs the optional `libzim` package (pip install libzim). The archive is opened read-only and nothing is written
next to it. Without libzim or without a configured file, lookups return a short "unavailable" note and the model
answers without them.

The ask loop: the model may reply with a single line `WIKI_LOOKUP: <title>`; we answer with an excerpt and ask
again, up to `rounds` times.
"""
import html
import re
from pathlib import Path

LOOKUP_LINE = re.compile(r"WIKI_LOOKUP:\s*(.{1,200})")
# What models actually write: the request in backticks or bold, in lower case, or after a sentence of preamble.
LOOKUP_ANYWHERE = re.compile(r"(?im)^[\s>*`_-]*wiki_lookup\s*[*`_]*\s*:\s*[*`_]*\s*(.+?)\s*[*`_\"]*\s*$")


def find_lookup(answer):
    """The title the model asked for, or None. Only a request on a line of its own counts, so an answer that
    merely mentions the word isn't taken for a request."""
    if not answer or not answer.strip():
        return None
    m = LOOKUP_ANYWHERE.search(answer)
    if not m:
        return None
    title = clean_title(m.group(1).strip("`*_\"' "))
    return title or None
TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"[ \t]+")

SYSTEM_PROMPT = (
    "You can consult an offline encyclopedia. If a fact would help, reply with exactly one line "
    "`WIKI_LOOKUP: <article title>` and nothing else; you will get an excerpt back. You may do this at most "
    "{rounds} times. Otherwise answer the question directly."
)


def clean_title(title):
    title = "".join(c if c.isprintable() else " " for c in title)
    return " ".join(title.split())[:200].strip("<>\"'`")


def html_to_text(page):
    page = re.sub(r"(?is)<(script|style).*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>", "\n", page)
    text = html.unescape(TAG.sub(" ", page))
    lines = [SPACE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


class ZimWiki:
    def __init__(self, zim_path, max_chars=4000):
        self.path = Path(zim_path).expanduser() if zim_path else None
        self.max_chars = max_chars
        self._archive = None

    def _open(self):
        if self._archive is None:
            if not self.path:
                raise LookupError("no .zim file configured")
            if not self.path.is_file():
                raise LookupError(f"the .zim file isn't at {self.path} any more (moved or deleted?); "
                                  "run garlic-queue wiki use with its new location")
            try:
                from libzim.reader import Archive  # optional dependency
            except ImportError:
                raise LookupError("the libzim package is not installed") from None
            try:
                self._archive = Archive(str(self.path))
            except Exception as e:  # noqa: BLE001 - libzim raises RuntimeError for unreadable files
                raise LookupError(f"could not open the .zim file ({type(e).__name__})") from None
        return self._archive

    @staticmethod
    def _text(entry):
        for _ in range(5):  # follow a few redirects (e.g. "USA" -> "United States")
            if not getattr(entry, "is_redirect", False):
                break
            entry = entry.get_redirect_entry()
        return html_to_text(bytes(entry.get_item().content).decode("utf-8", "replace"))

    def get(self, title):
        """Returns plain text of the article, cut to max_chars. Raises LookupError when not available."""
        try:
            return self._get(title)
        except LookupError:
            raise
        except Exception as e:  # noqa: BLE001 - a damaged entry must not crash a question
            raise LookupError(f"could not read that article ({type(e).__name__})") from None

    def _get(self, title):
        title = clean_title(title)
        if not title:
            raise LookupError("empty title")
        archive = self._open()
        for candidate in (title.replace(" ", "_"), title, "A/" + title.replace(" ", "_")):
            try:
                entry = archive.get_entry_by_path(candidate)
            except KeyError:
                continue
            return self._text(entry)[: self.max_chars]
        try:
            return self._text(archive.get_entry_by_title(title))[: self.max_chars]
        except KeyError:
            pass
        # Last try: the archive's own title suggestions (handles different capitalization, "the", etc.).
        for path, _ in self.suggest(title, 1):
            try:
                return self._text(archive.get_entry_by_path(path))[: self.max_chars]
            except KeyError:
                break
        raise LookupError("not found")

    def suggest(self, text, limit=10):
        """Article titles similar to text, as (path, title) pairs. Empty if the archive has no title index."""
        archive = self._open()
        try:
            from libzim.suggestion import SuggestionSearcher
            results = SuggestionSearcher(archive).suggest(clean_title(text)).get_results(0, limit)
        except Exception:  # noqa: BLE001 - older archives or libzim builds may lack suggestions
            return []
        out = []
        for path in results:
            try:
                out.append((path, archive.get_entry_by_path(path).title))
            except KeyError:
                continue
        return out

    def info(self):
        """A few facts for `garlic-queue wiki check`."""
        archive = self._open()
        facts = {"file": str(self.path), "size_mb": round(self.path.stat().st_size / 1_000_000)}
        for name in ("article_count", "all_entry_count", "has_title_index", "has_fulltext_index"):
            facts[name] = getattr(archive, name, "?")
        try:
            facts["title"] = archive.get_metadata("Title").decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        return facts

    def excerpt_for_model(self, title):
        try:
            return f"WIKI_RESULT for {clean_title(title)!r}:\n\n{self.get(title)}"
        except LookupError as e:
            return f"WIKI_RESULT for {clean_title(title)!r}: unavailable ({e}). Answer without it."


def ask_with_wiki(chat, question, wiki, rounds=3, max_tokens=None, budget_chars=0, system="", on_lookup=None):
    """chat(messages, max_tokens) -> (answer, seconds). Returns (answer, total_seconds, lookups).

    budget_chars: how many characters the whole conversation may reach (0 = no check). Each excerpt is cut to fit
    what is left, and when nothing useful fits the model is told to answer now, so a lookup never makes the
    conversation too big for the model's context window."""
    if rounds <= 0:          # lookups switched off: don't invite them
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": question}]
        answer, seconds = chat(messages, max_tokens)
        return answer, seconds, 0
    prompt = SYSTEM_PROMPT.format(rounds=rounds) + (("\n\n" + system) if system else "")
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    total, lookups = 0.0, 0
    while True:
        answer, seconds = chat(messages, max_tokens)
        total += seconds
        title = find_lookup(answer)
        if not title:
            return answer, total, lookups
        messages.append({"role": "assistant", "content": f"WIKI_LOOKUP: {title}"})
        if lookups >= rounds:
            messages.append({"role": "user", "content": "No lookups are left. Answer the question now."})
            answer, seconds = chat(messages, max_tokens)
            return answer, total + seconds, lookups
        lookups += 1
        if on_lookup:
            on_lookup(title)
        excerpt = wiki.excerpt_for_model(title)
        if budget_chars:
            # 200 characters for the closing "answer now" message, and 64 per message for the overhead the size
            # check adds (8 tokens at up to 8 characters each), counting the excerpt and the next message too.
            room = budget_chars - sum(len(m["content"]) for m in messages) - 200 - 64 * (len(messages) + 2)
            if room < 300:
                messages.append({"role": "user", "content": "There is no room for more article text. "
                                                            "Answer the question now."})
                answer, seconds = chat(messages, max_tokens)
                return answer, total + seconds, lookups
            excerpt = excerpt[:room]
        messages.append({"role": "user", "content": excerpt})
