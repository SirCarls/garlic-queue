import json
from pathlib import Path
import tempfile
import unittest

from garlic_queue import queue as job_queue


class TestManualQueuePush(unittest.TestCase):
    def test_push_single_list_and_bundle_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = job_queue.JobStore(root / "data")

            single = root / "single.json"
            single.write_text(json.dumps({"prompt": "Hello world"}), encoding="utf-8")

            arr = root / "arr.json"
            arr.write_text(
                json.dumps([
                    {"kind": "qa", "prompt": "Q1"},
                    {"kind": "qa", "prompt": "Q2", "priority": 5},
                ]),
                encoding="utf-8",
            )

            bundle = root / "bundle.json"
            bundle.write_text(
                json.dumps({
                    "track": "consoles",
                    "priority": 10,
                    "jobs": [{"kind": "qa", "prompt": "Check PS4"}],
                }),
                encoding="utf-8",
            )

            added = job_queue.push_queue_files(store, [single, arr, bundle], default_server="pc")
            self.assertEqual(len(added), 4)
            self.assertEqual(added[0]["kind"], "qa")
            self.assertEqual(added[0]["server"], "pc")
            self.assertEqual(added[3]["track"], "consoles")
            self.assertEqual(added[3]["priority"], 10)

    def test_push_all_example_job_packs(self):
        packs_dir = Path(__file__).resolve().parent.parent / "examples" / "jobs"
        pack_files = sorted(packs_dir.glob("*.json"))
        self.assertGreaterEqual(len(pack_files), 4)
        with tempfile.TemporaryDirectory() as tmp:
            store = job_queue.JobStore(Path(tmp) / "data")
            added = job_queue.push_queue_files(store, pack_files)
            self.assertGreaterEqual(len(added), 10)


if __name__ == "__main__":
    unittest.main()
