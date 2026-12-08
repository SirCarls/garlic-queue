"""Optional offline-wiki plugin: look up articles in a local .zim file (Kiwix format), read-only.

Works with nothing installed: garlic-queue uses the libzim package when it's there (or was put in garlic-queue's own
`libs` folder by `garlic-queue wiki get-reader`), and its own reader (zimfile.py, standard library only) otherwise
or when libzim can't open the file. Any .zim works: any language or edition, old or new layout, split files. The
archive is only ever read. When a lookup can't be done, the model gets a short "unavailable" note and answers
without it, and it is never told where the file is.

The ask loop: the model may reply with a single line `WIKI_LOOKUP: <title>`; we answer with an excerpt and ask
again, up to `rounds` times.
"""
import html
import platform
import re
import sys
from pathlib import Path

from . import zimfile
from .askloop import ask_with_helpers

LOOKUP_LINE = re.compile(r"WIKI_LOOKUP:\s*(.{1,200})")
# What models actually write: the request in backticks or bold, in lower case, or after a sentence of preamble.
LOOKUP_ANYWHERE = re.compile(r"(?im)^[\s>*`_-]*wiki_lookup\s*[*`_]*\s*:\s*[*`_]*\s*(.+?)\s*[*`_\"]*\s*$")
MAX_AT_ONCE = 3              # articles one request may name


def find_lookup(answer):
    """The request the model made (one or more titles, each maybe with `| what it needs`), or None. Only a request
    on a line of its own counts, so an answer that merely mentions the word isn't taken for a request."""
    if not answer or not answer.strip():
        return None
    m = LOOKUP_ANYWHERE.search(answer)
    if not m:
        return None
    request = "; ".join(f"{t} | {f}" if f else t for t, f in parse_request(m.group(1)))
    return request or None


def parse_request(text):
    """[(title, focus), ...] from "Moon | distance; Earth | radius" (at most MAX_AT_ONCE; focus may be "")."""
    out = []
    for part in text.strip("`*_\"' ").split(";"):
        title, _, focus = part.partition("|")
        title, focus = clean_title(title), clean_title(focus)
        if title and (title, focus) not in out:
            out.append((title, focus))
    return out[:MAX_AT_ONCE]


TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"[ \t]+")

SYSTEM_PROMPT = (
    "You can consult an offline encyclopedia. If a fact would help, reply with exactly one line "
    "`WIKI_LOOKUP: <article title> | <what you need>` and nothing else; you get back the part of the article "
    "about that. Up to {at_once} articles at once: `WIKI_LOOKUP: Moon | distance; Earth | radius`. You may do this "
    "at most {rounds} times. Otherwise answer the question directly."
)
# Words that say nothing about which part of an article is wanted.
STOP_WORDS = set("""a an and are as at be by for from has have how in into is it its of on or that the this to was
what when where which who why with about many much does did do""".split())


def clean_title(title):
    title = "".join(c if c.isprintable() else " " for c in title)
    return " ".join(title.split())[:200].strip("<>\"'`")


def html_to_text(page):
    """Plain text of an article: one line per paragraph, list item or table row (cells joined with |), headings
    as `## Heading`, and no scripts, styles or reference marks such as [1]."""
    page = re.sub(r"(?is)<(script|style|sup)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<h[1-6]\b[^>]*>", "\n## ", page)
    page = re.sub(r"(?i)</t[dh]>", " | ", page)
    page = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>|</tr>|</div>|</dd>|</dt>|</caption>", "\n", page)
    text = html.unescape(TAG.sub(" ", page))
    lines = []
    for line in text.splitlines():
        line = SPACE.sub(" ", line).strip(" |")
        if line and line != "##":
            lines.append(line)
    return "\n".join(lines)


def focus_stems(focus):
    """The words of `focus` worth matching, cut to their first five letters so "distance" matches "distances"."""
    words = [w for w in re.findall(r"\w+", focus.lower()) if len(w) >= 3 and w not in STOP_WORDS]
    return [w[:5] if len(w) > 5 else w for w in dict.fromkeys(words)]


