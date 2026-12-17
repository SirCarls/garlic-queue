"""Real Pure-Stdlib OpenZIM v5/v6 Binary Reader (Single & Split .zimaa/.zimab) + Optional libzim Acceleration.

Parses real 80-byte OpenZIM headers, URL/Title pointer lists, directory entries (articles & redirects),
and clusters (uncompressed, zlib, lzma/xz, zstd via Python 3.14 compression.zstd / zstandard / zstd CLI),
with strict safety caps (<=64 MB cluster, <=64 KB dirent, <=8 redirect hops, <=4 open split handles).
"""
from __future__ import annotations

import argparse
import bisect
from collections import OrderedDict
import json
import lzma
import shutil
import struct
import subprocess
import zlib
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


ZIM_MAGIC = 0x044D495A  # "ZIM\x04" little-endian
MAX_CLUSTER_BYTES = 64 * 1024 * 1024
MAX_DIRENT_BYTES = 64 * 1024
MAX_REDIRECT_HOPS = 8
MAX_OPEN_SPLIT_HANDLES = 4


@dataclass(frozen=True)
class ZimHeader:
    magic: int
    major_version: int
    minor_version: int
    uuid_hex: str
    article_count: int
    cluster_count: int
    url_ptr_pos: int
    title_ptr_pos: int
    cluster_ptr_pos: int
    mime_list_pos: int
    main_page: int
    layout_page: int
    checksum_pos: int
    total_size: int
    part_count: int


def _decompress_zstd(payload: bytes, max_output_size: int = MAX_CLUSTER_BYTES) -> bytes:
    """Decompresses OpenZIM comp_type=5 (Zstd) using stdlib compression.zstd, zstandard, or zstd CLI."""
    try:
        from compression import zstd as std_zstd  # type: ignore[import-not-found]
        out = std_zstd.decompress(payload)
        if len(out) > max_output_size:
            raise ValueError(f"Decompressed Zstd cluster exceeds {max_output_size} bytes")
        return out
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdDecompressor().decompress(payload, max_output_size=max_output_size)
    except ImportError:
        pass
    zstd_bin = shutil.which("zstd")
    if zstd_bin:
        proc = subprocess.run([zstd_bin, "-d", "-c"], input=payload, capture_output=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"zstd CLI failed: {proc.stderr.decode('utf-8', errors='replace')[:200]}")
        if len(proc.stdout) > max_output_size:
            raise ValueError(f"Decompressed Zstd cluster exceeds {max_output_size} bytes")
        return proc.stdout
    raise RuntimeError(
        "ZIM cluster uses zstd (comp=5); install Python 3.14+ (compression.zstd), 'zstandard', 'libzim', or the 'zstd' CLI."
    )


