"""Safe, Verified Console FTP Delivery & PKG/ELF/XEX Pre-Flight Validator (Private LAN Only)."""
from __future__ import annotations

import argparse
import ftplib
import hashlib
import json
import posixpath
import re
import threading
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import is_private_or_loopback


FORBIDDEN_REMOTE_PREFIXES = (
    "/dev_flash", "/dev_flash2", "/dev_flash3", "/dev_blind", "/dev_rewrite", "/dev_bdvd",
    "/update", "/system", "/system_ex", "/preinst",
    "/flash", "/sysext", "/hddx", "/devkit", "/intmu", "/onboardmu", "/mmcmu",
    "flash:", "nand:",
)

_CONSOLE_LOCKS_GUARD = threading.Lock()
_CONSOLE_FTP_LOCKS: dict[str, threading.Lock] = {}


def console_ftp_lock(host: str) -> threading.Lock:
    """Return a shared per-console-IP lock guaranteeing strict 1-stream FTP serialization."""
    key = str(host or "").strip().lower()
    with _CONSOLE_LOCKS_GUARD:
        lock = _CONSOLE_FTP_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CONSOLE_FTP_LOCKS[key] = lock
        return lock


def make_atomic_temp_name(final_name: str) -> str:
    """Return a 15-char FATX-safe temporary filename ('_gq_<8hex>.tmp') that never exceeds 42 chars."""
    digest = hashlib.sha256(final_name.encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"_gq_{digest}.tmp"

ALLOWED_MAGIC: dict[str, tuple[bytes, ...]] = {
    ".elf": (b"\x7fELF",),
    ".bin": (b"\x7fELF", b"SCE\x00"),  # Raw Dreamcast/PS4 payloads may also use raw binary (checked flexibly below)
    ".pkg": (b"\x7fCNT", b"\x7fPKG"),  # PS4/PS5 CNT PKG & PS3 PKG
    ".xex": (b"XEX2", b"XEX1"),
    ".xbe": (b"XBEH",),                 # Original Xbox executable
    ".wuhb": (b"WUHB",),                # Wii U Aroma bundle
    ".rpx": (b"\x7fELF",),             # Wii U RPX (ELF-based)
    ".nro": (b"NRO0",),                 # Nintendo Switch NRO (magic at offset 0x10!)
    ".nsp": (b"PFS0",),                 # Nintendo Switch PFS0
    ".self": (b"SCE\x00", b"\x7fELF"), # PS3/PS4 SELF
    ".sprx": (b"SCE\x00", b"\x7fELF"), # PS3 SPRX
    ".irx": (b"\x7fELF",),             # PS2 IOP IRX
    ".prx": (b"\x7fELF", b"SCE\x00"),  # PS4/PSP PRX
}

# Extensions whose magic header sits at a non-zero offset (e.g. Switch NRO0 at 0x10)
MAGIC_OFFSETS: dict[str, int] = {
    ".nro": 0x10,
}


def read_file_head(path: Path, n: int = 16) -> bytes:
    """Reads ONLY the first N bytes without loading multi-GB files into RAM."""
    with path.open("rb") as fh:
        return fh.read(n)


_DOS_LIST_RE = re.compile(
    r"^\d{2}[-/]\d{2}[-/]\d{2,4}\s+\d{1,2}:\d{2}(?:[AP]M)?\s+(?P<size>\d+)\s+(?P<name>.+?)\s*$",
    re.IGNORECASE,
)


def parse_ftp_list_size(lines: list[str], expected_name: str = "") -> int | None:
    """Parse 64-bit file size from Unix or DOS/XeXMenu FTP LIST output.

    GoldHEN's SIZE command truncates >4 GiB to 32 bits, and XeXMenu 1.2 often omits SIZE entirely.
    When `expected_name` is supplied, ONLY a matching filename is accepted (never another file's size).
    """
    want = expected_name.strip()
    want_low = want.lower()
    first_any: int | None = None

    for raw_line in lines:
        if not isinstance(raw_line, str):
            continue
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue

        # DOS / Windows / XeXMenu style: "12-15-26  10:00AM  123456  file name.tmp"
        m_dos = _DOS_LIST_RE.match(line.strip())
        if m_dos:
            sz = int(m_dos.group("size"))
            name = m_dos.group("name").strip()
            if first_any is None:
                first_any = sz
            if want:
                if name == want or name.lower() == want_low:
                    return sz
            else:
                return sz
            continue

        # Unix ls -l style: "-rw-r--r-- 1 user group 12345678901 Dec 15 12:00 file name.tmp"
        parts = line.split(None, 8)
        if len(parts) >= 9 and parts[4].isdigit():
            sz = int(parts[4])
            name = parts[8].strip()
            if first_any is None:
                first_any = sz
            if want:
                if name == want or name.lower() == want_low or name.rsplit("/", 1)[-1].lower() == want_low:
                    return sz
            else:
                return sz
            continue

        # Fallback: at least 5 whitespace-separated fields with numeric size in col 4
        toks = line.split()
        if len(toks) >= 5 and toks[4].isdigit():
            sz = int(toks[4])
            if first_any is None:
                first_any = sz
            if want:
                if toks[-1] == want or toks[-1].lower() == want_low or line.rstrip().lower().endswith(" " + want_low):
                    return sz
            else:
                return sz

    return None if want else first_any


def get_remote_size_64bit(
    ftp: ftplib.FTP,
    remote_path: str,
    *,
    in_parent_dir: bool = False,
    prefer_list: bool = True,
) -> int | None:
    """Return true 64-bit remote file size via LIST first (safe for >4 GiB PS4/PS3 and XeXMenu), with SIZE fallback."""
    basename = remote_path.rsplit("/", 1)[-1]

    def _try_list() -> int | None:
        cmds = (["LIST", f"LIST {basename}", f"LIST {remote_path}"] if in_parent_dir else [f"LIST {remote_path}", "LIST"])
        for cmd in cmds:
            lines: list[str] = []
            try:
                ftp.retrlines(cmd, lines.append)
                sz = parse_ftp_list_size(lines, basename)
                if sz is not None:
                    return sz
            except Exception:  # noqa: BLE001
                continue
        return None

    def _try_size() -> int | None:
        targets = [basename, remote_path] if in_parent_dir else [remote_path, basename]
        for tgt in targets:
            try:
                sz = ftp.size(tgt)
                if sz is not None:
                    return int(sz)
            except Exception:  # noqa: BLE001
                continue
        return None

    order = (_try_list, _try_size) if prefer_list else (_try_size, _try_list)
    for fn in order:
        res = fn()
        if res is not None:
            return res
    return None


def stream_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Computes SHA-256 in bounded 1 MiB streaming chunks (safe for 6-29 GB PS4 .pkg files)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


class SafeFtpDeliverer:
    """Validates executable headers, blocks NAND/flash paths, and uploads safely over private LAN FTP."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.killswitch = MasterKillSwitch(suite_root)

    @staticmethod
    def validate_artifact(local_path: str | Path, *, compute_sha256: bool = True) -> dict[str, Any]:
        p = Path(local_path)
        if not p.is_file():
            return {"ok": False, "error": "file_not_found"}
        ext = p.suffix.lower()
        head = read_file_head(p, 32)
        expected = ALLOWED_MAGIC.get(ext)
        off = MAGIC_OFFSETS.get(ext, 0)
        magic_ok = True if not expected else any(head[off:].startswith(m) for m in expected)
        sha = stream_sha256(p) if compute_sha256 else ""
        return {
            "ok": magic_ok,
            "file": p.name,
            "ext": ext,
            "size_bytes": p.stat().st_size,
            "sha256": sha,
            "magic_hex": head[:4].hex(),
            "error": "" if magic_ok else f"invalid_magic_for_{ext}",
        }

    @staticmethod
    def validate_remote_path(remote_path: str) -> tuple[bool, str]:
        raw = (remote_path or "").strip()
        if not raw or any(ch in raw for ch in ("\x00", "\r", "\n")):
            return False, "path_traversal_or_empty_blocked"
        rp = raw.replace("\\", "/")
        if ".." in rp.split("/"):
            return False, "path_traversal_or_empty_blocked"
        norm = posixpath.normpath(rp)
        if not norm.startswith("/"):
            norm = "/" + norm
        low = norm.lower()
        for bad in FORBIDDEN_REMOTE_PREFIXES:
            b = bad.lower().rstrip("/")
            if low == b or low.startswith(b + "/") or raw.lower().startswith(bad.lower()):
                return False, f"forbidden_flash_or_system_path:{bad}"
        return True, norm

    @staticmethod
    def _ensure_remote_dirs(ftp: ftplib.FTP, remote_dir: str) -> None:
        """Walk and create remote directories one segment at a time, verifying final CWD."""
        norm = posixpath.normpath("/" + remote_dir.strip().replace("\\", "/").lstrip("/"))
        if norm == "/":
            ftp.cwd("/")
            return
        try:
            ftp.cwd(norm)
            return
        except ftplib.error_perm:
            pass
        try:
            ftp.cwd("/")
        except ftplib.error_perm:
            pass
        cur = ""
        for part in [seg for seg in norm.strip("/").split("/") if seg]:
            cur += "/" + part
            try:
                ftp.cwd(cur)
                continue
            except ftplib.error_perm:
                pass
            try:
                ftp.mkd(cur)
            except ftplib.error_perm:
                try:
                    ftp.mkd(part)
                except ftplib.error_perm:
                    pass
            try:
                ftp.cwd(cur)
            except ftplib.error_perm:
                try:
                    ftp.cwd(part)
                except ftplib.error_perm as exc:
                    raise RuntimeError(f"Failed to create or enter remote FTP directory {cur!r}: {exc}") from exc

    def deliver(
        self,
        host: str,
        port: int,
        local_path: str | Path,
        remote_path: str,
        *,
        user: str = "anonymous",
        password: str = "",
        dry_run: bool = True,
        timeout_sec: int | None = None,
        passive_mode: bool = True,
        ftp_factory: Callable[[], Any] = ftplib.FTP,
    ) -> dict[str, Any]:
        self.killswitch.assert_running()
        if not is_private_or_loopback(host):
            return {"ok": False, "error": f"non_private_lan_host_blocked:{host}"}
        art = self.validate_artifact(local_path)
        if not art["ok"]:
            return {"ok": False, "error": art["error"], "artifact": art}
        path_ok, norm_remote = self.validate_remote_path(remote_path)
        if not path_ok:
            return {"ok": False, "error": norm_remote}
        # Scale timeout automatically for multi-GB PS4 .pkg transfers
        eff_timeout = timeout_sec if timeout_sec is not None else (900 if art["size_bytes"] >= 100 * 1024 * 1024 else 60)
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "target": f"ftp://{host}:{port}{norm_remote}",
                "timeout_sec": eff_timeout,
                "artifact": art,
            }

        sent_bytes = 0
        parent_dir, final_name = posixpath.split(norm_remote)
        parent_dir = parent_dir or "/"
        tmp_name = make_atomic_temp_name(final_name)

        def _on_chunk(chunk: bytes) -> None:
            nonlocal sent_bytes
            self.killswitch.assert_running()
            sent_bytes += len(chunk)

        with console_ftp_lock(host):
            with ftp_factory() as ftp:
                ftp.connect(host, port, timeout=eff_timeout)
                ftp.set_pasv(passive_mode)
                ftp.login(user, password)
                self._ensure_remote_dirs(ftp, parent_dir)
                try:
                    with Path(local_path).open("rb") as f:
                        ftp.storbinary(f"STOR {tmp_name}", f, blocksize=262144, callback=_on_chunk)
                except BaseException:
                    try:
                        ftp.delete(tmp_name)
                    except Exception:  # noqa: BLE001
                        pass
                    raise
                remote_size = get_remote_size_64bit(ftp, posixpath.join(parent_dir, tmp_name), in_parent_dir=True)
                if remote_size is not None and remote_size != art["size_bytes"]:
                    try:
                        ftp.delete(tmp_name)
                    except Exception:  # noqa: BLE001
                        pass
                    return {"ok": False, "error": f"remote_size_mismatch:{remote_size}_vs_{art['size_bytes']}", "artifact": art}
                try:
                    ftp.delete(final_name)
                except ftplib.error_perm:
                    pass
                ftp.rename(tmp_name, final_name)
        return {
            "ok": True,
            "uploaded": f"ftp://{host}:{port}{norm_remote}",
            "bytes_sent": sent_bytes,
            "remote_size_verified": (remote_size == art["size_bytes"]) if remote_size is not None else "Not supported by server",
            "artifact": art,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe, private-LAN Console FTP Deliverer (dry-run by default).")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=2121, help="2121 for PS4 GoldHEN / PS5 etaHEN; 21 for PS3 webMAN / X360")
    parser.add_argument("--file", required=True)
    parser.add_argument("--remote", required=True, help="e.g. /data/pkg/app.pkg or /dev_hdd0/packages/app.pkg")
    parser.add_argument("--execute", action="store_true", help="Actually transmit over FTP (default is safe dry-run)")
    args = parser.parse_args(argv)
    res = SafeFtpDeliverer().deliver(args.host, args.port, args.file, args.remote, dry_run=not args.execute)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
