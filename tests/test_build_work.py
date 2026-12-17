"""Tests for unified selectable build & temp work directories with per-console overrides."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import build_work, consoles_tab, ps4_pkg_builder  # noqa: E402


class TestBuildWorkDirectories(unittest.TestCase):
    def test_refuses_system_tmp_by_default(self) -> None:
        with self.assertRaises(ValueError):
            build_work.validate_work_dir("/tmp")
        with self.assertRaises(ValueError):
            build_work.validate_work_dir("/tmp/garlic_work")
        with self.assertRaises(ValueError):
            build_work.validate_work_dir("/var/tmp/garlic_work")
        allowed = build_work.validate_work_dir("/tmp/garlic_work", allow_system_tmp=True)
        self.assertEqual(allowed.as_posix(), "/tmp/garlic_work")

    def test_global_and_per_console_override_precedence(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as td:
            base = Path(td)
            global_dir = base / "global_work"
            alt_ps4 = base / "fast_nvme_ps4"
            alt_x360 = base / "alt_x360"

            # Global root nests by console ID
            self.assertEqual(
                build_work.resolve_work_dir("ps4", global_work_dir=global_dir),
                global_dir / "ps4",
            )
            self.assertEqual(
                build_work.resolve_work_dir("xbox", global_work_dir=global_dir),
                global_dir / "og_xbox",
            )

            # Explicit per-console override takes priority over global root
            self.assertEqual(
                build_work.resolve_work_dir("ps4", override=alt_ps4, global_work_dir=global_dir, subdir="stage"),
                alt_ps4 / "stage",
            )

            # Per-console env var takes priority over global root when no explicit override
            old_env = os.environ.get("GARLIC_WORK_DIR_X360")
            os.environ["GARLIC_WORK_DIR_X360"] = str(alt_x360)
            try:
                self.assertEqual(
                    build_work.resolve_work_dir("x360", global_work_dir=global_dir),
                    alt_x360,
                )
            finally:
                if old_env is None:
                    os.environ.pop("GARLIC_WORK_DIR_X360", None)
                else:
                    os.environ["GARLIC_WORK_DIR_X360"] = old_env

    def test_subprocess_env_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as td:
            work = Path(td) / "ps4_work"
            env = build_work.build_subprocess_env(work, base_env={"PATH": "/usr/bin"})
            self.assertEqual(env["TMPDIR"], str(work / "tmp"))
            self.assertEqual(env["TEMP"], str(work / "tmp"))
            self.assertEqual(env["TMP"], str(work / "tmp"))
            self.assertEqual(env["HF_HOME"], str(work / "hf_cache"))
            self.assertEqual(env["ZIG_GLOBAL_CACHE_DIR"], str(work / "zig_cache" / "global"))
            self.assertEqual(env["GARLIC_WORK_DIR"], str(work))
            self.assertTrue((work / "tmp").is_dir())
            self.assertIsNotNone(build_work.work_dir_free_gib(work))

            # Write dummy temp + cache files and verify selective vs full clean
            (work / "tmp" / "scratch.bin").write_bytes(b"x" * 2048)
            (work / "hf_cache" / "model.bin").write_bytes(b"y" * 4096)
            res_tmp = build_work.clean_work_dir(work, include_caches=False)
            self.assertTrue(res_tmp["ok"])
            self.assertEqual(res_tmp["removed_files"], 1)
            self.assertFalse((work / "tmp" / "scratch.bin").exists())
            self.assertTrue((work / "hf_cache" / "model.bin").exists())

            res_all = build_work.clean_work_dir(work, include_caches=True)
            self.assertEqual(res_all["removed_files"], 1)
            self.assertFalse((work / "hf_cache" / "model.bin").exists())

    def test_ps4_build_and_stage_propagate_custom_work_dir_env(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT / ".runtime") as td:
            root = Path(td)
            custom_work = root / "my_ps4_scratch"
            repo = root / "garlic-llm"
            repo.mkdir()
            (repo / "build_chat.py").write_text("# stub\n", encoding="utf-8")

            seen_envs: list[dict[str, str]] = []

            class _Proc:
                returncode = 0
                stdout = "ok"
                stderr = ""

            def _fake_runner(cmd, **kwargs):
                if "env" in kwargs and kwargs["env"]:
                    seen_envs.append(dict(kwargs["env"]))
                return _Proc()

            studio = consoles_tab.ConsoleStudioState(app_root=root)
            res = studio.run_ps4_auto_build_and_ftp(
                stage_root=custom_work / "stage",
                title_id="GRLCCST01",
                garlic_llm_repo=repo,
                work_dir=custom_work,
                deliver_ftp=False,
                runner=_fake_runner,
            )
            self.assertTrue(res["ok"], res)
            self.assertGreaterEqual(len(seen_envs), 1)
            for e in seen_envs:
                self.assertEqual(e["TMPDIR"], str(custom_work / "tmp"))
                self.assertEqual(e["HF_HOME"], str(custom_work / "hf_cache"))

            # Verify stage_custom_pkg also sets TMPDIR inside custom_work when running external builder
            stage_envs: list[dict[str, str]] = []

            def _stage_runner(cmd, **kwargs):
                stage_envs.append(dict(kwargs.get("env") or {}))
                return _Proc()

            ps4_pkg_builder.stage_custom_pkg(
                custom_work / "stage2",
                title_id="GRLCHLP01",
                run_builder=True,
                builder_bin="orbis-pub-cmd",
                verify_output_pkg=False,
                work_dir=custom_work,
                runner=_stage_runner,
            )
            self.assertEqual(len(stage_envs), 1)
            self.assertEqual(stage_envs[0]["TMPDIR"], str(custom_work / "tmp"))


if __name__ == "__main__":
    unittest.main()
