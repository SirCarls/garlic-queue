"""The 360 program's network update: only our own build is sent, in order, and only when the 360 needs it."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garlic_queue import consoles, x360_update  # noqa: E402

IMAGE = b"\x7fELF\x01\x02" + b"x" * 100_000 + x360_update.MARK + b"newbuild"


class Fake360:
    def __init__(self, build="old", can=True, starts=True):
        self.build, self.can, self.starts, self.got, self.paths = build, can, starts, b"", []

    def open(self, request, timeout):
        path = request.full_url.split(":8080")[1]
        self.paths.append(path)
        if path == "/api/status":
            body = {"build": self.build, "net_update": self.can}
        elif path.startswith("/load/"):
            at, total = map(int, path.split("/")[2:])
            if at != len(self.got) or total != len(IMAGE):
                raise urllib.error.HTTPError(path, 400, "", {}, io.BytesIO(b'{"error":"piece out of order"}'))
            self.got += request.data
            body = {}
        else:
            assert path == "/run/" + hashlib.sha256(self.got).hexdigest()
            if self.starts:
                self.build = "newbuild"
            body = {"starting": True}
        return io.BytesIO(json.dumps(body).encode())


class Update(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.x360 = Path(self.tmp.name) / "x360"
        self.x360.mkdir()
        (self.x360 / "xenon_oracle.elf32").write_bytes(IMAGE)
        (self.x360 / "build_id.txt").write_text("newbuild\n")
        self.lines = []

    def run_send(self, fake, **kw):
        with mock.patch.object(consoles, "work_folder", lambda s: Path(self.tmp.name)), \
                mock.patch.object(consoles, "all_consoles", lambda s: {"x360": {"url": "http://192.168.1.60:8080"}}), \
                mock.patch.object(consoles, "_keys", lambda s: {"x360": "k"}), \
                mock.patch.object(consoles, "_OPENER", SimpleNamespace(open=fake.open)):
            return x360_update.send(None, log=self.lines.append, sleep=lambda _s: None, **kw)

    def test_sends_the_whole_program(self):
        fake = Fake360()
        self.assertTrue(self.run_send(fake))
        self.assertEqual(fake.got, IMAGE)

    def test_nothing_is_sent_when_it_is_the_newest(self):
        fake = Fake360(build="newbuild")
        self.assertTrue(self.run_send(fake))
        self.assertEqual(fake.paths, ["/api/status"])

    def test_a_version_without_updates_is_told_apart(self):
        with self.assertRaisesRegex(x360_update.UpdateError, "to the stick once"):
            self.run_send(Fake360(can=False))

    def test_not_coming_back_is_reported(self):
        self.assertFalse(self.run_send(Fake360(starts=False)))
        self.assertIn("didn't come back", self.lines[-1])

    def test_only_our_own_program_is_sent(self):
        (self.x360 / "xenon_oracle.elf32").write_bytes(b"\x7fELF\x01\x02 some other program")
        fake = Fake360()
        with self.assertRaises(x360_update.UpdateError):
            self.run_send(fake)
        self.assertEqual(fake.paths, [])


if __name__ == "__main__":
    unittest.main()
