r"""Offline Multi-Language ZIM Broker (Wikipedia + StackOverflow) & Host Clarification Loop.

Solves four critical challenges:
1. User-configurable `.zim` directories (local, USB, SMB/UNC network drives `\\server\share\zims`, NFS/CIFS)
   with 3-second bounded timeout so sleeping/disconnected network drives NEVER hang.
2. Multi-language & changing index filenames (`wikipedia_en_all_nopic_2026-09.zim`, split `.zimaa/.zimab`),
   always preferring newest dated dumps over undated files and invalidating cache on `(path, mtime_ns, size)`.
3. HTML boilerplate stripping (preserving useful opcode/spec tables while dropping navbox/footer chrome)
   + tight <=900-char excerpt budgeting for small local LLMs.
4. Scrubs all `.zim` paths before returning text to LLMs. (For strict PS4 Wikipedia-only relay, use
   `garlic_suite.knowledge.ps4_wiki_relay.Ps4GarlicWikiRelay`.)
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
import html
import json
import os
import re
import threading
from dataclasses import dataclass, asdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.knowledge.zim_reader import PureZimArchive


_ZIM_META_RE = re.compile(
    r"^(?P<corpus>wikipedia|stackoverflow\.com|reverseengineering\.stackexchange\.com|gamedev\.stackexchange\.com|superuser\.com|askubuntu\.com|[a-z0-9._-]+)"
    r"_(?P<lang>[a-z]{2,3})_(?P<flavor>[a-z0-9_-]+?)(?:_(?P<date>\d{4}-\d{2}))?\.zim(?:[a-z]{2})?$",
    re.IGNORECASE,
)
_PATH_SCRUB_RE = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s\"']*?\.zim(?:[a-z]{2})?", re.IGNORECASE)

PS4_GARLIC_LLM_CLARIFICATION_PROMPT = """You are an offline assistant running on a PlayStation 4. You have NO internet and CANNOT see local files or .zim encyclopedias directly.
If you are unsure of an exact hardware fact, instruction rule, C++/API detail, or definition, DO NOT GUESS.
Instead, reply with ONE compact request line and stop:
- NEED_WIKI: <exact topic> [lang=en]
- NEED_SO: <short programming/error query>
- NEED_CLARIFY: <one short question for the human user>
Wait for the host to inject [HOST_FACT] or [USER_CLARIFICATION], then give your concise final answer."""

_REQUEST_RE = re.compile(
    r"^(NEED_WIKI|NEED_SO|NEED_CLARIFY)\s*:\s*(.+?)(?:\s+\[lang=([a-z]{2,3})\])?\s*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass
class ZimCatalogEntry:
    corpus: str  # wikipedia | stackoverflow | stackexchange | other
    lang: str
    flavor: str
    date_tag: str
    path: str
    is_split_archive: bool
    is_network_drive: bool


class _CompactHtmlStripper(HTMLParser):
    SKIP_TAGS = frozenset({"script", "style", "nav", "aside", "footer", "noscript", "sup"})
    SKIP_TABLE_CLASSES = ("navbox", "vertical-navbox", "mbox", "ambox", "ombox", "tmbox", "metadata", "sistersitebox")
    BOILERPLATE_HEADINGS = frozenset({"references", "external links", "see also", "further reading", "notes", "sources"})

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._skip_table_depth = 0
        self._in_heading = False
        self._heading_buf: list[str] = []
        self._stop_boilerplate = False
        self.lines: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif t == "table":
            cls = ""
            for k, v in attrs:
                if k.lower() == "class" and v:
                    cls = v.lower()
                    break
            if self._skip_table_depth > 0 or any(bad in cls for bad in self.SKIP_TABLE_CLASSES):
                self._skip_table_depth += 1
        elif t in ("h1", "h2", "h3", "h4"):
            self._in_heading = True
            self._heading_buf.clear()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "table" and self._skip_table_depth > 0:
            self._skip_table_depth -= 1
        elif t in ("h1", "h2", "h3", "h4") and self._in_heading:
            self._in_heading = False
            heading = "".join(self._heading_buf).strip().lower()
            if heading in self.BOILERPLATE_HEADINGS:
                self._stop_boilerplate = True
            elif not self._stop_boilerplate and heading:
                self.lines.append(f"## {heading}")

    def handle_data(self, data: str) -> None:
        if self._stop_boilerplate or self._skip_depth > 0 or self._skip_table_depth > 0:
            return
        if self._in_heading:
            self._heading_buf.append(data)
            return
        clean = " ".join(html.unescape(data).split())
        if clean:
            self.lines.append(clean)


class ZimKnowledgeBroker:
    """Discovers multi-language Wikipedia & StackOverflow ZIMs across arbitrary local/network paths."""

    MAX_CACHE_ENTRIES = 256

    def __init__(self, search_paths: list[str | Path] | None = None, *, max_excerpt_chars: int = 900) -> None:
        self.resolver = PathSafetyResolver()
        self.search_paths = [str(p) for p in (search_paths or [])]
        self.max_excerpt_chars = max(200, max_excerpt_chars)
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, int, int, str], dict[str, Any]] = OrderedDict()
        self.catalog: list[ZimCatalogEntry] = []

    def add_search_path(self, raw_path: str | Path) -> dict[str, Any]:
        info = self.resolver.normalize(raw_path)
        if info["normalized"] and info["normalized"] not in self.search_paths:
            self.search_paths.append(info["normalized"])
        return info

    def scan_zims(self) -> dict[str, Any]:
        """Scans configured directories safely — survives offline network shares & changing dates."""
        found: list[ZimCatalogEntry] = []
        warnings: list[str] = []
        seen_paths: set[str] = set()

        for raw in self.search_paths:
            info = self.resolver.normalize(raw)
            if not info["ok"] or not info["exists"]:
                warnings.append(f"unreachable_or_missing: {raw} ({info.get('error') or 'not found'})")
                continue
            p = Path(info["normalized"])
            candidates = [p] if p.is_file() else []
            if p.is_dir():
                try:
                    for item in sorted(p.iterdir()):
                        if item.is_file() and (item.name.lower().endswith(".zim") or item.name.lower().endswith(".zimaa")):
                            candidates.append(item)
                except OSError as exc:
                    warnings.append(f"network_or_io_scan_error: {p} ({exc})")
                    continue

            for f in candidates:
                fp = str(f)
                if fp in seen_paths:
                    continue
                seen_paths.add(fp)
                m = _ZIM_META_RE.match(f.name)
                if m:
                    raw_c = m.group("corpus").lower()
                    corpus = "stackoverflow" if "stackoverflow" in raw_c else ("wikipedia" if "wikipedia" in raw_c else raw_c)
                    lang = m.group("lang").lower()
                    flavor = m.group("flavor").lower()
                    date_tag = m.group("date") or "unknown"
                else:
                    nl = f.name.lower()
                    corpus = "stackoverflow" if "stackoverflow" in nl else ("wikipedia" if "wiki" in nl else "other")
                    lang, flavor, date_tag = "en", "custom", "unknown"
                found.append(ZimCatalogEntry(
                    corpus=corpus,
                    lang=lang,
                    flavor=flavor,
                    date_tag=date_tag,
                    path=fp,
                    is_split_archive=f.name.lower().endswith(".zimaa"),
                    is_network_drive=bool(info["is_network_share"]),
                ))

        # Sort newest dated dumps FIRST; undated "unknown" always sorts AFTER real YYYY-MM dates ("0000-00")!
        found.sort(
            key=lambda e: (e.corpus, e.lang, e.date_tag if e.date_tag != "unknown" else "0000-00"),
            reverse=True,
        )
        with self._lock:
            self.catalog = found
            self._cache.clear()
        return {"count": len(found), "entries": [asdict(e) for e in found], "warnings": warnings}

    def pick_best_zim(self, corpus: str, lang: str = "en") -> ZimCatalogEntry | None:
        c_low = corpus.lower()
        l_low = lang.lower()
        exact = [e for e in self.catalog if e.corpus == c_low and e.lang == l_low]
        if exact:
            return exact[0]
        fallback = [e for e in self.catalog if e.corpus == c_low]
        return fallback[0] if fallback else None

    def lookup_cached(self, entry: ZimCatalogEntry, query: str) -> dict[str, Any] | None:
        """Reads an article with automatic `(path, mtime_ns, size)` invalidation when SMB/local ZIMs update."""
        p = Path(entry.path)
        st = p.stat()
        ckey = (str(p), st.st_mtime_ns, st.st_size, (query or "").strip().lower())
        with self._lock:
            cached = self._cache.get(ckey)
            if cached is not None:
                self._cache.move_to_end(ckey)
                return dict(cached)
        with PureZimArchive(p) as z_arc:
            hit = z_arc.lookup(query)
        if hit is not None:
            with self._lock:
                self._cache[ckey] = dict(hit)
                while len(self._cache) > self.MAX_CACHE_ENTRIES:
                    self._cache.popitem(last=False)
        return hit

    def compact_html(self, raw_html: str, query: str = "", budget_chars: int | None = None) -> str:
        budget = budget_chars or self.max_excerpt_chars
        parser = _CompactHtmlStripper()
        parser.feed(raw_html)
        lead: list[str] = []
        matched: list[str] = []
        q_terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) >= 3]
        for idx, line in enumerate(parser.lines):
            if idx < 3:
                lead.append(line)
            elif q_terms and any(t in line.lower() for t in q_terms):
                matched.append(line)
        merged = "\n".join(lead + matched) if (lead or matched) else "\n".join(parser.lines)
        merged = _PATH_SCRUB_RE.sub("<wiki-archive>", merged)
        if len(merged) <= budget:
            return merged
        return merged[: max(40, budget - 16)].rsplit(" ", 1)[0] + " ...[truncated]"

    @staticmethod
    def parse_llm_clarification_request(llm_output: str, *, wiki_only: bool = False) -> dict[str, str] | None:
        """Detects NEED_WIKI (and optionally NEED_SO / NEED_CLARIFY) requests."""
        m = _REQUEST_RE.search(llm_output or "")
        if not m:
            return None
        kind = m.group(1).upper()
        if wiki_only and kind != "NEED_WIKI":
            return None
        return {
            "kind": kind,
            "query": m.group(2).strip(),
            "lang": (m.group(3) or "en").lower(),
        }

    def run_ps4_clarification_loop(
        self,
        user_question: str,
        llm_call: Callable[[list[dict[str, str]]], str],
        zim_fetcher: Callable[[ZimCatalogEntry, str], str] | None = None,
        *,
        max_rounds: int = 2,
        wiki_only: bool = False,
    ) -> dict[str, Any]:
        """Host-side broker allowing an offline LLM to request facts without exposing `.zim` paths."""
        messages = [
            {"role": "system", "content": PS4_GARLIC_LLM_CLARIFICATION_PROMPT},
            {"role": "user", "content": user_question},
        ]
        seen_requests: set[tuple[str, str, str]] = set()
        trace: list[dict[str, Any]] = []

        for round_idx in range(max_rounds + 1):
            reply = llm_call(messages)
            req = self.parse_llm_clarification_request(reply, wiki_only=wiki_only)
            if not req:
                return {"status": "answered", "answer": reply, "rounds": round_idx, "trace": trace}

            if req["kind"] == "NEED_CLARIFY":
                return {"status": "needs_user_clarification", "question": req["query"], "rounds": round_idx, "trace": trace}

            key = (req["kind"], req["lang"], req["query"].lower())
            if key in seen_requests or round_idx == max_rounds:
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user", "content": "[HOST_FACT] Lookup limit reached. Answer concisely with what you know and mark unknowns as Not assessed."})
                final = llm_call(messages)
                return {"status": "answered_budget_cap", "answer": final, "rounds": round_idx + 1, "trace": trace}

            seen_requests.add(key)
            corpus = "stackoverflow" if req["kind"] == "NEED_SO" else "wikipedia"
            entry = self.pick_best_zim(corpus, req["lang"])
            if not entry:
                snippet = f"[HOST_FACT] No local {corpus} ({req['lang']}) archive configured or reachable. Do not guess; state Not assessed if unsure."
            elif zim_fetcher is None:
                try:
                    hit = self.lookup_cached(entry, req["query"])
                    if hit and hit.get("html"):
                        snippet = f"[HOST_FACT corpus={corpus} title={hit['title']}]\n" + self.compact_html(hit["html"], req["query"])
                    else:
                        snippet = f"[HOST_FACT] No article matching '{req['query']}' found in {corpus}. State Not assessed if unsure."
                except Exception as exc:  # noqa: BLE001
                    snippet = f"[HOST_FACT] Archive read error ({type(exc).__name__}); treat as Not assessed."
            else:
                try:
                    raw_html = zim_fetcher(entry, req["query"])
                    snippet = f"[HOST_FACT corpus={corpus}]\n" + self.compact_html(raw_html, req["query"])
                except Exception as exc:  # noqa: BLE001
                    snippet = f"[HOST_FACT] Archive read error ({type(exc).__name__}); treat as Not assessed."

            trace.append({"round": round_idx, "request": req, "injected_chars": len(snippet)})
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": snippet})

        return {"status": "exhausted", "answer": "", "rounds": max_rounds, "trace": trace}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan multi-language Wikipedia/StackOverflow ZIMs & show clarification prompt.")
    parser.add_argument("--path", action="append", default=[], help="ZIM directory or file path (local or UNC)")
    parser.add_argument("--show-ps4-prompt", action="store_true")
    args = parser.parse_args(argv)
    broker = ZimKnowledgeBroker(args.path or ["data/zims"])
    if args.show_ps4_prompt:
        print(PS4_GARLIC_LLM_CLARIFICATION_PROMPT)
        return 0
    print(json.dumps(broker.scan_zims(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
