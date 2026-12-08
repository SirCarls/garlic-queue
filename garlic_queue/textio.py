"""Reading text the way beginners' tools write it, and quoting text safely inside Markdown fences."""
import re
from pathlib import Path


class InputProblem(ValueError):
    """A file the user pointed at can't be used; the message says why in plain words."""


def decode_text(data):
    """Bytes to text, whatever wrote them: UTF-8 (with or without the marker Notepad adds) or UTF-16 (what
    Windows PowerShell 5 writes with `>` or Out-File). UTF-16 without a marker is recognized by its zero bytes."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    sample = data[:4000]
    if len(sample) >= 4 and sample.count(b"\x00") > len(sample) // 4:
        odd_zeros = sample[1::2].count(b"\x00")
        return data.decode("utf-16-le" if odd_zeros > len(sample) // 4 else "utf-16-be", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def read_text_file(path):
    try:
        data = Path(path).expanduser().read_bytes()
    except FileNotFoundError:
        raise InputProblem(f"no file named {path} (check the name and the folder you're in)") from None
    except IsADirectoryError:
        raise InputProblem(f"{path} is a folder, not a file") from None
    except OSError as e:
        raise InputProblem(f"can't read {path} ({e.strerror})") from None
    return decode_text(data)


def fence_for(*texts):
    """A Markdown fence longer than any run of backticks in the texts, so quoted text can't end the block early."""
    longest = max((len(m) for t in texts for m in re.findall(r"`+", t or "")), default=0)
    return "`" * max(3, longest + 1)


FENCED = re.compile(r"^(`{3,})[^\n`]*\n(.*?)\n?^\1`*[ \t]*$", re.DOTALL | re.MULTILINE)


def code_block_of(answer):
    """The longest fenced block in an answer (the fence must open and close at the start of a line, with the same
    number of backticks), or None. Blank blocks don't count."""
    blocks = [m.group(2).rstrip("\n") for m in FENCED.finditer(answer or "")]
    blocks = [b for b in blocks if b.strip()]
    return max(blocks, key=len) if blocks else None
