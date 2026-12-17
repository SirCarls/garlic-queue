"""match_check: does readable C++ for one recompiled function behave exactly like the recompiled original?

It drives rexmatch (the `match_tool` setting, a ReXGlue match checker) in three steps, the same ones its own queue
uses:

1. `rexmatch.py gen INDEX NAME --candidate FILE -o test.cpp` writes one test unit: the recompiled original, the
   candidate, recording stubs for the functions it calls and the comparing engine.
2. `rexmatch.py cmd ...` prints the compile command for that unit (match_compiler, the recompiler SDK's headers in
   match_sdk_include, the generated folder named in the index); it runs here, after match_wrap if that's set.
3. The program runs both functions on match_cases seeded inputs (on the game's image when match_image is set) and
   compares everything a caller can see: return registers, saved registers, memory written, calls made.

The answer is "passed", or the first difference, or the first compiler errors. Everything happens in a fresh
folder under the data folder, deleted afterwards. Nothing leaves this PC. README section 9f.

The candidate is compiled and run with your rights, like a module: only give agents you trust this tool.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MAX_SOURCE_CHARS = 200_000      # one function's readable C++; a whole file is refused
MAX_REPORT_CHARS = 1500         # of the first difference
COMPILE_ERROR_LINES = 12
GEN_TIMEOUT_SECONDS = 300
DEFAULT_SEED = 0x5EED

TOOL = {
    "name": "match_check",
    "description": "Checks readable C++ for ONE recompiled (ReXGlue) function against the recompiled original: "
                   "both are compiled together and run on the same thousands of seeded inputs. Returns passed, "
                   "or the first difference (registers, memory, calls), or the first compiler errors. The "
                   "candidate defines exactly one REX_HOOK_RAW(<function_name>) and may add lines such as "
                   "'// rexmatch: returns = r3' or '// rexmatch: pointers = r3,r4'.",
    "inputSchema": {"type": "object", "properties": {
        "generated_index": {"type": "string",
                            "description": "the index file from 'rexmatch.py index <generated folder> -o index.json'"},
        "function_name": {"type": "string", "description": "as in the index, or its address (0x82... or sub_82...)"},
        "candidate_source": {"type": "string", "description": f"the C++, at most {MAX_SOURCE_CHARS:,} characters"},
        "cases": {"type": "integer", "minimum": 1, "maximum": 10_000_000,
                  "description": "random inputs; default: the match_cases setting"},
        "seed": {"type": "integer", "minimum": 0, "description": f"default {DEFAULT_SEED:#x}"}},
        "required": ["generated_index", "function_name", "candidate_source"]}}


def available(settings) -> tuple[bool, str]:
    """(True, "") when match_check can work with these settings, else (False, why)."""
    if not settings.match_tool:
        return False, "match_tool isn't set (README section 9f)"
    if os.name == "nt":
        return False, "rexmatch's test programs need Linux or macOS (on Windows, run garlic-queue in WSL)"
    if not Path(settings.resolved(settings.match_tool)).is_file():
        return False, "match_tool doesn't name a file"
    if not settings.match_sdk_include or not Path(settings.resolved(settings.match_sdk_include)).is_dir():
        return False, "match_sdk_include doesn't name a folder"
    if settings.match_image and not Path(settings.resolved(settings.match_image)).is_file():
        return False, "match_image doesn't name a file"
    return True, ""


def _words(command: str) -> list[str]:
    """rexmatch's printed command back into its words: it puts 'single quotes' around a word with a space."""
    return [quoted or bare for quoted, bare in re.findall(r"'([^']*)'|(\S+)", command)]


def _run(argv: list[str], timeout: int, cwd: Path) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, f"stopped after {timeout} s (match_timeout_seconds)"
    except OSError as e:
        return -1, f"could not start {Path(argv[0]).name}: {e.strerror or e}"
    return done.returncode, done.stdout + done.stderr


def _tail(text: str, work: Path, lines: int) -> str:
    text = text.replace(str(work) + os.sep, "").replace(str(work), ".")
    return "\n".join(text.strip().splitlines()[-lines:])


