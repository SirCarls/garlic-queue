"""Optional offline-wiki plugin: look up articles in a local .zim file (Kiwix format), read-only.

Works with nothing installed: garlic-queue uses the libzim package when it's there (or was put in garlic-queue's own
`libs` folder by `garlic-queue wiki get-reader`), and its own reader (zimfile.py, standard library only) otherwise
or when libzim can't open the file. Tuned for small local LLMs: clean HTML stripping (no nav/footer/[edit]/References
clutter), forgiving title resolution, word-boundary truncation, and thread-safe caching.
"""
import html
import platform
import re
import sys
import threading
from pathlib import Path

from . import zimfile
from .askloop import ask_with_helpers

LOOKUP_LINE = re.compile(r"WIKI_LOOKUP:\s*(.{1,200})")
# Tolerant of small local LLMs: accepts optional markdown bold/backticks/bullets/brackets on its own line.
LOOKUP_ANYWHERE = re.compile(
    r"(?im)^[\s>*`_\-\[]*wiki_lookup\s*[*`_\]]*\s*[:=]\s*[*`_\"']*\s*(.+?)\s*[*`_\"'\]]*\s*$"
)
MAX_AT_ONCE = 3


def find_lookup(answer):
    """The request the model made (one or more titles, each maybe with `| what it needs`), or None."""
    if not answer or not answer.strip():
        return None
    # Strip optional code fences so ```\nWIKI_LOOKUP: Mars\n``` is recognized cleanly
    cleaned = re.sub(r"(?m)^\s*```[a-zA-Z0-9_-]*\s*$", "", answer)
    m = LOOKUP_ANYWHERE.search(cleaned)
    if not m:
        return None
    request = "; ".join(f"{t} | {f}" if f else t for t, f in parse_request(m.group(1)))
    return request or None


def parse_request(text):
    """[(title, focus), ...] from "Moon | distance; Earth | radius" (at most MAX_AT_ONCE; focus may be "")."""
    out = []
    for part in text.strip("`*_\"'[]() ").split(";"):
        title, _, focus = part.partition("|")
        title, focus = clean_title(title), clean_title(focus)
        if title and (title, focus) not in out:
            out.append((title, focus))
    return out[:MAX_AT_ONCE]


TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"[ \t]+")
BOILERPLATE_HEADINGS = frozenset({
    "references", "external links", "see also", "further reading", "bibliography",
    "notes", "notes and references", "sources", "citations", "footnotes",
})

# Concise prompt tuned for small (1B-8B) local LLMs with small context windows.
SYSTEM_PROMPT = (
    "You have an offline encyclopedia. To look up a fact, reply ONLY with one line:\n"
    "WIKI_LOOKUP: Article Title | topic needed\n"
    "Example: WIKI_LOOKUP: Moon | distance; Earth | radius\n"
    "Rules: at most {at_once} articles per line, at most {rounds} lookups total. "
    "If you already know the answer, just answer directly without WIKI_LOOKUP."
)

STOP_WORDS = set("""a an and are as at be by for from has have how in into is it its of on or that the this to was
what when where which who why with about many much does did do were been being will would could should""".split())


def clean_title(title):
    title = "".join(c if c.isprintable() else " " for c in str(title or ""))
    title = " ".join(title.split())[:200].strip("<>\"'`[]")
    # Small LLMs often append trailing sentence punctuation to a title
    title = re.sub(r"[?!.,;:]+$", "", title).strip()
    return title


def _title_variants(title):
    """Reasonable casing/separator variants for case-sensitive ZIM lookups."""
    base = clean_title(title)
    if not base:
        return []
    spaced = base.replace("_", " ")
    under = spaced.replace(" ", "_")
    cap_spaced = spaced[0].upper() + spaced[1:] if len(spaced) > 1 else spaced.upper()
    cap_under = cap_spaced.replace(" ", "_")
    title_spaced = spaced.title()
    title_under = title_spaced.replace(" ", "_")
    seen, out = set(), []
    for cand in (under, spaced, cap_under, cap_spaced, title_under, title_spaced,
                 "A/" + under, "A/" + cap_under, "A/" + title_under):
        if cand and cand not in seen:
            seen.add(cand)
            out.append(cand)
    return out


