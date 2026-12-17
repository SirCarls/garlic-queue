"""Batches of instructions for the console oracle, run by you from the window or the command line, no model needed.

A batch file is JSON Lines: one case per line, e.g.
    {"op": "fadd", "operands": {"fa": "0x3ff8000000000000", "fb": "0x7ff0000000000000"}, "tag": "1.5+inf"}
Optional in a case:
    "imm"         the instruction's immediates, e.g. [8, 0] for vrlimi128 (or 5 for one)
    "expect"      the answer it should give, {"fd": "0x...", "cr": "0x..."} (or "expect_fd"); checked
    "mask"        {"cr": "0xf0000000"}: compare only these bits of a field (the rest is undefined or not asked about)
    "models"      {"name": {"vd": "..."}}: answers different sources predict when nobody knows the right one. The
                  summary says how often the console agreed with each, per instruction; it is never an error.
    "risky"       true: sent in a request of its own, so if the console stops, it is known which case did it
Lines that are empty or start with # are skipped. Each run writes two files into
<data folder>/oracle-batches/<batch name>-<time>/:
    results.jsonl   every case with the console's full answer
    SUMMARY.txt     the counts and only the cases that differ or got no answer (read this one)
"""
import json
import time
from pathlib import Path

from . import consoles

MAX_CASES = 20000       # a batch this size is hours of single requests: use the oracle's sweep for more
CHUNK = 2000            # cases per run of the oracle's client (it sends them up to 400 at a time)
NO_ANSWER_LIMIT = 5     # stop when the first requests all fail: the app isn't open or the address is wrong


def _fields(case, name, number):
    """A case's {field: "0x..."} object, checked."""
    got = dict(case.get(name) or {})
    if not all(isinstance(v, str) for v in got.values()):
        raise ValueError(f'line {number}: "{name}" values must be strings such as "0x7ff8000000000000"')
    return got


def load_cases(path):
    """The batch file's cases. Raises ValueError naming the line that is wrong."""
    cases = []
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"line {number} isn't JSON ({e.msg})") from None
            if not isinstance(case, dict) or not isinstance(case.get("op"), str) or not case["op"].strip():
                raise ValueError(f'line {number} needs an "op", e.g. {{"op": "fadd", "operands": {{...}}}}')
            operands = case.get("operands", {})
            if not isinstance(operands, dict):
                raise ValueError(f'line {number}: "operands" must be an object, e.g. {{"fa": "0x..."}}')
            expect, mask = _fields(case, "expect", number), _fields(case, "mask", number)
            if isinstance(case.get("expect_fd"), str):
                expect["fd"] = case["expect_fd"]
            imm = case.get("imm", [])
            imm = [imm] if isinstance(imm, int) else imm
            if not isinstance(imm, list) or not all(isinstance(i, int) for i in imm):
                raise ValueError(f'line {number}: "imm" must be whole numbers, e.g. [8, 0]')
            row = {"op": case["op"].strip(), "operands": operands, "tag": str(case.get("tag", "")), "expect": expect}
            if imm:
                row["imm"] = imm
            if mask:
                row["mask"] = mask
            if case.get("models"):
                row["models"] = {str(name): _fields(case["models"], name, number) for name in case["models"]}
            if case.get("risky"):
                row["risky"] = True
            cases.append(row)
            if len(cases) > MAX_CASES:
                raise ValueError(f"more than {MAX_CASES} cases: split the file, or use the oracle's sweep")
    if not cases:
        raise ValueError("no cases in the file")
    return cases


def parse_answer(output):
    """The console's answer (a dict) out of the client's output, or None."""
    start, end = output.find("{"), output.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        answer = json.loads(output[start:end + 1])
    except json.JSONDecodeError:
        return None
    return answer if isinstance(answer, dict) else None


def _bits(field, text):
    """A register's bits from its text, or None. Vector registers are hex digits with or without 0x."""
    try:
        return int(str(text).strip(), 16 if field in ("vd", "va", "vb", "vc", "mem") else 0)
    except ValueError:
        return None


def _same(field, got, want, mask=None):
    a, b = _bits(field, got), _bits(field, want)
    if a is None or b is None:
        return str(got).strip().lower() == str(want).strip().lower()
    bits = _bits(field, mask) if mask is not None else None
    return a == b if bits is None else a & bits == b & bits


def _wrong(answer, want, mask):
    """{field: (got, wanted)} for the fields that differ."""
    return {k: (answer.get(k), v) for k, v in want.items() if not _same(k, answer.get(k, ""), v, mask.get(k))}


def run_one(settings, on, op, operands, run_client=None, imm=()):
    """One instruction. Returns (answer dict or None, the client's output)."""
    run_client = run_client or consoles.run_client
    args = ["--op", op, "--operands", json.dumps(operands)] + (["--imm", ",".join(map(str, imm))] if imm else [])
    code, output = run_client(settings, "exec", args, on=on)
    answer = parse_answer(output) if code == 0 else None
    return answer, output


def run_many(settings, on, cases, folder, run_client=None):
    """Cases in one go through the client's `cases` command, up to 400 in a request. Returns ([answers], output); when
    the console stops on the way there are fewer answers than cases, and the first missing one is in the request it
    stopped on. A `risky` list goes one case to a request."""
    run_client = run_client or consoles.run_client
    src, dst = folder / "sending.jsonl", folder / "answers.jsonl"
    src.write_text("".join(json.dumps({"op": c["op"], "imm": c.get("imm", []), "operands": c["operands"]}) + "\n"
                           for c in cases), encoding="utf-8")
    dst.unlink(missing_ok=True)
    try:
        _, output = run_client(settings, "cases", ["--in", str(src), "--out", str(dst), "--cases", str(len(cases)),
                                                   "--group", "1" if cases[0].get("risky") else "400"], on=on)
        answers = [json.loads(line) for line in dst.read_text(encoding="utf-8").splitlines()] if dst.is_file() else []
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
    return answers, output


