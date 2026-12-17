"""Offline Wikipedia & StackOverflow .zim discovery, SMB/GVFS/UNC safe path resolution, update checks, and careful HTTPS downloads."""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

OFFICIAL_ZIM_HOSTS = frozenset({
    "download.kiwix.org",
    "ftp.fau.de",
    "mirrors.dotsrc.org",
    "www.mirrorservice.org",
    "laotzu.ftp.acc.umu.se",
})

CURATED_ZIM_INDEXES: tuple[dict[str, str], ...] = (
    {
        "id": "wikipedia_en_nopic",
        "corpus": "wikipedia",
        "label": "Wikipedia (English, All, No Pictures — recommended compact)",
        "prefix": "wikipedia_en_all_nopic_",
        "index_url": "https://download.kiwix.org/zim/wikipedia/",
    },
    {
        "id": "wikipedia_en_mini",
        "corpus": "wikipedia",
        "label": "Wikipedia (English, Mini / Lead summaries — smallest)",
        "prefix": "wikipedia_en_all_mini_",
        "index_url": "https://download.kiwix.org/zim/wikipedia/",
    },
    {
        "id": "stackoverflow_en_nopic",
        "corpus": "stackoverflow",
        "label": "Stack Overflow (English, All, No Pictures)",
        "prefix": "stackoverflow.com_en_all_",
        "index_url": "https://download.kiwix.org/zim/stack_exchange/",
    },
    {
        "id": "reverseengineering_se",
        "corpus": "stackexchange",
        "label": "Reverse Engineering Stack Exchange",
        "prefix": "reverseengineering.stackexchange.com_en_all_",
        "index_url": "https://download.kiwix.org/zim/stack_exchange/",
    },
    {
        "id": "gamedev_se",
        "corpus": "stackexchange",
        "label": "GameDev Stack Exchange",
        "prefix": "gamedev.stackexchange.com_en_all_",
        "index_url": "https://download.kiwix.org/zim/stack_exchange/",
    },
)

_ZIM_FILE_RE = re.compile(
    r"^(?P<corpus>wikipedia|stackoverflow\.com|[a-z0-9._-]+)"
    r"_(?P<lang>[a-z]{2,3})_(?P<flavor>[a-z0-9_-]+?)(?:_(?P<date>\d{4}-\d{2}))?\.zim(?P<split>aa)?$",
    re.IGNORECASE,
)
_HREF_ZIM_RE = re.compile(r'href=["\']([^"\']+\.zim(?:aa)?)["\']', re.IGNORECASE)