def html_to_text(page):
    """Plain text of an article: clean paragraphs/lists/tables, headings as `## Heading`, no scripts/nav/footer/edit noise."""
    page = re.sub(r"<!--.*?-->", " ", page, flags=re.DOTALL)
    page = re.sub(r"(?is)<(script|style|sup|nav|aside|footer|noscript)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<h[1-6]\b[^>]*>", "\n## ", page)
    page = re.sub(r"(?i)</t[dh]>", " | ", page)
    page = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>|</tr>|</div>|</dd>|</dt>|</caption>", "\n", page)
    text = html.unescape(TAG.sub(" ", page))
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\[\s*edit\s*\]", "", line, flags=re.I)
        line = SPACE.sub(" ", line).strip(" |")
        if line and line != "##":
            lines.append(line)
    return "\n".join(lines)


def _trim_words(text, limit):
    """Cuts text to at most limit characters without slicing the middle of a word when possible."""
    if len(text) <= limit:
        return text
    if limit <= 16:
        return text[:limit]
    cut = text[:limit]
    sp = cut.rfind(" ")
    return cut[:sp].rstrip(" ,;:-") if sp >= limit * 2 // 3 else cut


def focus_stems(focus):
    words = [w for w in re.findall(r"\w+", focus.lower()) if len(w) >= 3 and w not in STOP_WORDS]
    return [w[:5] if len(w) > 5 else w for w in dict.fromkeys(words)]


def _matching_sentences(line, stems):
    if len(line) <= 300:
        return line
    sentences = re.split(r"(?<=[.!?])\s+", line)
    keep = [s for s in sentences if any(stem in s.lower() for stem in stems)]
    return " ... ".join(keep) if keep else _trim_words(line, 300)


def _strip_boilerplate_tail(lines):
    """Drops trailing References / External links / See also sections so local LLM tokens aren't wasted."""
    out = []
    skip = False
    for line in lines:
        if line.startswith("## "):
            heading = line[3:].strip().lower()
            skip = heading in BOILERPLATE_HEADINGS
        if not skip:
            out.append(line)
    return out or lines