def _groups(cases, size):
    """Runs of up to `size` cases that are all risky or all not."""
    at = 0
    while at < len(cases):
        end = at + 1
        while end < len(cases) and end - at < size and bool(cases[end].get("risky")) == bool(cases[at].get("risky")):
            end += 1
        yield cases[at:end]
        at = end


def _model_lines(tally):
    """The summary's table of which prediction the console agreed with, per instruction."""
    if not tally:
        return []
    lines = ["Which prediction the console agreed with (cases that fit / cases):"]
    for op, (total, fits) in sorted(tally.items()):
        lines.append(f"  {op:16s} " + ", ".join(f"{name} {hit}/{of}" for name, (hit, of) in sorted(fits.items()))
                     + f"  ({total} cases)")
    return lines


def run_batch(settings, path, on="ps3", log=print, stop=None, run_client=None, out_root=None, chunk=None):
    """Runs the batch file on a console. Returns (summary text, folder with results.jsonl and SUMMARY.txt). `chunk` is
    how many cases go to the client at a time (default CHUNK); 1 asks for them one by one with `exec`."""
    path = Path(path)
    cases = load_cases(path)
    root = Path(out_root) if out_root else Path(settings.data_path) / "oracle-batches"
    folder = root / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    folder.mkdir(parents=True, exist_ok=True)
    chunk = chunk if chunk is not None else (CHUNK if run_client is None else 1)
    counts = {"match": 0, "different": 0, "recorded": 0, "no answer": 0}
    problems, done, stopped, tally = [], 0, "", {}

    def judge(case, answer, output, out):
        what = f'{case["op"]} {case["tag"]} ' + (f'imm {case["imm"]} ' if case.get("imm") else "") \
            + json.dumps(case["operands"])
        if answer is None or "error" in answer:
            verdict = "no answer"
            problems.append(f"NO ANSWER: {what}: " + " ".join(output.split())[-160:])
        else:
            mask = case.get("mask", {})
            if case["expect"]:
                wrong = _wrong(answer, case["expect"], mask)
                verdict = "different" if wrong else "match"
                if wrong:
                    problems.append(f"DIFFERENT: {what}: "
                                    + ", ".join(f"{k} expected {v} got {g}" for k, (g, v) in wrong.items()))
            else:
                verdict = "recorded"
            if case.get("models"):
                total, fits = tally.get(case["op"], (0, {}))
                for name, want in case["models"].items():
                    hit, of = fits.get(name, (0, 0))
                    fits[name] = (hit + (not _wrong(answer, want, mask)), of + 1)
                tally[case["op"]] = (total + 1, fits)
        counts[verdict] += 1
        out.write(json.dumps({**case, "verdict": verdict, "answer": answer}) + "\n")

    with open(folder / "results.jsonl", "w", encoding="utf-8") as out:
        if chunk <= 1:
            for case in cases:
                if stop is not None and stop.is_set():
                    stopped = "Stopped by you"
                    break
                try:
                    answer, output = run_one(settings, on, case["op"], case["operands"], run_client,
                                             case.get("imm", ()))
                except (ValueError, RuntimeError) as e:  # no address, the killswitch, a busy console
                    answer, output = None, str(e)
                done += 1
                judge(case, answer, output, out)
                out.flush()
                if counts["no answer"] >= NO_ANSWER_LIMIT and counts["no answer"] == done:
                    stopped = (f"Stopped: the first {NO_ANSWER_LIMIT} requests got no answer. Is the oracle app open "
                               "on the console, and is its address set?")
                    break
                if done % 20 == 0:
                    log(f"{done}/{len(cases)} ...")
        else:
            for group in _groups(cases, chunk):
                if stop is not None and stop.is_set():
                    stopped = "Stopped by you"
                    break
                try:
                    answers, output = run_many(settings, on, group, folder, run_client)
                except (ValueError, RuntimeError) as e:
                    answers, output = [], str(e)
                for case, answer in zip(group, answers):
                    judge(case, answer, output, out)
                done += min(len(answers), len(group))
                out.flush()
                if len(answers) < len(group):
                    judge(group[len(answers)], None, output, out)
                    done += 1
                    stopped = (f"Stopped: no answer from case {done} on. "
                               + ("Is the oracle app open on the console, and is its address set?" if done == 1 else
                                  "If the console also stopped responding, that case "
                                  + ("did it." if group[0].get("risky") else "or one sent with it did it.")))
                    break
                log(f"{done}/{len(cases)} ...")
    summary = (f"Batch {path.name} on {consoles.NAMES.get(on, on)}: {done} of {len(cases)} cases run. "
               f"{counts['match']} match, {counts['different']} different, {counts['recorded']} recorded without an "
               f"expectation, {counts['no answer']} got no answer.")
    models = _model_lines(tally)
    lines = [summary] + ([stopped] if stopped else []) + models + problems \
        + [f"Full answers: {folder / 'results.jsonl'}"]
    (folder / "SUMMARY.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return "\n".join(lines[:1 + bool(stopped)] + models + problems[:25]
                     + ([f"... and {len(problems) - 25} more in SUMMARY.txt"] if len(problems) > 25 else [])
                     + [f"Summary: {folder / 'SUMMARY.txt'}"]), folder