class _StrictHttpsRedirect(urllib.request.HTTPRedirectHandler):
    """Allow HTTP redirects only to HTTPS URLs on official Kiwix mirror hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        joined = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlparse(joined)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in OFFICIAL_ZIM_HOSTS:
            raise urllib.error.URLError(f"Blocked redirect outside allowlisted Kiwix HTTPS mirrors: {joined}")
        return super().redirect_request(req, fp, code, msg, headers, joined)


_ZIM_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _StrictHttpsRedirect)


@dataclass(frozen=True)
class ZimEntry:
    corpus: str  # wikipedia | stackoverflow | stackexchange | other
    lang: str
    flavor: str
    date_tag: str
    path: str
    filename: str
    size_mb: float
    is_split: bool
    is_network: bool


def _clean_raw_path(raw: str | Path) -> str:
    text = str(raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    return text.replace("\x00", "")


def resolve_zim_location(raw_path: str | Path, *, base_dir: str = "") -> tuple[str, bool, str]:
    """Resolve local, UNC (\\\\host\\share), or SMB URI (smb://host/share/dir) without ever mounting anything.

    Returns (resolved_path_str, is_network_share, note).
    """
    text = _clean_raw_path(raw_path)
    if not text:
        return "", False, ""

    low = text.lower()
    if low.startswith("smb://"):
        parsed = urllib.parse.urlparse(text)
        host = parsed.hostname or ""
        parts = [urllib.parse.unquote(p) for p in parsed.path.lstrip("/").split("/") if p]
        if not host or not parts:
            return text, True, "Invalid smb:// address (expected smb://host/share/folder)."
        share = parts[0]
        rest = parts[1:]
        if os.name == "nt":
            unc = "\\\\" + host + "\\" + "\\".join([share, *rest])
            return unc, True, "Windows UNC SMB path."
        gvfs_base = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "gvfs"
        cand_dirs = [
            gvfs_base / f"smb-share:server={host},share={share}",
            gvfs_base / f"smb-share:server={host}.local,share={share}",
        ]
        for base in cand_dirs:
            full = base.joinpath(*rest) if rest else base
            if full.exists():
                return str(full), True, f"Read-only GVFS session share ({host}/{share})."
        return str(cand_dirs[0].joinpath(*rest)), True, (
            f"SMB share smb://{host}/{share} is not currently open in your desktop file manager."
        )

    if text.startswith(("\\\\", "//")):
        norm = text.replace("/", "\\") if os.name == "nt" else text.replace("\\", "/")
        return norm, True, "UNC network path."

    expanded = os.path.expandvars(os.path.expanduser(text))
    p = Path(expanded)
    if not p.is_absolute() and base_dir:
        p = Path(base_dir) / p
    is_net = str(p).startswith(("/mnt/", "/media/", "/run/user/", "/Volumes/", "\\\\"))
    try:
        return str(p.resolve(strict=False)), is_net, ""
    except OSError:
        return str(p), is_net, ""


def path_reachable_quickly(path_str: str | Path, timeout_s: float = 2.5) -> tuple[bool, str]:
    """Bounded reachability probe so sleeping NAS/SMB mounts never hang the UI."""
    result: dict[str, Any] = {"ok": False, "err": "timed out waiting for folder/drive"}

    def _probe() -> None:
        try:
            p = Path(path_str)
            exists = p.exists() or Path(str(p) + "aa").exists()
            result["ok"] = bool(exists)
            result["err"] = "" if exists else "not found or share not open"
        except OSError as exc:
            result["ok"] = False
            result["err"] = str(exc)

    t = threading.Thread(target=_probe, daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        return False, f"network drive/share timed out after {timeout_s:.1f}s"
    return bool(result["ok"]), str(result["err"])


def auto_gvfs_wiki_dirs() -> list[str]:
    """Discover already-open read-only GVFS SMB Wikipedia folders without mounting or probing networks."""
    if os.name == "nt":
        return []
    gvfs = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "gvfs"
    if not gvfs.is_dir():
        return []
    found: list[str] = []
    try:
        for mount in sorted(gvfs.iterdir()):
            if not mount.name.startswith("smb-share:"):
                continue
            for sub in ("Wikipedia_", "zims", "Kiwix", ""):
                cand = mount / sub if sub else mount
                try:
                    if cand.is_dir() and any(cand.glob("*.zim*")):
                        found.append(str(cand))
                        break
                except OSError:
                    continue
    except OSError:
        pass
    return found


def _classify_zim(path: Path, is_network: bool) -> ZimEntry | None:
    name = path.name
    if not (name.lower().endswith(".zim") or name.lower().endswith(".zimaa")):
        return None
    m = _ZIM_FILE_RE.match(name)
    corpus_raw = m.group("corpus").lower() if m else "other"
    if corpus_raw == "wikipedia":
        corpus = "wikipedia"
    elif "stackoverflow" in corpus_raw:
        corpus = "stackoverflow"
    elif "stackexchange" in corpus_raw:
        corpus = "stackexchange"
    else:
        corpus = corpus_raw
    lang = m.group("lang").lower() if m else "en"
    flavor = m.group("flavor").lower() if m else ""
    date_tag = (m.group("date") or "") if m else ""
    is_split = name.lower().endswith(".zimaa")
    try:
        size_mb = round(path.stat().st_size / 1_000_000.0, 1)
    except OSError:
        size_mb = 0.0
    return ZimEntry(
        corpus=corpus,
        lang=lang,
        flavor=flavor,
        date_tag=date_tag,
        path=str(path),
        filename=name,
        size_mb=size_mb,
        is_split=is_split,
        is_network=is_network,
    )


def discover_zims(settings: Any = None, *, include_gvfs: bool = True) -> list[ZimEntry]:
    """Return newest-first catalog of all reachable Wikipedia/StackOverflow/other ZIM archives."""
    raw_items: list[str] = []
    base_dir = ""
    if settings is not None:
        base_dir = getattr(settings, "base_dir", "") or ""
        if getattr(settings, "wiki_zim", ""):
            raw_items.append(str(settings.wiki_zim))
        for d in (getattr(settings, "wiki_dirs", None) or []):
            if d:
                raw_items.append(str(d))
    if include_gvfs:
        raw_items.extend(auto_gvfs_wiki_dirs())

    seen_paths: set[str] = set()
    entries: list[ZimEntry] = []
    for raw in raw_items:
        resolved, is_net, _ = resolve_zim_location(raw, base_dir=base_dir)
        if not resolved:
            continue
        ok, _ = path_reachable_quickly(resolved, timeout_s=2.5)
        if not ok:
            continue
        p = Path(resolved)
        candidates = [p] if p.is_file() else []
        if p.is_dir():
            try:
                candidates = [
                    child for child in sorted(p.iterdir())
                    if child.is_file() and (child.name.lower().endswith(".zim") or child.name.lower().endswith(".zimaa"))
                ]
            except OSError:
                candidates = []
        for cand in candidates:
            canon = str(cand)
            if canon in seen_paths:
                continue
            seen_paths.add(canon)
            entry = _classify_zim(cand, is_net)
            if entry is not None:
                entries.append(entry)

    def _rank(e: ZimEntry) -> tuple[str, int, str]:
        return (e.date_tag or "0000-00", 1 if "nopic" in e.flavor else 0, e.filename)

    entries.sort(key=_rank, reverse=True)
    return entries


def validate_zim_url(url: str) -> str:
    """Validate an HTTPS Kiwix download URL against allowlisted mirrors."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in OFFICIAL_ZIM_HOSTS:
        raise ValueError(
            f"Refused ZIM download host {parsed.hostname!r}: only official Kiwix HTTPS mirrors are allowed."
        )
    return str(url).strip()


def check_for_updates(
    installed: list[ZimEntry] | None = None,
    *,
    opener: Any = None,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Query Kiwix mirrors safely over HTTPS for newer YYYY-MM Wikipedia / StackOverflow dumps."""
    installed = installed or []
    op = opener or _ZIM_OPENER
    cache_html: dict[str, str] = {}
    out: list[dict[str, Any]] = []

    for item in CURATED_ZIM_INDEXES:
        idx_url = validate_zim_url(item["index_url"])
        prefix = item["prefix"]
        local_matches = [
            e for e in installed
            if e.filename.lower().startswith(prefix.lower())
        ]
        local_best = local_matches[0] if local_matches else None
        rec: dict[str, Any] = {
            "id": item["id"],
            "corpus": item["corpus"],
            "label": item["label"],
            "local_file": local_best.filename if local_best else "",
            "local_path": local_best.path if local_best else "",
            "local_date": local_best.date_tag if local_best else "",
            "latest_file": "",
            "latest_date": "",
            "latest_url": "",
            "update_available": False,
            "status": "checked",
            "error": "",
        }
        try:
            html_body = cache_html.get(idx_url)
            if html_body is None:
                req = urllib.request.Request(idx_url, headers={"User-Agent": "garlic-queue-zim/1.0"})
                with op.open(req, timeout=timeout) as resp:
                    html_body = resp.read(2 * 1024 * 1024).decode("utf-8", "replace")
                cache_html[idx_url] = html_body
            hrefs = _HREF_ZIM_RE.findall(html_body)
            matches = sorted({
                Path(urllib.parse.unquote(h)).name
                for h in hrefs
                if Path(urllib.parse.unquote(h)).name.lower().startswith(prefix.lower())
            })
            if not matches:
                rec["status"] = "not-listed"
            else:
                newest = matches[-1]
                m_date = re.search(r"(\d{4}-\d{2})", newest)
                remote_date = m_date.group(1) if m_date else ""
                rec["latest_file"] = newest
                rec["latest_date"] = remote_date
                rec["latest_url"] = urllib.parse.urljoin(idx_url, newest)
                if local_best is None:
                    rec["status"] = "available"
                    rec["update_available"] = True
                elif remote_date and (not local_best.date_tag or remote_date > local_best.date_tag):
                    rec["status"] = "update-available"
                    rec["update_available"] = True
                else:
                    rec["status"] = "up-to-date"
                    rec["update_available"] = False
        except Exception as exc:  # noqa: BLE001
            rec["status"] = "offline"
            rec["error"] = f"{type(exc).__name__}: {exc}"
        out.append(rec)
    return out


def download_zim(
    url: str,
    dest_dir: str | Path,
    *,
    expected_sha256: str = "",
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[int, int | None], None] | None = None,
    opener: Any = None,
    timeout: float = 30.0,
) -> Path:
    """Safely stream a ZIM archive over HTTPS with disk-space check, cancellation, and atomic rename."""
    import hashlib

    clean_url = validate_zim_url(url)
    dest_root = Path(resolve_zim_location(dest_dir)[0])
    dest_root.mkdir(parents=True, exist_ok=True)
    filename = Path(urllib.parse.unquote(urllib.parse.urlparse(clean_url).path)).name
    if not filename or not (filename.lower().endswith(".zim") or filename.lower().endswith(".zimaa")):
        raise ValueError(f"URL does not point to a valid .zim file: {clean_url}")
    final_path = dest_root / filename
    if final_path.exists() and not overwrite:
        raise FileExistsError(f"ZIM file already exists (will not overwrite automatically): {final_path}")

    part_path = dest_root / (filename + ".part")
    op = opener or _ZIM_OPENER
    req = urllib.request.Request(clean_url, headers={"User-Agent": "garlic-queue-zim/1.0"})
    hasher = hashlib.sha256()
    written = 0

    from . import killswitch
    killswitch.assert_active(None, f"ZIM download {filename}")
    try:
        with op.open(req, timeout=timeout) as resp:
            with killswitch.track_transfer(resp, label=f"zim:{filename}", kind="http"):
                cl = resp.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else None
                if total:
                    free_bytes = shutil.disk_usage(dest_root).free
                    if free_bytes < int(total * 1.1) + 128 * 1024 * 1024:
                        raise OSError(
                            f"Not enough free space in {dest_root} ({free_bytes // (1024*1024)} MB free, "
                            f"need ~{int(total * 1.1) // (1024*1024)} MB with safety margin)."
                        )
                with open(part_path, "wb") as out:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise InterruptedError("ZIM download cancelled by user.")
                        killswitch.assert_active(None, f"ZIM download {filename}")
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        out.write(chunk)
                        hasher.update(chunk)
                        written += len(chunk)
                        if on_progress:
                            on_progress(written, total)
        if expected_sha256:
            got = hasher.hexdigest().lower()
            exp = expected_sha256.strip().lower()
            if got != exp:
                raise ValueError(f"SHA-256 mismatch for {filename}: expected {exp}, got {got}.")
        os.replace(part_path, final_path)
        return final_path
    except BaseException:
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass
        raise


class ZimManager:
    """OOP manager for offline `.zim` discovery, Kiwix update checks, and killswitch-guarded downloads."""

    def __init__(self, settings: Any = None, *, opener: Any = None) -> None:
        self.settings = settings
        self.opener = opener

    def discover(self, *, include_gvfs: bool = True) -> list[ZimEntry]:
        return discover_zims(self.settings, include_gvfs=include_gvfs)

    def check_updates(self, corpus: str, *, timeout: float = 12.0) -> list[dict[str, Any]]:
        return list_kiwix_updates(corpus, opener=self.opener, timeout=timeout)

    def download(
        self,
        url: str,
        dest_dir: str | Path,
        *,
        expected_sha256: str = "",
        overwrite: bool = False,
        on_progress: Any = None,
        cancel_event: Any = None,
        timeout: float = 30.0,
    ) -> Path:
        return download_zim(
            url,
            dest_dir,
            expected_sha256=expected_sha256,
            overwrite=overwrite,
            opener=self.opener,
            on_progress=on_progress,
            cancel_event=cancel_event,
            timeout=timeout,
        )