def focused_excerpt(text, focus, limit):
    """The start of the article plus the lines that best match `focus` (with section headings), in order,
    within `limit` characters. Boilerplate Reference/External Links sections are filtered out."""
    lines = _strip_boilerplate_tail(text.split("\n"))
    clean_text = "\n".join(lines)
    stems = focus_stems(focus or "")
    if not stems or len(clean_text) <= limit:
        return _trim_words(clean_text, limit)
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
        score = sum(s in low for s in stems) + 0.75 * sum(s in head for s in stems)
        if score:
            scores.append((-score, i))
    if not scores:
        return _trim_words(clean_text, limit)
    lead_room = min(limit // 4, 480)
    chosen, used, i = {}, 0, 0
    while i < len(lines) and used < lead_room:
        piece = _trim_words(lines[i], lead_room - used)
        if not piece:
            break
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
        piece = _trim_words(_matching_sentences(lines[i], stems), room)
        chosen[i] = piece
        used += len(piece) + 2
    out, last = [], None
    for i in sorted(chosen):
        if last is not None and i != last + 1:
            out.append("...")
        out.append(chosen[i])
        last = i
    return _trim_words("\n".join(out), limit)


CACHE_ARTICLES = 32
_ARTICLE_CACHE = {}
_CACHE_LOCK = threading.Lock()

LANGUAGES = {
    "eng": "English", "fra": "French", "deu": "German", "spa": "Spanish", "por": "Portuguese", "ita": "Italian",
    "rus": "Russian", "jpn": "Japanese", "zho": "Chinese", "kor": "Korean", "ara": "Arabic", "nld": "Dutch",
    "pol": "Polish", "tur": "Turkish", "swe": "Swedish", "ukr": "Ukrainian", "ces": "Czech", "hin": "Hindi",
    "ind": "Indonesian", "vie": "Vietnamese", "fas": "Persian", "heb": "Hebrew", "ell": "Greek", "hun": "Hungarian",
    "fin": "Finnish", "dan": "Danish", "nor": "Norwegian", "nob": "Norwegian", "ron": "Romanian", "cat": "Catalan",
    "tha": "Thai", "ben": "Bengali", "msa": "Malay", "srp": "Serbian", "hrv": "Croatian", "bul": "Bulgarian",
}


def reader_folder():
    from . import config
    home = config.app_home() or config.default_data_path()
    tag = f"{sys.platform}-{platform.machine().lower() or 'unknown'}"
    return Path(home) / "libs" / tag


def _import_libzim():
    folder = reader_folder()
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.append(str(folder))
    try:
        from libzim.reader import Archive
        return Archive
    except Exception:  # noqa: BLE001
        return None


def libzim_installed():
    return _import_libzim() is not None


class _LibzimBook:
    name = "libzim"

    def __init__(self, archive):
        self.a = archive

    def article(self, title):
        archive = self.a
        for candidate in _title_variants(title):
            try:
                return self._read(archive.get_entry_by_path(candidate))
            except (KeyError, LookupError):
                continue
        for candidate in (title, title.replace("_", " "), title.capitalize(), title.title()):
            try:
                return self._read(archive.get_entry_by_title(candidate))
            except (KeyError, LookupError):
                continue
        for path, _ in self.suggest(title, 3):
            try:
                return self._read(archive.get_entry_by_path(path))
            except (KeyError, LookupError):
                continue
        return None

    @staticmethod
    def _read(entry):
        for _ in range(10):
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
        except Exception:  # noqa: BLE001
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
        try:
            entry = self.a.main_entry
        except Exception:  # noqa: BLE001
            entry = self.a.get_random_entry()
        return self._read(entry)[1][:200]

    def facts(self):
        return {name: getattr(self.a, name, "?") for name in
                ("article_count", "all_entry_count", "has_title_index", "has_fulltext_index")}


class _BuiltinBook:
    name = "built-in reader"

    def __init__(self, zim):
        self.z = zim

    def article(self, title):
        for cand in _title_variants(title):
            hit = self.z.article(cand)
            if hit:
                return hit
        return None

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
                              "choose its new location in Connect or run garlic-queue wiki use")
        Archive, libzim_problem = _import_libzim(), None
        if Archive is not None:
            try:
                self._book = _LibzimBook(Archive(str(self.path)))
                return self._book
            except Exception as e:  # noqa: BLE001
                libzim_problem = type(e).__name__
        try:
            self._book = _BuiltinBook(zimfile.ZimFile(self.path))
            return self._book
        except zimfile.ZimFormatError as e:
            raise LookupError(f"could not open the .zim file: {e}") from None
        except OSError as e:
            raise LookupError(f"could not open the .zim file ({libzim_problem or type(e).__name__})") from None

    def full_text(self, title):
        title = clean_title(title)
        if not title:
            raise LookupError("empty title")
        key = self._cache_key(title.lower())
        with _CACHE_LOCK:
            if key and key in _ARTICLE_CACHE:
                _ARTICLE_CACHE[key] = _ARTICLE_CACHE.pop(key)
                return _ARTICLE_CACHE[key]
        try:
            found = self._open().article(title)
        except LookupError:
            raise
        except zimfile.ZimFormatError as e:
            raise LookupError(str(e)) from None
        except Exception as e:  # noqa: BLE001
            raise LookupError(f"could not read that article ({type(e).__name__})") from None
        if not found:
            raise LookupError("not found")
        text = html_to_text(found[1])
        if key:
            with _CACHE_LOCK:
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
        return focused_excerpt(self.full_text(title), focus, limit or self.max_chars)

    def get_any(self):
        try:
            return self._open().sample()
        except LookupError:
            raise
        except zimfile.ZimFormatError as e:
            raise LookupError(str(e)) from None
        except Exception as e:  # noqa: BLE001
            raise LookupError(f"could not read an article ({type(e).__name__})") from None

    def suggest(self, text, limit=10):
        try:
            return self._open().suggest(clean_title(text), limit)
        except Exception:  # noqa: BLE001
            return []

    def close_titles(self, title, limit=5):
        title = clean_title(title)
        for end in range(len(title), 2, -1):
            found = [t for _, t in self.suggest(title[:end], limit)]
            if found:
                return found
            if end < len(title) - 4:
                break
        return []

    def language(self):
        try:
            codes = (self._open().metadata("Language") or "").split(",")
        except Exception:  # noqa: BLE001
            return ""
        code = codes[0].strip().lower()
        return LANGUAGES.get(code, code)

    def info(self):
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
        except Exception:  # noqa: BLE001
            title = None
        if title:
            facts["title"] = title
        return facts

    def excerpt_for_model(self, title, focus="", limit=None, fallback_focus=""):
        name = clean_title(title) + (f" | {focus}" if focus else "")
        try:
            return f"WIKI_RESULT for {name!r}:\n\n{self.get(title, focus or fallback_focus[:400], limit)}"
        except LookupError as e:
            reason = str(e).replace(str(self.path), "its saved place") if self.path else str(e)
            if reason == "not found":
                close = self.close_titles(title)
                if close:
                    return f"WIKI_RESULT for {name!r}: no article with that title. Close titles: " + "; ".join(close)
            return f"WIKI_RESULT for {name!r}: unavailable ({reason}). Answer without it."


