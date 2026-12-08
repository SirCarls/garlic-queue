"""A small built-in reader for .zim files (the offline-wiki format Kiwix makes), using only Python's standard library.

garlic-queue prefers the libzim package when it's installed. This reader is the fallback, so the encyclopedia works
on any computer with nothing installed: when libzim is missing, can't be installed (some Linux systems refuse pip
installs into their own Python), or can't open the file. It reads any ZIM file: old (version 5) and new (6.1)
layouts, any language, mini, nopic and maxi editions, and split files (name.zimaa, name.zimab, ...).

Compression: xz clusters (most older files) use Python's own lzma. zstd clusters (most files since 2021) use the
first of: Python 3.14's compression.zstd, the zstandard package, or a `zstd` program on the PATH (most Linux systems
have one). If none is there, lookups say so and suggest `garlic-queue wiki get-reader`.

The file is only ever opened for reading. Every size, offset and count read from it is checked before it is used, a
cluster is capped at 64 MB, and nothing in it is ever run. Format facts are from the openZIM specification
(https://wiki.openzim.org/wiki/ZIM_file_format); no code was copied.
"""
import bz2
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

MAGIC = 72173914                       # b"ZIM\x04" read as a little-endian number
HEADER = struct.Struct("<IHH16sIIQQQQIIQ")
NO_POSITION = 0xFFFFFFFFFFFFFFFF
MAX_CLUSTER_BYTES = 64 * 1024 * 1024   # no real cluster is near this; a bad pointer can't eat the memory
MAX_DIRENT_BYTES = 64 * 1024           # a path and a title, each at most a few hundred bytes in practice
REDIRECT, LINKTARGET, DELETED = 0xFFFF, 0xFFFE, 0xFFFD
ARTICLE_TYPES = ("text/html", "text/plain")


class ZimFormatError(Exception):
    """The file isn't a ZIM file, is damaged, or uses something this reader can't decode."""


def part_paths(path):
    """The file itself, or the parts of a split archive (name.zimaa, name.zimab, ...) for name.zim. Empty if
    neither is there."""
    path = Path(path)
    base = str(path)
    if base.lower().endswith(".zimaa"):           # the first part named directly: read all the parts
        base = base[:-2]
    elif path.is_file():
        return [path]
    parts = []
    for first in "abcdefghijklmnopqrstuvwxyz":
        for second in "abcdefghijklmnopqrstuvwxyz":
            part = Path(base + first + second)
            if not part.is_file():
                return parts
            parts.append(part)
    return parts


def zim_exists(path):
    return bool(path) and bool(part_paths(path))


class _Parts:
    """One or more files read as one, read-only."""

    def __init__(self, paths):
        self.files, self.spans, self.size = [], [], 0
        try:
            for p in paths:
                f = open(p, "rb")              # read-only; works for any file name on every system
                self.files.append(f)
                length = os.fstat(f.fileno()).st_size
                self.spans.append((self.size, self.size + length))
                self.size += length
        except OSError:
            self.close()
            raise

    def read(self, pos, size):
        if pos < 0 or size < 0 or pos + size > self.size:
            raise ZimFormatError("a position in the file points past its end (damaged or unfinished download?)")
        out = bytearray()
        for f, (start, end) in zip(self.files, self.spans):
            if pos >= end or not size:
                continue
            f.seek(pos - start)
            chunk = f.read(min(size, end - pos))
            out += chunk
            pos, size = pos + len(chunk), size - len(chunk)
        if size:
            raise ZimFormatError("the file ended early (damaged or unfinished download?)")
        return bytes(out)

    def close(self):
        for f in self.files:
            f.close()
        self.files = []

    def __del__(self):                            # a lookup's reader may simply be dropped: close its files
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def _zstd_decoder():
    """A function bytes -> bytes for zstd data, or None when this computer has nothing that decodes it."""
    try:
        from compression import zstd                                   # Python 3.14 and newer
        return lambda body: zstd.ZstdDecompressor().decompress(body, MAX_CLUSTER_BYTES)
    except ImportError:
        pass
    try:
        import io

        import zstandard                                               # an optional package, if installed
        return lambda body: zstandard.ZstdDecompressor().stream_reader(io.BytesIO(body)).read(MAX_CLUSTER_BYTES)
    except ImportError:
        pass
    program = shutil.which("zstd")
    if program:
        hidden = {"creationflags": 0x08000000} if sys.platform == "win32" else {}   # no console window flashes

        def run(body):
            done = subprocess.run([program, "-dcq"], input=body, capture_output=True, timeout=60, **hidden)
            if done.returncode != 0:
                raise ZimFormatError("a block of the file didn't decompress (damaged file?)")
            return done.stdout[:MAX_CLUSTER_BYTES]
        return run
    return None


