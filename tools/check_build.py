#!/usr/bin/env python3
"""Checks that everything in this folder builds, without the console toolchains:

1. Every Python file (garlic-queue, its tests, the bundled console oracle) compiles.
2. Every shell script passes `bash -n`.
3. Every C file of the console oracle is compiled by a console build: the shared files by both programs, the PS3
   files by the PS3 program (the lists in console-oracle/ps3_oracle_core.py), the 360's own files by the 360 program
   (its Makefile compiles every .c in x360/source), and the 360's libxenon driver by the libxenon build (the builder
   copies it into libxenon).
4. The shared C files compile with this PC's C compiler (gcc or clang, -Wall -Wextra, warnings are errors) for both
   consoles, with the instruction table and web page generated as the real build does. The files that need a
   console SDK (PS3: main and the USB adapter driver; 360: main) are only compiled by the real build (Build page of
   the Consoles tab).

Run:  python3 tools/check_build.py      Exit code 0 means everything passed. Writes nothing in this folder.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORACLE = ROOT / "console-oracle"
SKIP_DIRS = {"__pycache__", ".runtime", ".local_state", ".ps3dev", ".xenondev", ".toolchain", ".gradle", "build", "data", ".git"}
SHARED_SYNTAX_CHECK = ("oracle_common.c", "link.c", "btlink.c", "tvui.c", "btadapter.c")
# Copied into libxenon by the builder (patch_libxenon_bt) and compiled with it, not with the 360 program.
LIBXENON_DRIVERS = ("x360_usbbt.c",)


def files(pattern):
    for path in sorted(ROOT.rglob(pattern)):
        if not SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            yield path


def check_python(problems):
    count = 0
    for path in files("*.py"):
        try:
            compile(path.read_bytes(), str(path), "exec")
            count += 1
        except SyntaxError as e:
            problems.append(f"Python: {path.relative_to(ROOT)} line {e.lineno}: {e.msg}")
    return f"{count} Python files compile"


def check_shell(problems):
    count = 0
    for path in files("*.sh"):
        done = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        if done.returncode:
            problems.append(f"shell: {path.relative_to(ROOT)}: {done.stderr.strip()}")
        count += 1
    return f"{count} shell scripts pass bash -n"


def build_lists():
    """(shared, ps3_only, ps3_objects) as the oracle's build engine lists them."""
    core = (ORACLE / "ps3_oracle_core.py").read_text(encoding="utf-8")
    shared = re.search(r'names = \[([^\]]*)\]', core)
    ps3 = re.search(r'if target == "ps3":\s*names \+= \[([^\]]*)\]', core)
    objs = re.search(r'^OBJS\s*:=(.*)$', core, re.M)
    if not (shared and ps3 and objs):
        raise ValueError("couldn't read the build lists from console-oracle/ps3_oracle_core.py (did it change?)")

    def names(text):
        return {n for n in re.findall(r'"([^"]+\.c)"', text)}
    return names(shared.group(1)), names(ps3.group(1)), set(re.findall(r'build/(\w+)\.o', objs.group(1)))


def check_c_coverage(problems):
    shared, ps3_only, ps3_objects = build_lists()
    core = (ORACLE / "ps3_oracle_core.py").read_text(encoding="utf-8")
    for name in LIBXENON_DRIVERS:
        if f'ORACLE_DIR / "{name}"' not in core:
            problems.append(f"C: oracle/{name} isn't copied into libxenon by the builder")
    for path in sorted((ORACLE / "oracle").glob("*.c")):
        if path.name in LIBXENON_DRIVERS:
            continue
        if path.name not in shared | ps3_only:
            problems.append(f"C: oracle/{path.name} isn't compiled by any console build")
    for name in sorted(shared | ps3_only):
        if Path(name).stem not in ps3_objects:
            problems.append(f"C: the PS3 Makefile doesn't link {name}")
        if not (ORACLE / "oracle" / name).is_file():
            problems.append(f"C: the build copies oracle/{name}, which is missing")
    x360_own = sorted(p.name for p in (ORACLE / "x360" / "source").glob("*.c"))
    if "main.c" not in x360_own:
        problems.append("C: x360/source/main.c is missing")
    return (f"C files covered: {len(shared)} shared (both consoles), {len(ps3_only)} PS3-only, "
            f"{len(x360_own)} 360-only, {len(LIBXENON_DRIVERS)} libxenon driver, and the PS3 main program")


def check_c_syntax(problems):
    compiler = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
    if not compiler:
        return "shared C syntax check skipped: no C compiler on this PC (gcc or clang)"
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ORACLE / "oracle"))
    import ops_table
    page = (ORACLE / "oracle" / "page.html").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        for target in ("ps3", "x360"):
            generated = Path(tmp) / target
            generated.mkdir()
            (generated / "oracle_ops.h").write_text(ops_table.gen_header(target), encoding="utf-8")
            (generated / "oracle_page.h").write_text(ops_table.gen_page_header(page), encoding="utf-8")
            # The TV font is downloaded by the real build (pinned, checked); its shape is all the check needs.
            (generated / "font8x8_basic.h").write_text("static const char font8x8_basic[128][8];\n")
            for name in SHARED_SYNTAX_CHECK:
                done = subprocess.run([compiler, "-fsyntax-only", "-std=gnu99", "-Wall", "-Wextra", "-Werror",
                                       "-I", str(ORACLE / "oracle"), "-I", str(generated),
                                       str(ORACLE / "oracle" / name)], capture_output=True, text=True)
                if done.returncode:
                    problems.append(f"C ({target}): {name}:\n{done.stderr.strip()[:2000]}")
    return (f"shared C compiles for both consoles with {Path(compiler).name} ({', '.join(SHARED_SYNTAX_CHECK)}); "
            "SDK-only files are compiled by the real build")


def main():
    problems, notes = [], []
    for check in (check_python, check_shell):
        notes.append(check(problems))
    if (ORACLE / "ps3_oracle_core.py").is_file():
        for check in (check_c_coverage, check_c_syntax):
            try:
                notes.append(check(problems))
            except (ValueError, OSError, ImportError) as e:
                problems.append(str(e))
    else:
        notes.append("console-oracle not here: C checks skipped")
    for note in notes:
        print(f"[ ok ] {note}")
    for problem in problems:
        print(f"[FAIL] {problem}")
    print("All builds check out." if not problems else f"{len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    os.environ.setdefault("LC_ALL", "C")
    sys.exit(main())