class _SplitPartReader:
    """Presents a single .zim or split .zimaa/.zimab/... sequence via a bounded lazy LRU handle pool."""

    def __init__(self, first_path: Path, *, max_open_handles: int = MAX_OPEN_SPLIT_HANDLES) -> None:
        self.paths: list[Path] = []
        self.max_open_handles = max(1, int(max_open_handles))
        if first_path.name.lower().endswith(".zimaa"):
            stem = first_path.name[:-2]
            parent = first_path.parent
            for a in range(26):
                for b in range(26):
                    cand = parent / f"{stem}{chr(97 + a)}{chr(97 + b)}"
                    if cand.is_file():
                        self.paths.append(cand)
                    elif self.paths:
                        break
                else:
                    continue
                break
        if not self.paths:
            self.paths = [first_path]

        self._offsets: list[int] = []
        self._sizes: list[int] = []
        total = 0
        for p in self.paths:
            sz = p.stat().st_size
            self._offsets.append(total)
            self._sizes.append(sz)
            total += sz
        self.total_size = total
        self._open_pool: OrderedDict[int, Any] = OrderedDict()

    @property
    def open_handle_count(self) -> int:
        return len(self._open_pool)

    def _get_handle(self, idx: int) -> Any:
        fh = self._open_pool.get(idx)
        if fh is not None:
            self._open_pool.move_to_end(idx)
            return fh
        while len(self._open_pool) >= self.max_open_handles:
            _, oldest = self._open_pool.popitem(last=False)
            try:
                oldest.close()
            except OSError:
                pass
        fh = self.paths[idx].open("rb")
        self._open_pool[idx] = fh
        return fh

    def close(self) -> None:
        while self._open_pool:
            _, h = self._open_pool.popitem(last=False)
            try:
                h.close()
            except OSError:
                pass

    def read_at(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset + size > self.total_size:
            raise ValueError(f"Out-of-bounds ZIM read: offset={offset}, size={size}, total={self.total_size}")
        out = bytearray()
        rem = size
        pos = offset
        while rem > 0:
            idx = bisect.bisect_right(self._offsets, pos) - 1
            local_off = pos - self._offsets[idx]
            avail = self._sizes[idx] - local_off
            take = min(rem, avail)
            fh = self._get_handle(idx)
            fh.seek(local_off)
            chunk = fh.read(take)
            if len(chunk) != take:
                raise EOFError("Truncated ZIM part read")
            out.extend(chunk)
            pos += take
            rem -= take
        return bytes(out)


class PureZimArchive:
    """Read-only pure-Python OpenZIM v5/v6 archive reader with optional libzim fast path."""

    def __init__(self, path: str | Path, *, max_open_handles: int = MAX_OPEN_SPLIT_HANDLES) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"ZIM file not found: {self.path}")
        self._libzim = None
        try:
            import libzim.reader  # type: ignore[import-not-found]
            self._libzim = libzim.reader.Archive(str(self.path))
        except Exception:  # noqa: BLE001
            self._libzim = None

        self._io = _SplitPartReader(self.path, max_open_handles=max_open_handles)
        try:
            self.header = self._parse_header()
            self.mime_types = self._parse_mime_list()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> "PureZimArchive":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._io.close()
        self._libzim = None

    def _parse_header(self) -> ZimHeader:
        raw = self._io.read_at(0, 80)
        magic, major, minor = struct.unpack_from("<IHH", raw, 0)
        if magic != ZIM_MAGIC:
            raise ValueError(f"Invalid ZIM magic 0x{magic:08X} in {self.path.name}")
        uuid_hex = raw[8:24].hex()
        article_count, cluster_count = struct.unpack_from("<II", raw, 24)
        url_ptr_pos, title_ptr_pos, cluster_ptr_pos, mime_list_pos = struct.unpack_from("<QQQQ", raw, 32)
        main_page, layout_page, checksum_pos = struct.unpack_from("<IIQ", raw, 64)
        return ZimHeader(
            magic=magic,
            major_version=major,
            minor_version=minor,
            uuid_hex=uuid_hex,
            article_count=article_count,
            cluster_count=cluster_count,
            url_ptr_pos=url_ptr_pos,
            title_ptr_pos=title_ptr_pos,
            cluster_ptr_pos=cluster_ptr_pos,
            mime_list_pos=mime_list_pos,
            main_page=main_page,
            layout_page=layout_page,
            checksum_pos=checksum_pos,
            total_size=self._io.total_size,
            part_count=len(self._io.paths),
        )

    def _parse_mime_list(self) -> list[str]:
        pos = self.header.mime_list_pos
        mimes: list[str] = []
        max_len = min(4096, self._io.total_size - pos)
        buf = self._io.read_at(pos, max_len)
        idx = 0
        while idx < len(buf):
            end = buf.find(b"\x00", idx)
            if end == -1 or end == idx:
                break
            mimes.append(buf[idx:end].decode("utf-8", errors="replace"))
            idx = end + 1
        return mimes

    @staticmethod
    def _extract_cstr_pair(raw: bytes, str_off: int) -> tuple[str, str]:
        url_end = raw.find(b"\x00", str_off)
        if url_end == -1:
            raise ValueError("Truncated ZIM dirent: missing URL NUL terminator")
        url = raw[str_off:url_end].decode("utf-8", errors="replace")
        title_end = raw.find(b"\x00", url_end + 1)
        if title_end == -1:
            raise ValueError("Truncated ZIM dirent: missing title NUL terminator")
        title = raw[url_end + 1 : title_end].decode("utf-8", errors="replace") or url
        return url, title

    def _read_dirent_at_url_index(self, url_idx: int) -> dict[str, Any]:
        if url_idx < 0 or url_idx >= self.header.article_count:
            raise IndexError(f"url_idx out of range: {url_idx}")
        ptr_off = self.header.url_ptr_pos + url_idx * 8
        entry_off = struct.unpack("<Q", self._io.read_at(ptr_off, 8))[0]
        read_len = min(MAX_DIRENT_BYTES, self._io.total_size - entry_off)
        if read_len < 12:
            raise ValueError(f"Truncated ZIM dirent at offset {entry_off}")
        raw = self._io.read_at(entry_off, read_len)
        mime_idx = struct.unpack_from("<H", raw, 0)[0]
        param_len = raw[2]
        namespace = chr(raw[3])
        revision = struct.unpack_from("<I", raw, 4)[0]

        if mime_idx == 0xFFFF:
            redirect_idx = struct.unpack_from("<I", raw, 8)[0]
            url, title = self._extract_cstr_pair(raw, 12)
            return {
                "kind": "redirect",
                "url_idx": url_idx,
                "namespace": namespace,
                "revision": revision,
                "redirect_idx": redirect_idx,
                "url": url,
                "title": title,
            }

        if read_len < 16:
            raise ValueError(f"Truncated ZIM content dirent at offset {entry_off}")
        cluster_num, blob_num = struct.unpack_from("<II", raw, 8)
        url, title = self._extract_cstr_pair(raw, 16)
        mime = self.mime_types[mime_idx] if mime_idx < len(self.mime_types) else "application/octet-stream"
        return {
            "kind": "content",
            "url_idx": url_idx,
            "namespace": namespace,
            "mime": mime,
            "param_len": param_len,
            "cluster_num": cluster_num,
            "blob_num": blob_num,
            "url": url,
            "title": title,
        }

    def _read_dirent_at_title_index(self, title_idx: int) -> dict[str, Any]:
        if title_idx < 0 or title_idx >= self.header.article_count:
            raise IndexError(f"title_idx out of range: {title_idx}")
        url_idx = struct.unpack("<I", self._io.read_at(self.header.title_ptr_pos + title_idx * 4, 4))[0]
        return self._read_dirent_at_url_index(url_idx)

    def _read_cluster_blob(self, cluster_num: int, blob_num: int) -> bytes:
        if cluster_num < 0 or cluster_num >= self.header.cluster_count:
            raise IndexError(f"cluster_num out of range: {cluster_num}")
        c_off = struct.unpack("<Q", self._io.read_at(self.header.cluster_ptr_pos + cluster_num * 8, 8))[0]
        if cluster_num + 1 < self.header.cluster_count:
            c_end = struct.unpack("<Q", self._io.read_at(self.header.cluster_ptr_pos + (cluster_num + 1) * 8, 8))[0]
        else:
            c_end = self.header.checksum_pos if self.header.checksum_pos > c_off else self._io.total_size
        c_size = c_end - c_off
        if c_size <= 0 or c_size > MAX_CLUSTER_BYTES:
            raise ValueError(f"Cluster size {c_size} exceeds safety cap {MAX_CLUSTER_BYTES}")

        info_byte = self._io.read_at(c_off, 1)[0]
        comp_type = info_byte & 0x0F
        extended = bool(info_byte & 0x10)
        payload = self._io.read_at(c_off + 1, c_size - 1)

        if comp_type in (0, 1):
            data = payload
        elif comp_type == 2:
            data = zlib.decompress(payload)
        elif comp_type == 4:
            data = lzma.decompress(payload)
        elif comp_type == 5:
            data = _decompress_zstd(payload, max_output_size=MAX_CLUSTER_BYTES)
        else:
            raise ValueError(f"Unsupported ZIM compression type {comp_type}")

        ptr_size = 8 if extended else 4
        fmt = "<Q" if extended else "<I"
        first_off = struct.unpack_from(fmt, data, 0)[0]
        blob_count = (first_off // ptr_size) - 1
        if blob_num < 0 or blob_num >= blob_count:
            raise IndexError(f"blob_num {blob_num} out of range (0..{blob_count - 1})")
        b_start = struct.unpack_from(fmt, data, blob_num * ptr_size)[0]
        b_end = struct.unpack_from(fmt, data, (blob_num + 1) * ptr_size)[0]
        return data[b_start:b_end]

    def _get_entry_content(self, entry: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
        cur = entry
        for _ in range(MAX_REDIRECT_HOPS):
            if cur["kind"] == "content":
                return cur, self._read_cluster_blob(cur["cluster_num"], cur["blob_num"])
            cur = self._read_dirent_at_url_index(cur["redirect_idx"])
        raise RuntimeError("ZIM redirect loop exceeded MAX_REDIRECT_HOPS")

    def _binary_search_url(self, namespace: str, url: str) -> dict[str, Any] | None:
        target_key = (namespace, url)
        lo, hi = 0, self.header.article_count - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            e = self._read_dirent_at_url_index(mid)
            key = (e["namespace"], e["url"])
            if key == target_key:
                return e
            if key < target_key:
                lo = mid + 1
            else:
                hi = mid - 1
        return None

    def _binary_search_title(self, namespace: str, title: str) -> dict[str, Any] | None:
        """O(log N) lookup across the OpenZIM title_ptr_pos index (critical for 6M+ article Wikipedia dumps)."""
        if self.header.title_ptr_pos <= 0 or self.header.article_count <= 0:
            return None
        target_key = (namespace, title)
        lo, hi = 0, self.header.article_count - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            e = self._read_dirent_at_title_index(mid)
            key = (e["namespace"], e["title"])
            if key == target_key:
                return e
            if key < target_key:
                lo = mid + 1
            else:
                hi = mid - 1
        # Check prefix neighbor around insertion point `lo`
        for probe in (lo, lo - 1):
            if 0 <= probe < self.header.article_count:
                e = self._read_dirent_at_title_index(probe)
                if e["namespace"] == namespace and e["title"].lower() == title.lower():
                    return e
        return None

    def lookup(self, query: str) -> dict[str, Any] | None:
        """Looks up an article via libzim, URL binary search, Title binary search, or bounded scan."""
        q = (query or "").strip()
        if not q:
            return None

        if self._libzim is not None:
            for cand in (q, q.replace(" ", "_"), q.title().replace(" ", "_")):
                for ns in ("C", "A"):
                    try:
                        entry = self._libzim.get_entry_by_path(f"{ns}/{cand}")
                        if entry.is_redirect:
                            entry = entry.get_redirect_entry()
                        item = entry.get_item()
                        return {
                            "title": item.title,
                            "url": item.path,
                            "mime": item.mimetype,
                            "html": bytes(item.content).decode("utf-8", errors="replace"),
                            "backend": "libzim",
                        }
                    except Exception:  # noqa: BLE001
                        continue

        variants = list(dict.fromkeys([
            q,
            q.replace(" ", "_"),
            q.replace("_", " "),
            q[:1].upper() + q[1:].replace(" ", "_"),
            q[:1].upper() + q[1:].replace("_", " "),
            q.title().replace(" ", "_"),
            q.title().replace("_", " "),
            q.lower().replace(" ", "_"),
        ]))
        for ns in ("C", "A"):
            for cand in variants:
                e = self._binary_search_url(ns, cand)
                if e is not None:
                    resolved, raw_bytes = self._get_entry_content(e)
                    return {
                        "title": resolved["title"],
                        "url": f"{resolved['namespace']}/{resolved['url']}",
                        "mime": resolved["mime"],
                        "html": raw_bytes.decode("utf-8", errors="replace"),
                        "backend": "pure_stdlib_openzim_url",
                    }

        # O(log N) binary search over title_ptr_pos (finds articles anywhere in 6M+ entry dumps!)
        for ns in ("C", "A"):
            for cand in variants:
                e = self._binary_search_title(ns, cand)
                if e is not None:
                    resolved, raw_bytes = self._get_entry_content(e)
                    return {
                        "title": resolved["title"],
                        "url": f"{resolved['namespace']}/{resolved['url']}",
                        "mime": resolved["mime"],
                        "html": raw_bytes.decode("utf-8", errors="replace"),
                        "backend": "pure_stdlib_openzim_title",
                    }

        q_terms = [t for t in q.lower().replace("_", " ").split() if len(t) >= 2]
        scan_cap = min(self.header.article_count, 4096)
        best_entry = None
        best_score = 0
        for idx in range(scan_cap):
            e = self._read_dirent_at_url_index(idx)
            if e["namespace"] not in ("C", "A"):
                continue
            hay = f"{e['title']} {e['url']}".lower()
            score = sum(1 for t in q_terms if t in hay)
            if score > best_score:
                best_score = score
                best_entry = e
                if score == len(q_terms):
                    break
        if best_entry is not None:
            resolved, raw_bytes = self._get_entry_content(best_entry)
            return {
                "title": resolved["title"],
                "url": f"{resolved['namespace']}/{resolved['url']}",
                "mime": resolved["mime"],
                "html": raw_bytes.decode("utf-8", errors="replace"),
                "backend": "pure_stdlib_openzim_scan",
            }
        return None


def build_minimal_valid_zim(
    out_path: str | Path,
    articles: list[tuple[str, str, str]],
    *,
    namespace: str = "C",
    compress_zlib: bool = True,
) -> Path:
    """Creates a genuine OpenZIM v6 binary archive with properly sorted URL & Title pointer tables."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sorted_arts = sorted(articles, key=lambda x: (namespace, x[0]))
    mime_bytes = b"text/html\x00\x00"

    blobs = [html_body.encode("utf-8") for _, _, html_body in sorted_arts]
    ptr_table_size = (len(blobs) + 1) * 4
    offsets = []
    cur = ptr_table_size
    for b in blobs:
        offsets.append(cur)
        cur += len(b)
    offsets.append(cur)
    cluster_uncompressed = b"".join(struct.pack("<I", o) for o in offsets) + b"".join(blobs)
    cluster_bytes = (bytes([2]) + zlib.compress(cluster_uncompressed)) if compress_zlib else (bytes([1]) + cluster_uncompressed)

    dirents = []
    for idx, (url, title, _) in enumerate(sorted_arts):
        d = struct.pack("<HBcIII", 0, 0, namespace.encode("ascii"), 0, 0, idx)
        d += url.encode("utf-8") + b"\x00" + title.encode("utf-8") + b"\x00"
        dirents.append(d)

    n = len(sorted_arts)
    mime_list_pos = 80
    url_ptr_pos = mime_list_pos + len(mime_bytes)
    title_ptr_pos = url_ptr_pos + n * 8
    cluster_ptr_pos = title_ptr_pos + n * 4
    dirent_base = cluster_ptr_pos + 8

    dirent_offsets = []
    pos = dirent_base
    for d in dirents:
        dirent_offsets.append(pos)
        pos += len(d)
    cluster_off = pos
    checksum_pos = cluster_off + len(cluster_bytes)

    header = struct.pack(
        "<IHH16sIIQQQQIIQ",
        ZIM_MAGIC, 6, 1, b"\x11" * 16,
        n, 1,
        url_ptr_pos, title_ptr_pos, cluster_ptr_pos, mime_list_pos,
        0, 0xFFFFFFFF, checksum_pos,
    )
    url_ptrs = b"".join(struct.pack("<Q", o) for o in dirent_offsets)
    # Sort title_ptr_pos by (namespace, title) per OpenZIM spec!
    title_order = sorted(range(n), key=lambda i: (namespace, sorted_arts[i][1]))
    title_ptrs = b"".join(struct.pack("<I", i) for i in title_order)
    cluster_ptrs = struct.pack("<Q", cluster_off)
    body = header + mime_bytes + url_ptrs + title_ptrs + cluster_ptrs + b"".join(dirents) + cluster_bytes + (b"\x00" * 16)
    out.write_bytes(body)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read headers or query articles from a real OpenZIM .zim file.")
    parser.add_argument("zim_file", help="Path to .zim or .zimaa file")
    parser.add_argument("--query", default="", help="Optional article title/URL to extract")
    args = parser.parse_args(argv)
    with PureZimArchive(args.zim_file) as z:
        if args.query:
            print(json.dumps(z.lookup(args.query) or {"found": False}, indent=2))
        else:
            print(json.dumps(asdict(z.header), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