def _matching_sentences(line, stems):
    """A long paragraph cut down to its sentences that match (a short one is kept whole)."""
    if len(line) <= 300:
        return line
    sentences = re.split(r"(?<=[.!?])\s+", line)
    keep = [s for s in sentences if any(stem in s.lower() for stem in stems)]
    return " ... ".join(keep) if keep else line[:300]


def focused_excerpt(text, focus, limit):
    """The start of the article plus the lines that best match `focus` (with their section headings), in the
    article's order, within `limit` characters. Without a focus, or when nothing matches, the start of the
    article."""
    stems = focus_stems(focus or "")
    if not stems or len(text) <= limit:
        return text[:limit]
    lines = text.split("\n")
    heading_of, heading = [], ""
    for line in lines:
        if line.startswith("## "):
            heading = line
        heading_of.append(heading)
    scores = []
    for i, line in enumerate(lines):
        if line.startswith("## "):
            continue
        low, head = line.lower(), heading_of[i].lower()
        score = sum(s in low for s in stems) + 0.5 * sum(s in head for s in stems)
        if score:
            scores.append((-score, i))
    if not scores:
        return text[:limit]
    lead_room = limit // 4                          # the opening lines: what the thing is
    chosen, used, i = {}, 0, 0
    while i < len(lines) and used < lead_room:
        piece = lines[i][: lead_room - used]
        chosen[i] = piece
        used += len(piece) + 1
        i += 1
    for _, i in sorted(scores):
        if i in chosen:
            continue
        head = heading_of[i]
        head_index = next((j for j in range(i, -1, -1) if lines[j] == head), None) if head else None
        extra = len(head) + 1 if head_index is not None and head_index not in chosen else 0
        room = limit - used - extra - 2
        if room < 80:
            break
        if extra:
            chosen[head_index] = head
            used += extra
        piece = _matching_sentences(lines[i], stems)[:room]
        chosen[i] = piece
        used += len(piece) + 2
    out, last = [], None
    for i in sorted(chosen):
        if last is not None and i != last + 1:
            out.append("...")
        out.append(chosen[i])
        last = i
    return "\n".join(out)[:limit]


# Recently read articles (whole plain text), shared by every lookup in this program. Keyed by file, size, date
# and title, so a replaced file is never answered from the cache.
CACHE_ARTICLES = 32
_ARTICLE_CACHE = {}

# ISO 639-3 codes (what .zim files store) for the languages Kiwix publishes most; others are shown as the code.
LANGUAGES = {
    "eng": "English", "fra": "French", "deu": "German", "spa": "Spanish", "por": "Portuguese", "ita": "Italian",
    "rus": "Russian", "jpn": "Japanese", "zho": "Chinese", "kor": "Korean", "ara": "Arabic", "nld": "Dutch",
    "pol": "Polish", "tur": "Turkish", "swe": "Swedish", "ukr": "Ukrainian", "ces": "Czech", "hin": "Hindi",
    "ind": "Indonesian", "vie": "Vietnamese", "fas": "Persian", "heb": "Hebrew", "ell": "Greek", "hun": "Hungarian",
    "fin": "Finnish", "dan": "Danish", "nor": "Norwegian", "nob": "Norwegian", "ron": "Romanian", "cat": "Catalan",
    "tha": "Thai", "ben": "Bengali", "msa": "Malay", "srp": "Serbian", "hrv": "Croatian", "bul": "Bulgarian",
}


def reader_folder():
    """Where `garlic-queue wiki get-reader` puts libzim: a `libs` folder next to garlic-queue's settings (inside
    the portable folder, so it moves with it), one subfolder per system so a folder moved to another computer
    never loads the wrong one."""
    from . import config
    home = config.app_home() or config.default_data_path()
    tag = f"{sys.platform}-{platform.machine().lower() or 'unknown'}"
    return Path(home) / "libs" / tag


