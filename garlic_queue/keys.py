"""Saving a server's key once, privately, so nobody has to set an environment variable each time.

`garlic-queue key` (and Save key on the Connect tab) writes the key into a file only your user account can read,
in your own settings folder and never in the garlic-queue folder (so sharing or zipping that folder can't share the
key), and points the settings at that file (api_key_file). An environment variable, when set, still wins.

  Linux and macOS: ~/.config/garlic-queue/keys/NAME.key (folder 700, file 600)
  Windows:         %APPDATA%\\garlic-queue\\keys\\NAME.key (your own profile, which other users can't read)

NAME is "main" for the first server, or the [servers.NAME] name. The key is never printed or logged.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from . import config, logs

KEY_TEXT = re.compile(r"[\x21-\x7e]{6,512}")  # printable, no spaces, at least 6 characters


def keys_folder():
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "garlic-queue" / "keys"
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base) / "garlic-queue" / "keys"


def clean_key(text):
    """The key from what was typed or the first line of a key file; ValueError when it can't be one."""
    key = (text or "").replace("\ufeff", "").strip().splitlines()[0].strip() if (text or "").strip() else ""
    if not key:
        raise ValueError("no key was given")
    if not KEY_TEXT.fullmatch(key):
        raise ValueError("that doesn't look like a key (it must be one word of at least 6 letters, digits or signs, "
                         "with no spaces)")
    return key


def _write_key_file(filename: str, key: str) -> Path:
    folder = keys_folder()
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(folder, 0o700)
    path = folder / filename
    tmp = path.with_name(f"{path.name}.{os.getpid()}.new")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key + "\n")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if os.name == "posix":
        os.chmod(path, 0o600)
    return path


def save(settings_file, key_text, server="main"):
    """Writes the key to keys_folder()/SERVER.key and api_key_file into the settings. Returns the key file's path.
    `server` is "main" or the name of a [servers.NAME] table (planned ones too)."""
    key = clean_key(key_text)
    logs.add_secret(key)
    if server != "main" and not config.SERVER_NAME.fullmatch(server):
        raise ValueError(f"{server!r} isn't a server name (letters, digits, - and _, starting with a letter)")
    path = _write_key_file(f"{server}.key", key)
    del key
    if server == "main":
        config.set_value_in_file(settings_file, "api_key_file", str(path))
    else:
        config.set_server_value_in_file(settings_file, server, "api_key_file", str(path))
    return path


def save_console_key(settings_file, key_text, console_id):
    """Write a console oracle's key into private storage (0600) and record api_key_file under [consoles.<id>]."""
    key = clean_key(key_text)
    logs.add_secret(key)
    cid = str(console_id or "").strip()
    if not config.SERVER_NAME.fullmatch(cid):
        raise ValueError(f"{cid!r} isn't a valid console ID (letters, digits, - and _, starting with a letter)")
    path = _write_key_file(f"console-{cid}.key", key)
    del key
    config.set_console_value_in_file(settings_file, cid, "api_key_file", str(path))
    return path


def read_typed(prompt="Key (nothing shows while you type, that's on purpose): ", stream=None):
    """The key from the keyboard without showing it, or the first line of piped input."""
    stream = stream or sys.stdin
    if stream.isatty():
        import getpass
        return getpass.getpass(prompt)
    return stream.readline()
