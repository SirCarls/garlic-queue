"""Password login for the builder's web page.

- The password is stored only as a salted scrypt hash, in .local_state/builder_auth.json
  (owner-only permissions).
- Setting the first password needs a one-time setup code that the builder prints in
  the terminal that started it, so no other user or program on the PC can claim it first.
- Logging in gives an HttpOnly, SameSite=Strict session cookie plus a per-session
  token that every API request must also send (CSRF protection).
- After 5 wrong passwords or setup codes in a row, logins are refused for 30 s,
  doubling each time, up to 15 minutes.
- Forgot it? Stop the builder and run:  bash launch_webui.sh --reset-password
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

MIN_PASSWORD = 10
MAX_PASSWORD = 256
FAILS_BEFORE_LOCK = 5
LOCK_SECONDS = 30
LOCK_MAX_SECONDS = 900
IDLE_SECONDS = 2 * 3600
MAX_AGE_SECONDS = 12 * 3600
MAX_SESSIONS = 20
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401, retry_after: int = 0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _hash(password: str, salt: bytes, params: dict) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=params["n"], r=params["r"], p=params["p"],
                          maxmem=128 * 1024 * 1024, dklen=32)


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class AuthManager:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.sessions: dict[str, dict] = {}
        self.fails = 0
        self.locks = 0
        self.locked_until = 0.0
        self.setup_code: str | None = None

    # ------------------------------------------------------------ state
    def configured(self) -> bool:
        return self.path.is_file()

    def new_setup_code(self) -> str:
        """Shown in the terminal only. 40 bits, and guesses are rate-limited."""
        raw = secrets.token_hex(5).upper()
        self.setup_code = f"{raw[:5]}-{raw[5:]}"
        return self.setup_code

    def _check_lock(self) -> None:
        left = self.locked_until - time.monotonic()
        if left > 0:
            raise AuthError(f"Too many wrong attempts. Try again in {int(left) + 1} s.", 429, int(left) + 1)

    def _failed(self) -> None:
        self.fails += 1
        if self.fails >= FAILS_BEFORE_LOCK:
            secs = min(LOCK_SECONDS * (2 ** min(self.locks, 5)), LOCK_MAX_SECONDS)
            self.locked_until = time.monotonic() + secs
            self.locks += 1
            self.fails = 0

    def _succeeded(self) -> None:
        self.fails = 0
        self.locks = 0
        self.locked_until = 0.0

    def _new_session(self) -> tuple[str, str]:
        now = time.monotonic()
        self._expire(now)
        while len(self.sessions) >= MAX_SESSIONS:
            oldest = min(self.sessions, key=lambda k: self.sessions[k]["created"])
            del self.sessions[oldest]
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.sessions[sid] = {"csrf": csrf, "created": now, "last": now}
        return sid, csrf

    def _expire(self, now: float) -> None:
        for k in [k for k, s in self.sessions.items()
                  if now - s["last"] > IDLE_SECONDS or now - s["created"] > MAX_AGE_SECONDS]:
            del self.sessions[k]

    @staticmethod
    def _policy(password: str, confirm: str) -> None:
        if password != confirm:
            raise AuthError("The two passwords don't match.", 400)
        if not (MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
            raise AuthError(f"Use {MIN_PASSWORD}-{MAX_PASSWORD} characters.", 400)

    def _store(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        rec = {"v": 1, "kdf": "scrypt", **SCRYPT, "salt": salt.hex(), "hash": _hash(password, salt, SCRYPT).hex()}
        _write_private(self.path, json.dumps(rec))

    def _verify(self, password: str) -> bool:
        try:
            rec = json.loads(self.path.read_text(encoding="utf-8"))
            params = {"n": int(rec["n"]), "r": int(rec["r"]), "p": int(rec["p"])}
            want = bytes.fromhex(rec["hash"])
            got = _hash(password[:MAX_PASSWORD], bytes.fromhex(rec["salt"]), params)
        except (OSError, ValueError, KeyError, TypeError):
            raise AuthError("The password file is damaged. Run: bash launch_webui.sh --reset-password", 500)
        return hmac.compare_digest(got, want)

    # ------------------------------------------------------------ actions
    def set_first_password(self, code: str, password: str, confirm: str) -> tuple[str, str]:
        with self.lock:
            if self.configured():
                raise AuthError("A password is already set. Log in instead.", 409)
            self._check_lock()
            if not self.setup_code or not hmac.compare_digest(code.strip().upper().encode(), self.setup_code.encode()):
                self._failed()
                raise AuthError("Wrong setup code. It is printed in the terminal that started the builder.")
            self._policy(password, confirm)
            self._store(password)
            self.setup_code = None
            self._succeeded()
            return self._new_session()

    def login(self, password: str) -> tuple[str, str]:
        with self.lock:
            if not self.configured():
                raise AuthError("No password set yet.", 409)
            self._check_lock()
            if not self._verify(password):
                self._failed()
                raise AuthError("Wrong password.")
            self._succeeded()
            return self._new_session()

    def change_password(self, sid: str, current: str, password: str, confirm: str) -> tuple[str, str]:
        with self.lock:
            self._check_lock()
            if sid not in self.sessions:
                raise AuthError("Log in first.")
            if not self._verify(current):
                self._failed()
                raise AuthError("Current password is wrong.")
            self._policy(password, confirm)
            self._store(password)
            self._succeeded()
            self.sessions.clear()  # every other session ends
            return self._new_session()

    def check(self, sid: str | None, csrf: str | None) -> bool:
        if not sid:
            return False
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            s = self.sessions.get(sid)
            if not s:
                return False
            if csrf is not None and not hmac.compare_digest(csrf.encode("utf-8", "replace"), s["csrf"].encode()):
                return False
            s["last"] = now
            return True

    def csrf_for(self, sid: str | None) -> str | None:
        with self.lock:
            s = self.sessions.get(sid or "")
            return s["csrf"] if s else None

    def logout(self, sid: str | None) -> None:
        with self.lock:
            self.sessions.pop(sid or "", None)

    def reset(self) -> bool:
        with self.lock:
            self.sessions.clear()
            if self.path.is_file():
                self.path.unlink()
                return True
            return False