def wiki_ready(settings):
    if getattr(settings, "wiki_zim", ""):
        from . import zim_manager
        resolved, _, _ = zim_manager.resolve_zim_location(settings.wiki_zim, base_dir=getattr(settings, "base_dir", ""))
        if resolved and zim_manager.path_reachable_quickly(resolved, timeout_s=2.0)[0] and zimfile.zim_exists(resolved):
            return True
    if getattr(settings, "wiki_dirs", None):
        from . import zim_manager
        return bool(zim_manager.discover_zims(settings, include_gvfs=False))
    return False


class MultiZimWiki:
    """Routes lookups cleanly across multiple ZIM corpora (Wikipedia + StackOverflow/StackExchange)."""

    def __init__(self, entries, max_chars=4000):
        self.entries = list(entries)
        self.max_chars = max_chars
        self._books = {}
        self.path = Path(self.entries[0].path) if self.entries else None

    def _book_for(self, entry):
        if entry.path not in self._books:
            self._books[entry.path] = ZimWiki(entry.path, self.max_chars)
        return self._books[entry.path]

    def _ordered_entries(self, title, focus=""):
        hint = f"{title} {focus}".lower()
        prefer_so = any(k in hint for k in ("stackoverflow", "so:", "error ", "c++", "win32", "segfault", "memcpy"))
        if prefer_so:
            so = [e for e in self.entries if e.corpus in ("stackoverflow", "stackexchange")]
            rest = [e for e in self.entries if e not in so]
            return so + rest
        wiki = [e for e in self.entries if e.corpus == "wikipedia"]
        rest = [e for e in self.entries if e not in wiki]
        return wiki + rest

    def language(self):
        return self._book_for(self.entries[0]).language() if self.entries else ""

    def get(self, title, focus="", limit=None):
        clean_t = re.sub(r"^(?:so|wiki)\s*:\s*", "", str(title or ""), flags=re.I).strip()
        last_err = None
        for entry in self._ordered_entries(title, focus):
            try:
                return self._book_for(entry).get(clean_t, focus, limit)
            except LookupError as e:
                last_err = e
        raise last_err or LookupError("not found")

    def info(self):
        if not self.entries:
            raise LookupError("no .zim file configured")
        first = dict(self._book_for(self.entries[0]).info())
        first["archive_count"] = len(self.entries)
        return first

    def suggest(self, text, limit=10):
        seen = set()
        out = []
        for entry in self.entries[:5]:
            try:
                pairs = self._book_for(entry).suggest(text, limit)
            except Exception:  # noqa: BLE001
                continue
            for pair in pairs:
                key = str(pair[1] if len(pair) > 1 else pair[0]).lower()
                if key not in seen:
                    seen.add(key)
                    out.append(pair)
                if len(out) >= limit:
                    return out
        return out[:limit]

    def close_titles(self, title, limit=5):
        clean_t = re.sub(r"^(?:so|wiki)\s*:\s*", "", str(title or ""), flags=re.I).strip()
        out = []
        for entry in self._ordered_entries(title)[:3]:
            for t in self._book_for(entry).close_titles(clean_t, limit):
                if t not in out:
                    out.append(t)
        return out[:limit]

    def excerpt_for_model(self, title, focus="", limit=None, fallback_focus=""):
        name = clean_title(title) + (f" | {focus}" if focus else "")
        try:
            return f"WIKI_RESULT for {name!r}:\n\n{self.get(title, focus or fallback_focus[:400], limit)}"
        except LookupError as e:
            close = self.close_titles(title)
            if close:
                return f"WIKI_RESULT for {name!r}: no article with that title. Close titles: " + "; ".join(close)
            return f"WIKI_RESULT for {name!r}: unavailable ({e}). Answer without it."