def zstd_available():
    return _zstd_decoder() is not None


class ZimFile:
    """Read-only access to one .zim archive (or a split one). Raises ZimFormatError for anything wrong with it and
    OSError when it can't be opened."""

    def __init__(self, path):
        paths = part_paths(path)
        if not paths:
            raise FileNotFoundError(str(path))
        self.f = _Parts(paths)
        try:
            self._read_header()
        except Exception:
            self.f.close()
            raise
        self._cluster = (None, None)
        self._zstd = None

    def close(self):
        self.f.close()

    # ------------------------------------------------------------------ layout
    def _read_header(self):
        if self.f.size < HEADER.size:
            raise ZimFormatError("too small to be a .zim file")
        (magic, self.major, self.minor, _uuid, self.entry_count, self.cluster_count, self.path_ptr_pos,
         self.title_ptr_pos, self.cluster_ptr_pos, self.mime_list_pos, self.main_page, _layout,
         self.checksum_pos) = HEADER.unpack(self.f.read(0, HEADER.size))
        if magic != MAGIC:
            raise ZimFormatError("not a .zim file (it doesn't start with the ZIM marker)")
        if self.major not in (5, 6):
            raise ZimFormatError(f"ZIM version {self.major} isn't supported (5 and 6 are)")
        end = self.f.size
        if (self.path_ptr_pos + 8 * self.entry_count > end or self.cluster_ptr_pos + 8 * self.cluster_count > end
                or self.mime_list_pos >= end or not 0 < self.checksum_pos <= end):
            raise ZimFormatError("its table of contents points past the end of the file (damaged or unfinished "
                                 "download?)")
        raw = self.f.read(self.mime_list_pos, min(64 * 1024, end - self.mime_list_pos))
        self.mime_types = []
        for name in raw.split(b"\0"):
            if not name:
                break
            self.mime_types.append(name.decode("utf-8", "replace"))
        # New-layout files (6.1 and later) keep articles in namespace C; older ones in A.
        self.content_namespaces = ("C", "A") if self.minor >= 1 else ("A", "C")

    # ------------------------------------------------------------------ entries
    def entry(self, index):
        """Directory entry number `index` (entries are sorted by namespace, then path)."""
        if not 0 <= index < self.entry_count:
            raise ZimFormatError(f"entry {index} is out of range")
        (pos,) = struct.unpack("<Q", self.f.read(self.path_ptr_pos + 8 * index, 8))
        raw = self.f.read(pos, min(1024, self.f.size - pos))
        if len(raw) < 8:
            raise ZimFormatError("an entry is cut short")
        mime, _param_len, ns = struct.unpack("<HBc", raw[:4])
        fixed = 12 if mime == REDIRECT else 8 if mime in (LINKTARGET, DELETED) else 16
        if raw[fixed:].count(b"\0") < 2:          # an unusually long name: read more of it
            raw = self.f.read(pos, min(MAX_DIRENT_BYTES, self.f.size - pos))
        if len(raw) < fixed:
            raise ZimFormatError("an entry is cut short")
        rest = raw[fixed:]
        if mime == REDIRECT:
            ent = {"redirect": struct.unpack_from("<I", raw, 8)[0]}
        elif mime in (LINKTARGET, DELETED):
            ent = {"gone": True}
        else:
            cluster, blob = struct.unpack_from("<II", raw, 8)
            ent = {"cluster": cluster, "blob": blob, "mime": mime}
        parts = rest.split(b"\0", 2)
        if len(parts) < 3:
            raise ZimFormatError("an entry's name isn't terminated")
        path = parts[0].decode("utf-8", "replace")
        title = parts[1].decode("utf-8", "replace") or path
        ent.update(index=index, ns=ns.decode("latin-1"), path=path, title=title)
        return ent

    def _bisect(self, count, key_of, key):
        lo, hi = 0, count
        while lo < hi:
            mid = (lo + hi) // 2
            if key_of(mid) < key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def lower_bound(self, ns, path):
        return self._bisect(self.entry_count, lambda i: self._path_key(self.entry(i)), (ns.encode(), path.encode()))

    @staticmethod
    def _path_key(ent):
        return ent["ns"].encode("latin-1"), ent["path"].encode()

    def find_path(self, ns, path):
        """The entry at exactly ns/path, or None."""
        i = self.lower_bound(ns, path)
        if i < self.entry_count:
            ent = self.entry(i)
            if ent["ns"] == ns and ent["path"] == path:
                return ent
        return None

    def _title_list(self):
        """(position, count) of the list of entry numbers sorted by title, or None."""
        listing = self.find_path("X", "listing/titleOrdered/v0")
        if listing and "cluster" in listing:
            start, end = self._blob_range(listing)
            return ("blob", listing, (end - start) // 4)
        if self.title_ptr_pos not in (0, NO_POSITION) and self.title_ptr_pos + 4 * self.entry_count <= self.f.size:
            return ("file", self.title_ptr_pos, self.entry_count)
        return None

    def find_title(self, ns, title):
        """The entry in namespace ns whose title is exactly `title`, or None."""
        found = self._title_list()
        if not found:
            return None
        kind, where, count = found
        if kind == "blob":
            data = self.blob(where)
            index_at = lambda i: struct.unpack_from("<I", data, 4 * i)[0]   # noqa: E731
        else:
            index_at = lambda i: struct.unpack("<I", self.f.read(where + 4 * i, 4))[0]   # noqa: E731

        def key_at(i):
            ent = self.entry(index_at(i))
            return ent["ns"].encode("latin-1"), ent["title"].encode()
        i = self._bisect(count, key_at, (ns.encode(), title.encode()))
        if i < count:
            ent = self.entry(index_at(i))
            if ent["ns"] == ns and ent["title"] == title:
                return ent
        return None

    def resolve(self, ent):
        """Follows redirects (a few at most) to the entry that holds the content."""
        for _ in range(10):
            if "redirect" not in ent:
                return ent
            ent = self.entry(ent["redirect"])
        raise ZimFormatError("redirects go round in a loop")

    # ------------------------------------------------------------------ content
    def _cluster_data(self, number):
        if self._cluster[0] == number:
            return self._cluster[1]
        if not 0 <= number < self.cluster_count:
            raise ZimFormatError(f"block {number} is out of range")
        (start,) = struct.unpack("<Q", self.f.read(self.cluster_ptr_pos + 8 * number, 8))
        if number + 1 < self.cluster_count:
            (end,) = struct.unpack("<Q", self.f.read(self.cluster_ptr_pos + 8 * (number + 1), 8))
        else:
            end = self.checksum_pos                 # the last cluster ends where the checksum starts
        if not 0 < end - start <= MAX_CLUSTER_BYTES:
            raise ZimFormatError(f"block {number} has an impossible size")
        raw = self.f.read(start, end - start)
        kind, extended, body = raw[0] & 0x0F, bool(raw[0] & 0x10), raw[1:]
        try:
            if kind in (0, 1):
                data = body
            elif kind == 4:
                data = lzma.LZMADecompressor().decompress(body, MAX_CLUSTER_BYTES)
            elif kind == 5:
                if self._zstd is None:
                    self._zstd = _zstd_decoder() or False
                if not self._zstd:
                    raise ZimFormatError("this file uses zstd compression, and nothing on this computer can read "
                                         "it yet: run  garlic-queue wiki get-reader  (or install a zstd program)")
                data = self._zstd(body)
            elif kind == 2:
                data = zlib.decompressobj().decompress(body, MAX_CLUSTER_BYTES)
            elif kind == 3:
                data = bz2.BZ2Decompressor().decompress(body, MAX_CLUSTER_BYTES)
            else:
                raise ZimFormatError(f"unknown compression type {kind}")
        except (lzma.LZMAError, zlib.error, OSError, ValueError) as e:
            raise ZimFormatError(f"a block of the file didn't decompress ({type(e).__name__}; damaged file?)") \
                from None
        self._cluster = (number, (bytes(data), extended))
        return self._cluster[1]

    def _blob_range(self, ent):
        data, extended = self._cluster_data(ent["cluster"])
        width, fmt = (8, "<Q") if extended else (4, "<I")
        i = ent["blob"]
        if len(data) < (i + 2) * width:
            raise ZimFormatError("an article points past the end of its block")
        a, b = struct.unpack_from(fmt, data, i * width)[0], struct.unpack_from(fmt, data, (i + 1) * width)[0]
        if not 0 <= a <= b <= len(data):
            raise ZimFormatError("an article points past the end of its block")
        return a, b

    def blob(self, ent):
        if "cluster" not in ent:
            raise ZimFormatError("that entry has no content")
        a, b = self._blob_range(ent)
        return self._cluster_data(ent["cluster"])[0][a:b]

    def mime_of(self, ent):
        m = ent.get("mime")
        return self.mime_types[m] if m is not None and 0 <= m < len(self.mime_types) else ""

    def metadata(self, name):
        """A metadata value such as Title or Language, as text, or None."""
        ent = self.find_path("M", name)
        if not ent or "cluster" not in ent:
            return None
        return self.blob(ent).decode("utf-8", "replace")

    # ------------------------------------------------------------------ lookups
    @staticmethod
    def candidates(title):
        """Spellings to try, as Wikipedia names its pages: spaces become underscores, first letter capital."""
        base = " ".join(title.split()).replace(" ", "_")
        out = []
        for c in (base, base[:1].upper() + base[1:], base.title(), base.capitalize(), base.lower()):
            if c and c not in out:
                out.append(c)
        return out

    def article(self, title):
        """(title, HTML) of the article, following redirects, or None. Tries the path, then the exact title."""
        found = None
        for ns in self.content_namespaces:
            for path in self.candidates(title):
                found = self.find_path(ns, path)
                if found:
                    break
            if not found:
                for name in dict.fromkeys((title, title[:1].upper() + title[1:])):
                    found = self.find_title(ns, name)
                    if found:
                        break
            if found:
                break
        if not found or "gone" in found:
            return None
        ent = self.resolve(found)
        if "gone" in ent:
            return None
        if self.mime_of(ent) not in ARTICLE_TYPES:
            raise ZimFormatError(f"that entry is a {self.mime_of(ent) or 'file'}, not an article")
        return ent["title"], self.blob(ent).decode("utf-8", "replace")

    def suggest(self, text, limit=10):
        """(path, title) pairs of articles whose paths start like `text` (any capitalization tried)."""
        out = []
        seen = set()
        for ns in self.content_namespaces:
            for prefix in self.candidates(text):
                i = self.lower_bound(ns, prefix)
                while i < self.entry_count and len(out) < limit:
                    ent = self.entry(i)
                    if ent["ns"] != ns or not ent["path"].startswith(prefix):
                        break
                    if ent["path"] not in seen and "gone" not in ent:
                        seen.add(ent["path"])
                        out.append((ent["path"], ent["title"]))
                    i += 1
            if out:
                break
        return out[:limit]

    def sample(self):
        """The main page's HTML, or the first article's: proves content can be decompressed here."""
        if self.main_page != 0xFFFFFFFF and self.main_page < self.entry_count:
            ent = self.resolve(self.entry(self.main_page))
            if "cluster" in ent:
                return self.blob(ent).decode("utf-8", "replace")
        for ns in self.content_namespaces:
            i = self.lower_bound(ns, "")
            for _ in range(200):
                if i >= self.entry_count:
                    break
                ent = self.entry(i)
                if ent["ns"] != ns:
                    break
                if "cluster" in ent and self.mime_of(ent) in ARTICLE_TYPES:
                    return self.blob(ent).decode("utf-8", "replace")
                i += 1
        raise ZimFormatError("no articles found in it")

    def article_count(self):
        """Articles, from the file's own counter when it has one, else all entries."""
        counter = self.metadata("Counter") or ""
        m = re.search(r"(?:^|;)text/html=(\d+)", counter)
        return int(m.group(1)) if m else self.entry_count

    def has_title_index(self):
        return self._title_list() is not None