def _import_libzim():
    """libzim's reader classes, or None. Looks in the private libs folder too."""
    folder = reader_folder()
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.append(str(folder))
    try:
        from libzim.reader import Archive
        return Archive
    except Exception:  # noqa: BLE001 - not installed, or built for another Python/system: use the built-in reader
        return None


def libzim_installed():
    return _import_libzim() is not None


class _LibzimBook:
    """libzim, behind the small interface ZimWiki uses."""
    name = "libzim"

    def __init__(self, archive):
        self.a = archive

    def article(self, title):
        archive = self.a
        for candidate in (title.replace(" ", "_"), title, "A/" + title.replace(" ", "_")):
            try:
                return self._read(archive.get_entry_by_path(candidate))
            except KeyError:
                continue
        try:
            return self._read(archive.get_entry_by_title(title))
        except KeyError:
            pass
        for path, _ in self.suggest(title, 1):    # different capitalization, "the", ...
            try:
                return self._read(archive.get_entry_by_path(path))
            except KeyError:
                break
        return None

    @staticmethod
    def _read(entry):
        for _ in range(10):  # follow a few redirects (e.g. "USA" -> "United States"), like zimfile.resolve
            if not getattr(entry, "is_redirect", False):
                break
            entry = entry.get_redirect_entry()
        item = entry.get_item()
        mime = str(getattr(item, "mimetype", "text/html") or "text/html")
        if not mime.startswith("text/"):
            raise LookupError(f"that entry is a {mime}, not an article")
        return getattr(entry, "title", ""), bytes(item.content).decode("utf-8", "replace")

    def suggest(self, text, limit):
        try:
            from libzim.suggestion import SuggestionSearcher
            results = SuggestionSearcher(self.a).suggest(text).get_results(0, limit)
        except Exception:  # noqa: BLE001 - older archives or libzim builds may lack suggestions
            return []
        out = []
        for path in results:
            try:
                out.append((path, self.a.get_entry_by_path(path).title))
            except KeyError:
                continue
        return out

    def metadata(self, name):
        try:
            return bytes(self.a.get_metadata(name)).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return None

    def sample(self):
        """Some article's content, to prove articles can be read."""
        try:
            entry = self.a.main_entry
        except Exception:  # noqa: BLE001 - files without a main page
            entry = self.a.get_random_entry()
        return self._read(entry)[1][:200]

    def facts(self):
        return {name: getattr(self.a, name, "?") for name in
                ("article_count", "all_entry_count", "has_title_index", "has_fulltext_index")}


class _BuiltinBook:
    """garlic-queue's own reader (zimfile.py), behind the same interface."""
    name = "built-in reader"

    def __init__(self, zim):
        self.z = zim

    def article(self, title):
        return self.z.article(title)

    def suggest(self, text, limit):
        return self.z.suggest(text, limit)

    def metadata(self, name):
        return self.z.metadata(name)

    def sample(self):
        return self.z.sample()[:200]

    def facts(self):
        return {"article_count": self.z.article_count(), "all_entry_count": self.z.entry_count,
                "has_title_index": self.z.has_title_index(), "has_fulltext_index": False}


