"""Overnight, hands-off CoD3 PS3 & Xbox 360 Hardware Oracle Runner (zero LLM).

Designed to run unattended overnight against live PS3 and/or Xbox 360 consoles
(or in deterministic `--mode offline` soak mode), checkpointing every cycle to:

    data/reports/overnight-cod3-<timestamp>/
        progress.json
        results.jsonl
        SUMMARY.md
        MISMATCHES.md

Stops cleanly when `--hours` expires, `--loops` completes, a `STOP` file is
placed in the run directory, or `GARLIC_MASTER_OFF=1` (killswitch) is set.

CLI usage:
    python3 -m garlic_queue.cod3_overnight_oracle --mode x360 --hours 8
    python3 -m garlic_queue.cod3_overnight_oracle --mode compare --hours 8
    python3 -m garlic_queue.cod3_overnight_oracle --mode offline --loops 2 --cases-per-cycle 100
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import struct
import time
from typing import Any, Callable

from . import cod3_oracle_tests as c3
from . import config, consoles, gpu_mem_oracle_tests as gmt, killswitch, logs

_LOG = logs.get("cod3_overnight")
MAX_MISMATCH_MEMORY = 200

F32_EDGES: tuple[int, ...] = (
    0x00000000,  # +0.0
    0x80000000,  # -0.0
    0x3F800000,  # 1.0
    0xBF800000,  # -1.0
    0x40000000,  # 2.0
    0xC0000000,  # -2.0
    0x00000001,  # smallest +denormal
    0x80000001,  # smallest -denormal
    0x7F7FFFFF,  # FLT_MAX
    0xFF7FFFFF,  # -FLT_MAX
    0x7F800000,  # +Inf
    0xFF800000,  # -Inf
    0x7FC00001,  # +qNaN
    0xFFC00002,  # -qNaN
    0x7F800001,  # +sNaN
)

F64_EDGES: tuple[int, ...] = (
    0x0000000000000000,  # +0.0
    0x8000000000000000,  # -0.0
    0x3FF0000000000000,  # 1.0
    0xBFF0000000000000,  # -1.0
    0x4000000000000000,  # 2.0
    0x43E0000000000000,  # 2^63
    0xC3E0000000000000,  # -2^63
    0xC3E0000000000001,  # < -2^63
    0x0000000000000001,  # +denormal
    0x7FF0000000000000,  # +Inf
    0xFFF0000000000000,  # -Inf
    0x7FF8000000000001,  # +qNaN
    0xFFF8000000000002,  # -qNaN
    0x7FF0000000000001,  # +sNaN
)

INT64_EDGES: tuple[int, ...] = (
    0x0000000000000000,
    0x0000000000000001,
    0x000000007FFFFFFF,
    0x0000000080000000,
    0x00000000FFFFFFFF,
    0x0000000100000000,
    0x0000000180000000,
    0x7FFFFFFFFFFFFFFF,
    0x8000000000000000,
    0xFFFFFFFF80000000,
    0xFFFFFFFFFFFFFFFF,
)


def _rand_vec_hex(rng: random.Random) -> str:
    if rng.random() < 0.15:
        return f"0x{rng.getrandbits(128):032x}"
    lanes = [rng.choice(F32_EDGES) if rng.random() < 0.75 else rng.getrandbits(32) for _ in range(4)]
    return "0x" + "".join(f"{w:08x}" for w in lanes)


def _rand_f64_hex(rng: random.Random) -> str:
    v = rng.choice(F64_EDGES) if rng.random() < 0.75 else rng.getrandbits(64)
    return f"0x{v:016x}"


def _rand_i64_hex(rng: random.Random) -> str:
    v = rng.choice(INT64_EDGES) if rng.random() < 0.7 else rng.getrandbits(64)
    return f"0x{v:016x}"


def _expected_32bit_add_cr0(ra: int, rb: int) -> int:
    s32 = (ra + rb) & 0xFFFFFFFF
    return 0x80000000 if (s32 & 0x80000000) else (0x20000000 if s32 == 0 else 0x40000000)


def _expected_32bit_addc_ca(ra: int, rb: int) -> int:
    return 0x20000000 if (((ra & 0xFFFFFFFF) + (rb & 0xFFFFFFFF)) >> 32) & 1 else 0


class OvernightCaseGenerator:
    """Deterministic seeded generator for CoD3 overnight PS3/X360 oracle cases."""

    def __init__(self, seed: int = 20261216) -> None:
        self.rng = random.Random(seed)

    def generate_cycle(self, cycle_idx: int, count: int = 250) -> list[c3.Cod3OracleCase]:
        out: list[c3.Cod3OracleCase] = []
        r = self.rng
        for i in range(max(1, count)):
            bucket = i % 5
            cid = f"c{cycle_idx:04d}_{i:04d}"
            if bucket == 0:
                out.append(self._gen_32bit_cr_carry(cid, r))
            elif bucket == 1:
                out.append(self._gen_fpu_nan_fpscr(cid, r))
            elif bucket == 2:
                out.append(self._gen_vmx_shader(cid, r))
            elif bucket == 3:
                out.append(self._gen_d3d_pack(cid, r))
            else:
                out.append(self._gen_mem_endian_cache(cid, r))
        return out

    def _gen_32bit_cr_carry(self, cid: str, r: random.Random) -> c3.Cod3OracleCase:
        choice = r.randrange(5)
        ra_s, rb_s = _rand_i64_hex(r), _rand_i64_hex(r)
        ra, rb = int(ra_s, 16), int(rb_s, 16)
        if choice == 0:
            cr32 = _expected_32bit_add_cr0(ra, rb)
            return c3.Cod3OracleCase(
                case_id=f"{cid}_add_dot",
                pack="cod3_32bit_cr_carry",
                targets=("ps3", "x360"),
                op="add.",
                operands={"ra": ra_s, "rb": rb_s},
                sdk_ref="32-bit CR0",
                compare_expected_diff=True,
                expected_by_target={"x360": c3.ExpectedCheck({"cr": cr32}, {"cr": 0xE0000000})},
            )
        if choice == 1:
            ca32 = _expected_32bit_addc_ca(ra, rb)
            return c3.Cod3OracleCase(
                case_id=f"{cid}_addc_dot",
                pack="cod3_32bit_cr_carry",
                targets=("ps3", "x360"),
                op="addc.",
                operands={"ra": ra_s, "rb": rb_s},
                sdk_ref="32-bit XER[CA]",
                compare_expected_diff=True,
                expected_by_target={"x360": c3.ExpectedCheck({"xer": ca32}, {"xer": 0x20000000})},
            )
        if choice == 2:
            sh = r.choice((0, 1, 8, 16, 24, 31))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_rlwinm_dot",
                pack="cod3_32bit_cr_carry",
                targets=("ps3", "x360"),
                op="rlwinm.",
                operands={"ra": ra_s},
                imm=f"{sh},0,31",
                sdk_ref="32-bit rotate CR0",
                compare_expected_diff=True,
            )
        if choice == 3:
            sh = r.choice((0, 1, 15, 31, 32, 48, 63))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_sraw_dot",
                pack="cod3_32bit_cr_carry",
                targets=("ps3", "x360"),
                op="sraw.",
                operands={"ra": ra_s, "rb": str(sh)},
                sdk_ref="Patch 0357",
            )
        return c3.Cod3OracleCase(
            case_id=f"{cid}_subfc_dot",
            pack="cod3_32bit_cr_carry",
            targets=("ps3", "x360"),
            op="subfc.",
            operands={"ra": ra_s, "rb": rb_s},
            sdk_ref="32-bit borrow",
            compare_expected_diff=True,
        )

    def _gen_fpu_nan_fpscr(self, cid: str, r: random.Random) -> c3.Cod3OracleCase:
        rn = r.randrange(4)
        op = r.choice(("fsel", "fctid", "fctidz", "fctiwz", "fmadd", "fmadds", "fnmsub", "fadds", "fdivs"))
        fa, fb, fc = _rand_f64_hex(r), _rand_f64_hex(r), _rand_f64_hex(r)
        if op == "fsel":
            want = c3._eval_fsel(int(fa, 16), int(fc, 16), int(fb, 16))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_fsel",
                pack="cod3_fpu_nan_fpscr",
                targets=("ps3", "x360"),
                op="fsel",
                operands={"fa": fa, "fb": fb, "fc": fc},
                sdk_ref="Patch 0368",
                expected_by_target={
                    "x360": c3.ExpectedCheck({"fd": want}),
                    "ps3": c3.ExpectedCheck({"fd": want}),
                },
            )
        return c3.Cod3OracleCase(
            case_id=f"{cid}_{op}_rn{rn}",
            pack="cod3_fpu_nan_fpscr",
            targets=("ps3", "x360"),
            op=op,
            operands={"fa": fa, "fb": fb, "fc": fc, "fpscr": hex(rn)},
            sdk_ref="0353/0358/0360/0375",
        )

    def _gen_vmx_shader(self, cid: str, r: random.Random) -> c3.Cod3OracleCase:
        op = r.choice((
            "vmaxfp", "vminfp", "vcmpbfp.",
            "vmaxfp128", "vminfp128", "vcmpbfp128", "vcmpbfp128.",
            "vcmpeqfp128", "vcmpeqfp128.", "vcmpgefp128", "vcmpgefp128.", "vcmpgtfp128", "vcmpgtfp128.",
            "vmaddfp128", "vmaddcfp128", "vnmsubfp128", "vmulfp128", "vaddfp128", "vsubfp128",
            "vmsum3fp128", "vmsum4fp128",
            "vrefp", "vrsqrtefp", "vexptefp", "vlogefp",
            "vrefp128", "vrsqrtefp128", "vexptefp128", "vlogefp128",
            "vpkshss128", "vpkshus128", "vpkswss128", "vpkswus128", "vpkuwus128",
            "vupkhsh", "vupklsh", "vcfsx", "vcfux", "vctsxs", "vctuxs", "vperm128",
        ))
        ps3_shared = {
            "vmaxfp", "vminfp", "vcmpbfp.", "vrefp", "vrsqrtefp", "vexptefp", "vlogefp",
            "vupkhsh", "vupklsh", "vcfsx", "vcfux", "vctsxs", "vctuxs",
        }
        targets = ("ps3", "x360") if op in ps3_shared else ("x360",)
        est = op in ("vrefp", "vrsqrtefp", "vexptefp", "vlogefp")
        imm = "0" if op in ("vcfsx", "vcfux", "vctsxs", "vctuxs") else ""
        return c3.Cod3OracleCase(
            case_id=f"{cid}_{op.rstrip('.')}",
            pack="cod3_vmx_vmx128_shader",
            targets=targets,
            op=op,
            operands={"va": _rand_vec_hex(r), "vb": _rand_vec_hex(r), "vc": _rand_vec_hex(r)},
            imm=imm,
            sdk_ref="GPU shader/vertex ALU",
            compare_expected_diff=est,
        )

    def _gen_d3d_pack(self, cid: str, r: random.Random) -> c3.Cod3OracleCase:
        tp = r.randrange(8) if r.random() < 0.8 else r.randrange(28)
        if r.random() < 0.5:
            pk = r.choice((0, 1, 2, 3))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_vpkd3d128_t{tp}_{pk}",
                pack="cod3_d3d_vertex_packing",
                targets=("x360",),
                op="vpkd3d128",
                operands={"vb": _rand_vec_hex(r)},
                imm=f"{tp},{pk}",
                sdk_ref="Xenos D3D pack",
            )
        return c3.Cod3OracleCase(
            case_id=f"{cid}_vupkd3d128_t{tp}",
            pack="cod3_d3d_vertex_packing",
            targets=("x360",),
            op="vupkd3d128",
            operands={"vb": _rand_vec_hex(r)},
            imm=str(tp),
            sdk_ref="Xenos D3D unpack",
        )

    def _gen_mem_endian_cache(self, cid: str, r: random.Random) -> c3.Cod3OracleCase:
        op = r.choice((
            "lwbrx", "lhbrx", "stwbrx", "sthbrx",
            "dcbz", "dcbz128",
            "lvlx128", "lvrx128", "stvlx128", "stvrx128",
            "lvewx128", "stvewx128",
        ))
        if op in ("dcbz", "dcbz128"):
            off = r.choice((0, 32, 64, 128))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_{op}_{off}",
                pack="cod3_mem_endian_cache",
                targets=("x360",),
                op=op,
                operands={"rb": str(off)},
                sdk_ref="Xenon cache line",
            )
        if op in ("lvewx128", "stvewx128"):
            off = r.choice((0, 4, 8, 12))
            return c3.Cod3OracleCase(
                case_id=f"{cid}_{op}_{off}",
                pack="cod3_mem_endian_cache",
                targets=("x360",),
                op=op,
                operands={"vd": _rand_vec_hex(r), "rb": str(off)},
                sdk_ref="Patch 0367",
            )
        off = r.randrange(16)
        if op in ("lwbrx", "lhbrx", "stwbrx", "sthbrx"):
            off &= ~3 if op in ("lwbrx", "stwbrx") else ~1
        return c3.Cod3OracleCase(
            case_id=f"{cid}_{op}_{off}",
            pack="cod3_mem_endian_cache",
            targets=("x360",),
            op=op,
            operands={"rd": _rand_i64_hex(r), "vd": _rand_vec_hex(r), "rb": str(off)},
            sdk_ref="GPU ringbuffer / native-layout",
        )


class Cod3OvernightRunner:
    """Hands-off overnight runner with JSONL/Markdown checkpointing & STOP support."""

    def __init__(self, settings: Any = None, *, suite_root: Path | None = None) -> None:
        self.settings = settings
        self.suite_root = (suite_root or Path(__file__).resolve().parent.parent).resolve()

    def _base_reports_dir(self) -> Path:
        if self.settings is not None and getattr(self.settings, "data_path", None):
            d = Path(self.settings.data_path) / "reports"
        else:
            d = self.suite_root / "data" / "reports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def run(
        self,
        *,
        mode: str = "x360",
        hours: float = 8.0,
        loops: int = 0,
        cases_per_cycle: int = 250,
        seed: int = 20261216,
        retry_sleep: float = 30.0,
        resume_dir: Path | str | None = None,
        client_runner: Callable[..., tuple[int, str]] | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        m = (mode or "x360").strip().lower()
        if m not in ("offline", "ps3", "x360", "both", "compare"):
            raise ValueError(f"Unsupported mode {mode!r}; use offline, ps3, x360, both, or compare.")
        def _assert_ks(action: str) -> None:
            if self.settings is None:
                return
            killswitch.assert_active(self.settings, action)
            if m in ("ps3", "x360"):
                killswitch.assert_console_active(self.settings, m, action)
            elif m in ("both", "compare"):
                for _cid in ("ps3", "x360"):
                    killswitch.assert_console_active(self.settings, _cid, action)

        _assert_ks(f"CoD3 overnight oracle ({m})")

        resumed = False
        if resume_dir and Path(resume_dir).is_dir():
            run_dir = Path(resume_dir)
            resumed = True
        else:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            run_dir = self._base_reports_dir() / f"overnight-cod3-{m}-{ts}"
            run_dir.mkdir(parents=True, exist_ok=True)
        stop_file = run_dir / "STOP"
        if resumed:
            stop_file.unlink(missing_ok=True)
        jsonl_path = run_dir / "results.jsonl"
        progress_path = run_dir / "progress.json"
        summary_path = run_dir / "SUMMARY.md"
        mismatch_path = run_dir / "MISMATCHES.md"

        def _say(msg: str) -> None:
            if log_fn:
                log_fn(msg)

        prior: dict[str, Any] = {}
        if resumed and progress_path.is_file():
            try:
                prior = json.loads(progress_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                prior = {}

        prior_elapsed = float(prior.get("elapsed_sec") or 0.0)
        cycle = int(prior.get("cycles_done") or 0)
        gen = OvernightCaseGenerator(seed=seed + cycle)
        runner = client_runner or consoles.run_client
        gpu_offline = gmt.run_offline_gpu_mem_checks(self.suite_root)
        gpu_offline_ok = all(c["ok"] for c in gpu_offline)
        start_t = time.monotonic()
        target_sec = max(0.0, hours) * 3600.0
        remaining_sec = max(0.0, target_sec - prior_elapsed) if hours > 0 else float("inf")
        deadline = start_t + remaining_sec if hours > 0 else float("inf")

        def _calc_pct(cur_cycles: int, cur_elapsed: float) -> float:
            if loops > 0:
                return round(min(100.0, 100.0 * cur_cycles / loops), 1)
            if target_sec > 0:
                return round(min(100.0, 100.0 * cur_elapsed / target_sec), 1)
            return 0.0

        stats: dict[str, Any] = {
            "mode": m,
            "run_dir": str(run_dir),
            "started_utc": str(prior.get("started_utc") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
            "gpu_tiling_precheck_ok": gpu_offline_ok,
            "cycles_done": cycle,
            "total_cases": int(prior.get("total_cases") or 0),
            "passed": int(prior.get("passed") or 0),
            "mismatches": int(prior.get("mismatches") or 0),
            "expected_diffs": int(prior.get("expected_diffs") or 0),
            "console_errors": int(prior.get("console_errors") or 0),
            "target_hours": hours,
            "target_loops": loops,
            "resume_count": int(prior.get("resume_count") or 0) + (1 if resumed else 0),
            "progress_pct": _calc_pct(cycle, prior_elapsed),
            "elapsed_sec": round(prior_elapsed, 1),
            "stopped_by": "running",
        }
        mismatch_rows: list[str] = []
        mismatch_truncated = False
        if not mismatch_path.is_file():
            mismatch_path.write_text("# CoD3 Overnight Mismatches\n\nNone.\n", encoding="utf-8")

        _say(f"=== CoD3 Overnight Oracle (no LLM): mode={m}, hours={hours}, loops={loops}, resumed={resumed}, dir={run_dir} ===")
        _LOG.info("overnight start mode=%s hours=%s loops=%s resumed=%s dir=%s", m, hours, loops, resumed, run_dir)

        while True:
            if stop_file.exists():
                stats["stopped_by"] = "STOP_file"
                break
            _assert_ks(f"CoD3 overnight oracle cycle {cycle}")
            if loops > 0 and cycle >= loops:
                stats["stopped_by"] = "loops_complete"
                break
            if hours > 0 and time.monotonic() >= deadline and (cycle > 0 or prior_elapsed >= target_sec):
                stats["stopped_by"] = "hours_complete"
                break

            cycle += 1
            cases = gen.generate_cycle(cycle, count=cases_per_cycle)
            cycle_errors = 0

            with jsonl_path.open("a", encoding="utf-8") as jf:
                for tc in cases:
                    if stop_file.exists():
                        break
                    _assert_ks(f"CoD3 overnight oracle cycle {cycle} case {tc.case_id}")
                    if m == "offline":
                        rec = {"cycle": cycle, "case_id": tc.case_id, "op": tc.op, "status": "OFFLINE_OK"}
                        jf.write(json.dumps(rec) + "\n")
                        stats["total_cases"] += 1
                        stats["passed"] += 1
                        continue

                    wanted = ("ps3", "x360") if m in ("both", "compare") else (m,)
                    replies: dict[str, dict[str, Any]] = {}
                    raw_errs: dict[str, str] = {}
                    for wt in wanted:
                        if wt not in tc.targets:
                            continue
                        args = ["--op", tc.op, "--operands", json.dumps(tc.operands)]
                        if tc.imm:
                            args += ["--imm", tc.imm]
                        try:
                            rc, out = runner(self.settings, "exec", args, on=wt, timeout=30)
                        except Exception as exc:  # noqa: BLE001
                            rc, out = 1, str(exc)
                        if rc == 0:
                            try:
                                replies[wt] = json.loads(out)
                            except json.JSONDecodeError:
                                raw_errs[wt] = "bad_json"
                        else:
                            raw_errs[wt] = out[:100]

                    stats["total_cases"] += 1
                    if raw_errs:
                        cycle_errors += 1
                        stats["console_errors"] += 1
                        rec = {"cycle": cycle, "case_id": tc.case_id, "op": tc.op, "status": "CONSOLE_ERR", "err": raw_errs}
                    elif m == "compare" and "ps3" in replies and "x360" in replies:
                        jp, jx = replies["ps3"], replies["x360"]
                        vp_st, vp_msg = c3.verify_console_reply(tc, "ps3", jp)
                        vx_st, vx_msg = c3.verify_console_reply(tc, "x360", jx)
                        same = (jp.get("vd") == jx.get("vd") and jp.get("fd") == jx.get("fd")
                                and jp.get("rd") == jx.get("rd") and jp.get("cr") == jx.get("cr")
                                and jp.get("xer") == jx.get("xer"))
                        if "MISMATCH" in (vp_st, vx_st):
                            st = "MISMATCH"
                            stats["mismatches"] += 1
                            if len(mismatch_rows) < MAX_MISMATCH_MEMORY:
                                mismatch_rows.append(f"- `{tc.case_id}` (`{tc.op}`): PS3={vp_st}:{vp_msg} | X360={vx_st}:{vx_msg}")
                            else:
                                mismatch_truncated = True
                        elif same:
                            st = "MATCH"
                            stats["passed"] += 1
                        else:
                            st = "EXPECTED_DIFF" if tc.compare_expected_diff else "DIFF"
                            stats["expected_diffs" if tc.compare_expected_diff else "passed"] += 1
                        rec = {"cycle": cycle, "case_id": tc.case_id, "op": tc.op, "status": st}
                    else:
                        st_all = "PASS"
                        msg_all: dict[str, str] = {}
                        for wt, rep in replies.items():
                            vst, vmsg = c3.verify_console_reply(tc, wt, rep)
                            msg_all[wt] = f"{vst}: {vmsg}"
                            if vst == "MISMATCH":
                                st_all = "MISMATCH"
                        if st_all == "MISMATCH":
                            stats["mismatches"] += 1
                            if len(mismatch_rows) < MAX_MISMATCH_MEMORY:
                                mismatch_rows.append(f"- `{tc.case_id}` (`{tc.op}`): {msg_all}")
                            else:
                                mismatch_truncated = True
                        else:
                            stats["passed"] += 1
                        rec = {"cycle": cycle, "case_id": tc.case_id, "op": tc.op, "status": st_all, "detail": msg_all}
                    jf.write(json.dumps(rec) + "\n")

            stats["cycles_done"] = cycle
            total_elapsed = prior_elapsed + (time.monotonic() - start_t)
            stats["elapsed_sec"] = round(total_elapsed, 1)
            stats["progress_pct"] = _calc_pct(cycle, total_elapsed)
            progress_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
            summary_path.write_text(
                "\n".join([
                    f"# CoD3 Overnight Hardware Oracle Summary ({m.upper()})",
                    "",
                    f"- **Started (UTC):** `{stats['started_utc']}` | **Elapsed:** `{stats['elapsed_sec']}s` | **Progress:** `{stats['progress_pct']}%` (resumes: `{stats['resume_count']}`)",
                    f"- **LLM Required:** `No (deterministic)` | **GPU Tiling/Format Pre-Check:** `{'PASS' if gpu_offline_ok else 'FAIL'}`",
                    f"- **Cycles Done:** `{stats['cycles_done']}` | **Total Cases:** `{stats['total_cases']}`",
                    f"- **Passed:** `{stats['passed']}` | **Mismatches:** `{stats['mismatches']}` | **Expected Diffs:** `{stats['expected_diffs']}` | **Console Errors:** `{stats['console_errors']}`",
                    f"- **Stop control:** Create `{stop_file}` to stop gracefully.",
                    "",
                ]),
                encoding="utf-8",
            )
            if mismatch_rows:
                m_body = "\n".join(mismatch_rows)
                if mismatch_truncated:
                    m_body += f"\n\n_(Showing first {MAX_MISMATCH_MEMORY}; see results.jsonl for all {stats['mismatches']}.)_\n"
                mismatch_path.write_text("# CoD3 Overnight Mismatches\n\n" + m_body + "\n", encoding="utf-8")
            _say(f"  [CYCLE {cycle}] total={stats['total_cases']} passed={stats['passed']} mismatch={stats['mismatches']} err={stats['console_errors']}")
            _LOG.info("cycle=%d total=%d passed=%d mismatch=%d err=%d", cycle, stats["total_cases"], stats["passed"], stats["mismatches"], stats["console_errors"])

            if m != "offline" and cycle_errors >= len(cases) and retry_sleep > 0:
                _say(f"  [BACKOFF] All {len(cases)} cases failed (console offline/busy); sleeping {retry_sleep}s...")
                time.sleep(retry_sleep)

        total_elapsed = prior_elapsed + (time.monotonic() - start_t)
        stats["elapsed_sec"] = round(total_elapsed, 1)
        stats["progress_pct"] = 100.0 if stats["stopped_by"] in ("loops_complete", "hours_complete") else _calc_pct(cycle, total_elapsed)
        progress_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
        _say(f"[OVERNIGHT DONE] stopped_by={stats['stopped_by']} summary={summary_path}")
        return {
            "ok": stats["mismatches"] == 0,
            "stats": stats,
            "run_dir": str(run_dir),
            "summary_path": str(summary_path),
            "progress_path": str(progress_path),
            "jsonl_path": str(jsonl_path),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run overnight hands-off CoD3 PS3/X360 oracle tests (no LLM).")
    parser.add_argument("--mode", default="x360", choices=["offline", "ps3", "x360", "both", "compare"])
    parser.add_argument("--hours", type=float, default=8.0, help="Max hours to run (default: 8.0)")
    parser.add_argument("--loops", type=int, default=0, help="Optional max cycle count (0 = run until --hours)")
    parser.add_argument("--cases-per-cycle", type=int, default=250, help="Cases generated per cycle")
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--retry-sleep", type=float, default=30.0)
    parser.add_argument("--config", default=None, help="Optional settings.toml path")
    args = parser.parse_args(argv)
    s = None
    if args.mode != "offline" or args.config:
        try:
            s = config.load(args.config)
        except Exception:  # noqa: BLE001
            s = None
    res = Cod3OvernightRunner(s).run(
        mode=args.mode,
        hours=args.hours,
        loops=args.loops,
        cases_per_cycle=args.cases_per_cycle,
        seed=args.seed,
        retry_sleep=args.retry_sleep,
        log_fn=print,
    )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
