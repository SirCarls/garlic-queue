"""The release check (tools/make_release.py): machine details and keys are refused, examples and checksums pass.

The values below are put together while the test runs, so this file itself passes the same check.
Run from the project folder:  python -m unittest discover -s tests
"""
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import make_release  # noqa: E402

DOT = "."


class MachineDetailsTests(unittest.TestCase):
    def problems(self, text, rel="docs/example.md", secrets=()):
        return make_release.machine_details(rel, text, list(secrets))

    def test_documented_examples_pass(self):
        text = ("base_url = 'http://192.168.1.50:8080'\nhost 127.0.0.1 and 0.0.0.0, 192.168.1.60, 192.168.1.20\n"
                "C:\\Users\\<you>\\llm-suite and /home/you/models\n"
                "sha256 " + "ab12" * 16 + "\n"
                "if ($free -gt 250) { }\n"
                "version 2" + DOT + "55" + DOT + "1\n")
        self.assertEqual(self.problems(text), [])

    def test_a_real_looking_address_is_refused(self):
        found = self.problems("base_url = 'http://" + DOT.join(["192", "168", "1", "156"]) + ":8080'")
        self.assertEqual(len(found), 1)
        self.assertIn("docs/example.md:1", found[0])
        self.assertNotIn("156", found[0])          # the message never repeats the value

    def test_user_paths_mounts_and_mail_are_refused(self):
        lines = ["/home/" + "alice/models", "C:\\Users\\" + "alice\\llm", "/mnt/" + "0123abcd-" + "4567-89ab-cdef-0123456789ab/x",
                 "mail " + "alice" + "@" + "mailbox" + DOT + "org"]
        found = self.problems("\n".join(lines))
        self.assertEqual(len(found), 4, found)

    def test_card_names_are_refused(self):
        self.assertEqual(len(self.problems("tuned for an " + "RT" + "X 3080")), 1)
        self.assertEqual(len(self.problems("a " + "GT" + "X1060 laptop")), 1)

    def test_key_like_strings_are_refused_unless_marked_as_checksums(self):
        rng = random.Random(7)
        key = "".join(rng.choice("0123456789abcdef") for _ in range(64))
        self.assertEqual(len(self.problems("token = " + key)), 1)
        self.assertEqual(self.problems("# SHA-256 of the download\n'" + key + "'"), [])

    def test_secret_values_are_found_and_never_shown(self):
        secret = "s3cret-" + "value-" + "0042"
        found = self.problems("api_key = '" + secret + "'", secrets=[secret])
        self.assertEqual(len(found), 1)
        self.assertNotIn(secret, found[0])

    def test_secret_files_plain_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain, js = Path(tmp) / "a.key", Path(tmp) / "b.json"
            plain.write_text("first-value-1234\nshort\n", encoding="utf-8")
            js.write_text('{"ps3": {"api_key": "nested-value-5678"}, "port": 8080}', encoding="utf-8")
            values = make_release.secret_values([plain, js])
        self.assertEqual(sorted(values), ["first-value-1234", "nested-value-5678"])

    def test_oracle_settings_keys_are_found_by_themselves(self):
        """builder_config.json's keys aren't hex, so they're taken from the file: only fields named like a key or a
        password (an ordinary user name there must not block a copy), in console-oracle/ and in a named oracle_dir."""
        with tempfile.TemporaryDirectory() as tmp:
            root, other = Path(tmp) / "app", Path(tmp) / "oracle-folder"
            (root / "console-oracle").mkdir(parents=True)
            other.mkdir()
            (root / "console-oracle" / "builder_config.json").write_text(
                '{"api_key": "Oracle' + 'Key24chars-abcdefgh", "ftp_user": "anonymous-user", "port": "8080"}')
            (other / "builder_config.json").write_text('{"x360_key": "Second' + 'Key-ijklmnopqr", "title": "PS3 app"}')
            (root / "settings.toml").write_text(f'oracle_dir = {str(other)!r}\n')
            old_root = make_release.ROOT
            make_release.ROOT = root
            try:
                files = make_release.oracle_config_files()
            finally:
                make_release.ROOT = old_root
            values = make_release.oracle_secret_values(files)
        self.assertEqual(len(files), 2)
        self.assertEqual(sorted(values), ["OracleKey24chars-abcdefgh", "SecondKey-ijklmnopqr"])


if __name__ == "__main__":
    unittest.main()