class ZimWiki:
    def __init__(self, zim_path, max_chars=4000):
        self.path = Path(zim_path).expanduser() if zim_path else None
        self.max_chars = max_chars
        self._book = None

    def _open(self):
        if self._book is not None:
            return self._book
        if not self.path:
            raise LookupError("no .zim file configured")
        if not zimfile.zim_exists(self.path):
            raise LookupError(f"the .zim file isn't at {self.path} any more (moved or deleted?); "
                              "run garlic-queue wiki use with its new location")
        Archive, libzim_problem = _import_libzim(), None
        if Archive is not None:
            try:
                self._book = _LibzimBook(Archive(str(self.path)))
                return self._book
            except Exception as e:  # noqa: BLE001 - libzim raises RuntimeError for files it can't read
                libzim_problem = type(e).__name__
        try:                     # the built-in reader: no package needed, and any file name works
            self._book = _BuiltinBook(zimfile.ZimFile(self.path))
            return self._book
        except zimfile.ZimFormatError as e:
            raise LookupError(f"could not open the .zim file: {e}") from None
        except OSError as e:
            raise LookupError(f"could not open the .zim file ({libzim_problem or type(e).__name__})") from None

    def full_text(self, title):
        """The whole article as plain text. Raises LookupError when not available. Recent articles are kept in a
        small cache, so asking again (in this question or the next) costs nothing."""
        title = clean_title(title)
        if not title:
            raise LookupError("empty title")
        key = self._cache_key(title)
        if key in _ARTICLE_CACHE:
            _ARTICLE_CACHE[key] = _ARTICLE_CACHE.pop(key)       # most recently used goes last
            return _ARTICLE_CACHE[key]
        try:
            found = self._open().article(title)
        except LookupError:
            raise
        except zimfile.ZimFormatError as e:
            raise LookupError(str(e)) from None
        except Exception as e:  # noqa: BLE001 - a damaged entry must not crash a question
            raise LookupError(f"could not read that article ({type(e).__name__})") from None
        if not found:
            raise LookupError("not found")
        text = html_to_text(found[1])
        if key:
            _ARTICLE_CACHE[key] = text
            while len(_ARTICLE_CACHE) > CACHE_ARTICLES:
                _ARTICLE_CACHE.pop(next(iter(_ARTICLE_CACHE)))
        return text

    def _cache_key(self, title):
        try:
            stat = self.path.stat() if self.path.is_file() else zimfile.part_paths(self.path)[0].stat()
            return str(self.path), stat.st_size, stat.st_mtime_ns, title
        except (OSError, IndexError, AttributeError):
            return None

    def get(self, title, focus="", limit=None):
        """Plain text of the article, cut to `limit` (default max_chars). With `focus` (a few words on what's
        needed), the start of the article plus the parts that match. Raises LookupError when not available."""
        return focused_excerpt(self.full_text(title), focus, limit or self.max_chars)

    def get_any(self):
        """The start of some article (the main page when there is one), to check that articles can be read here.
        Raises LookupError with the reason when they can't."""
        try:
            return self._open().sample()
        except LookupError:
            raise
        except zimfile.ZimFormatError as e:
            raise LookupError(str(e)) from None
        except Exception as e:  # noqa: BLE001
            raise LookupError(f"could not read an article ({type(e).__name__})") from None

    def suggest(self, text, limit=10):
        """Article titles similar to text, as (path, title) pairs. Empty when there are none or the file can't
        be read."""
        try:
            return self._open().suggest(clean_title(text), limit)
        except Exception:  # noqa: BLE001 - suggestions are a nicety: never an error
            return []

    def close_titles(self, title, limit=5):
        """Titles like `title`, for a miss: its own suggestions, else titles that start like its first letters
        (catches typos such as "Moom")."""
        title = clean_title(title)
        for end in range(len(title), 2, -1):
            found = [t for _, t in self.suggest(title[:end], limit)]
            if found:
                return found
            if end < len(title) - 4:                     # more than a few letters off: not a typo
                break
        return []

    def language(self):
        """The encyclopedia's language in English words ("German"), "" when unknown. Never raises."""
        try:
            codes = (self._open().metadata("Language") or "").split(",")
        except Exception:  # noqa: BLE001
            return ""
        code = codes[0].strip().lower()
        return LANGUAGES.get(code, code)

    def info(self):
        """A few facts for `garlic-queue wiki check`."""
        book = self._open()
        parts = zimfile.part_paths(self.path)
        facts = {"file": str(self.path), "size_mb": round(sum(p.stat().st_size for p in parts) / 1_000_000),
                 "reader": book.name, "language": self.language()}
        try:
            facts.update(book.facts())
        except Exception:  # noqa: BLE001
            pass
        try:
            title = book.metadata("Title")
        except Exception:  # noqa: BLE001 - e.g. compressed with something this computer can't read yet
            title = None
        if title:
            facts["title"] = title
        return facts

    def excerpt_for_model(self, title, focus="", limit=None, fallback_focus=""):
        name = clean_title(title) + (f" | {focus}" if focus else "")
        try:
            return f"WIKI_RESULT for {name!r}:\n\n{self.get(title, focus or fallback_focus[:400], limit)}"
        except LookupError as e:
            # The model never sees where the file is: the reason without the path.
            reason = str(e).replace(str(self.path), "its saved place") if self.path else str(e)
            if reason == "not found":
                close = self.close_titles(title)
                if close:          # saves a turn: the model can ask for the right title straight away
                    return f"WIKI_RESULT for {name!r}: no article with that title. Close titles: " + \
                        "; ".join(close)
            return f"WIKI_RESULT for {name!r}: unavailable ({reason}). Answer without it."