def check(settings, index: str, name: str, source: str, cases: int | None = None, seed: int | None = None) -> dict:
    ok, why = available(settings)
    if not ok:
        raise ValueError(f"match_check isn't set up: {why}")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("candidate_source is empty")
    if len(source) > MAX_SOURCE_CHARS:
        raise ValueError(f"candidate_source has {len(source):,} characters; the most is {MAX_SOURCE_CHARS:,}")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,200}", name):
        raise ValueError("function_name is a function's name or address (letters, digits, _)")
    index_path = Path(str(index or "")).expanduser()
    if not index_path.is_file():
        raise ValueError("generated_index doesn't name a file")
    try:
        meta = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("generated_index isn't an index from 'rexmatch.py index'") from None
    if not isinstance(meta, dict) or not str(meta.get("format", "")).startswith("rexmatch-index/") \
            or not Path(str(meta.get("gen_dir", ""))).is_dir():
        raise ValueError("generated_index isn't an index from 'rexmatch.py index' (or its generated folder moved)")
    cases = int(cases or settings.match_cases)
    if not 1 <= cases <= 10_000_000:
        raise ValueError("cases is 1 to 10,000,000")
    seed = DEFAULT_SEED if seed in (None, "") else int(seed)
    if seed < 0:
        raise ValueError("seed is 0 or more")
    timeout = int(settings.match_timeout_seconds)
    tool = settings.resolved(settings.match_tool)
    top = settings.data_path / "match"
    top.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="check-", dir=str(top)))
    report = {"function": name, "passed": False}
    try:
        candidate, test, program, result = work / "candidate.cpp", work / "test.cpp", work / "test.bin", work / "result.json"
        candidate.write_text(source, encoding="utf-8")
        rc, out = _run([sys.executable, "-I", tool, "gen", str(index_path), name, "--candidate", str(candidate),
                        "-o", str(test)], GEN_TIMEOUT_SECONDS, work)
        if rc != 0 or not test.is_file():
            return {**report, "stage": "gen", "problem": _tail(out, work, COMPILE_ERROR_LINES) or f"exit {rc}"}
        rc, out = _run([sys.executable, "-I", tool, "cmd", "--cxx", settings.match_compiler, "--sdk-include",
                        settings.resolved(settings.match_sdk_include), "--gen-dir", str(meta["gen_dir"]),
                        "-o", str(program), str(test)], GEN_TIMEOUT_SECONDS, work)
        if rc != 0 or not out.strip():
            return {**report, "stage": "compile", "problem": _tail(out, work, COMPILE_ERROR_LINES) or f"exit {rc}"}
        compile_argv = _words(out.strip().splitlines()[-1])
        if settings.match_wrap:
            compile_argv = shlex.split(settings.match_wrap) + compile_argv
        rc, out = _run(compile_argv, timeout, work)
        if rc != 0 or not program.is_file():
            errors = [line for line in out.splitlines() if "error" in line.lower()]
            text = "\n".join(errors[:COMPILE_ERROR_LINES]) if errors else out
            return {**report, "stage": "compile", "problem": _tail(text, work, COMPILE_ERROR_LINES) or f"exit {rc}"}
        run_argv = [str(program), "--cases", str(cases), "--seed", str(seed), "--json", str(result)]
        if settings.match_image:
            run_argv += ["--image", settings.resolved(settings.match_image)]
        rc, out = _run(run_argv, timeout, work)
        try:
            numbers = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {**report, "stage": "run", "problem": f"the test program didn't finish (exit {rc}): "
                                                         + _tail(out, work, 8)}
        differed = int(numbers.get("differed", numbers.get("failed", 1)))
        report.update({"stage": "run", "passed": rc == 0 and differed == 0, "cases": cases, "seed": seed,
                       "matched": numbers.get("matched"), "differed": differed,
                       "inconclusive": numbers.get("inconclusive", 0), "both_escaped": numbers.get("both_escaped", 0),
                       "image": bool(settings.match_image)})
        if not report["passed"]:
            first = str(numbers.get("first_failure") or _tail(out, work, 8))
            report["first_difference"] = first[:MAX_REPORT_CHARS]
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)