def open_multi_wiki(settings):
    """Open configured single .zim OR multi-corpus (Wikipedia + StackOverflow + SMB/GVFS) reader."""
    from . import zim_manager
    entries = zim_manager.discover_zims(settings, include_gvfs=True)
    if len(entries) == 1:
        return ZimWiki(entries[0].path, settings.wiki_max_chars)
    if len(entries) > 1:
        return MultiZimWiki(entries, settings.wiki_max_chars)
    resolved = settings.wiki_path
    if getattr(settings, "wiki_zim", ""):
        resolved = zim_manager.resolve_zim_location(settings.wiki_zim, base_dir=getattr(settings, "base_dir", ""))[0]
    return ZimWiki(resolved, settings.wiki_max_chars)


class WikiHelper:
    word = "WIKI_LOOKUP"
    none_left = "No lookups are left. Answer the question now."
    takes_room = True

    def __init__(self, wiki, rounds=3):
        self.wiki, self.rounds = wiki, rounds
        self.given = set()
        self.question = ""

    def _language_note(self):
        language = self.wiki.language() if hasattr(self.wiki, "language") else ""
        if not language or language == "English":
            return ""
        return f" The encyclopedia is in {language}: use article titles in {language}."

    def prompt(self):
        return SYSTEM_PROMPT.format(rounds=self.rounds, at_once=MAX_AT_ONCE) + self._language_note()

    def describe(self):
        return (f"`WIKI_LOOKUP: <Article Title> | <topic>` reads that part of an offline encyclopedia article "
                f"(up to {MAX_AT_ONCE} separated by `;`, max {self.rounds} lookups).{self._language_note()}")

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
            key = (title.lower(), focus.lower())
            if key in self.given:
                results.append(f"WIKI_RESULT for {title!r}: already given above. Use it to answer now.")
                continue
            self.given.add(key)
            if hasattr(self.wiki, "max_chars"):
                results.append(self.wiki.excerpt_for_model(title, focus, per, fallback_focus=self.question))
            else:
                results.append(self.wiki.excerpt_for_model(title))
        return "\n\n".join(results)


def ask_with_wiki(chat, question, wiki, rounds=3, max_tokens=None, budget_chars=0, system="", on_lookup=None):
    answer, seconds, uses = ask_with_helpers(
        chat, question, [WikiHelper(wiki, rounds)], max_tokens=max_tokens, budget_chars=budget_chars, system=system,
        on_use=(lambda word, title: on_lookup(title)) if on_lookup else None)
    return answer, seconds, uses.get(WikiHelper.word, 0)