def wiki_ready(settings):
    """True when an encyclopedia file is set and there (libzim itself is checked on the first lookup)."""
    return bool(getattr(settings, "wiki_zim", "")) and zimfile.zim_exists(settings.wiki_path)


class WikiHelper:
    """The offline wiki as a helper for askloop.ask_with_helpers. One request may name up to MAX_AT_ONCE
    articles, each with what's needed from it, so a question about two things takes one round trip, not two."""
    word = "WIKI_LOOKUP"
    none_left = "No lookups are left. Answer the question now."
    takes_room = True            # askloop passes the room left, so several articles share it fairly

    def __init__(self, wiki, rounds=3):
        self.wiki, self.rounds = wiki, rounds
        self.given = set()       # (title, focus) already sent in this question
        self.question = ""       # set by askloop: the focus when the model names none

    def _language_note(self):
        """For an encyclopedia that isn't in English: the model must ask for titles in its language."""
        language = self.wiki.language() if hasattr(self.wiki, "language") else ""
        if not language or language == "English":
            return ""
        return f" The encyclopedia is in {language}: use article titles in {language}."

    def prompt(self):
        return SYSTEM_PROMPT.format(rounds=self.rounds, at_once=MAX_AT_ONCE) + self._language_note()

    def describe(self):
        return (f"`WIKI_LOOKUP: <article title> | <what you need>` gives that part of the article from an offline "
                f"encyclopedia; up to {MAX_AT_ONCE} at once, separated by `;` (at most {self.rounds} times)."
                f"{self._language_note()}")

    @staticmethod
    def find(answer):
        return find_lookup(answer)

    @staticmethod
    def line(request):
        return f"WIKI_LOOKUP: {request}"

    @staticmethod
    def label(request):
        return request

    def run(self, request, room=None):
        wanted = parse_request(request)
        if not wanted:
            return "WIKI_RESULT: no article title in that request."
        per = getattr(self.wiki, "max_chars", 4000)
        if room:
            per = min(per, max(200, room // len(wanted) - 80))
        results = []
        for title, focus in wanted:
            if (title, focus) in self.given:
                results.append(f"WIKI_RESULT for {title!r}: already given above.")
                continue
            self.given.add((title, focus))
            if hasattr(self.wiki, "max_chars"):
                # No focus named: the question's own words pick the parts of the article that matter.
                results.append(self.wiki.excerpt_for_model(title, focus, per, fallback_focus=self.question))
            else:                                  # a minimal wiki object: title only
                results.append(self.wiki.excerpt_for_model(title))
        return "\n\n".join(results)


def ask_with_wiki(chat, question, wiki, rounds=3, max_tokens=None, budget_chars=0, system="", on_lookup=None):
    """chat(messages, max_tokens) -> (answer, seconds). Returns (answer, total_seconds, lookups).

    budget_chars: how many characters the whole conversation may reach (0 = no check); see
    askloop.ask_with_helpers, which does the work."""
    answer, seconds, uses = ask_with_helpers(
        chat, question, [WikiHelper(wiki, rounds)], max_tokens=max_tokens, budget_chars=budget_chars, system=system,
        on_use=(lambda word, title: on_lookup(title)) if on_lookup else None)
    return answer, seconds, uses.get(WikiHelper.word, 0)
