"""Task type for running CoD3 & GPU/Memory hardware oracle suites in the Jobs tab (no LLM)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import cod3_oracle_tests, cod3_overnight_oracle, config, gpu_mem_oracle_tests

VALID_SUITES = ("cod3", "cod3_overnight", "gpu_mem")
VALID_MODES = ("offline", "ps3", "x360", "compare", "both")


class Cod3OracleTask:
    kind = "cod3_oracle"

    def start(self, spec: dict[str, Any]) -> dict[str, Any]:
        suite = str(spec.get("suite") or "cod3").strip().lower()
        if suite not in VALID_SUITES:
            raise ValueError(f"cod3_oracle suite must be one of {', '.join(VALID_SUITES)}")
        mode = str(spec.get("mode") or "x360").strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"cod3_oracle mode must be one of {', '.join(VALID_MODES)}")
        pack = str(spec.get("pack") or "all").strip().lower()
        hours = float(spec.get("hours") if spec.get("hours") is not None else 8.0)
        loops = int(spec.get("loops") if spec.get("loops") is not None else 0)
        cases_per_cycle = int(spec.get("cases_per_cycle") if spec.get("cases_per_cycle") is not None else 250)
        return {
            "suite": suite,
            "mode": mode,
            "pack": pack,
            "console_id": str(spec.get("console_id") or "").strip().lower(),
            "assigned_console_id": "",
            "hours": hours,
            "loops": loops,
            "cases_per_cycle": cases_per_cycle,
            "config_path": spec.get("config_path"),
            "status": "working",
            "run_dir": "",
            "progress_pct": 0.0,
            "report_path": "",
            "summary_text": "",
        }

    def step(self, state: dict[str, Any], _llm: Any) -> None:
        s = None
        cfg = state.get("config_path")
        if state.get("mode") != "offline" or cfg:
            try:
                s = config.load(cfg)
            except Exception:  # noqa: BLE001
                s = None

        suite = state.get("suite", "cod3")
        mode = state.get("mode", "x360")
        pack = state.get("pack", "all")
        unit_id = str(state.get("assigned_console_id") or state.get("console_id") or "").strip().lower()
        unit_runner = None
        if unit_id and mode in ("ps3", "x360"):
            from .. import consoles
            def _unit_runner(settings, cmd, args=(), on=None, **kw):
                return consoles.run_client(settings, cmd, args, on=unit_id, **kw)
            unit_runner = _unit_runner

        if suite == "cod3_overnight":
            res = cod3_overnight_oracle.Cod3OvernightRunner(s).run(
                mode=mode,
                hours=float(state.get("hours", 8.0)),
                loops=int(state.get("loops", 0)),
                cases_per_cycle=int(state.get("cases_per_cycle", 250)),
                resume_dir=state.get("run_dir") or None,
                client_runner=unit_runner,
            )
            rep = Path(str(res.get("summary_path") or ""))
            state["run_dir"] = str(res.get("run_dir") or "")
            st_stats = res.get("stats") or {}
            state["progress_pct"] = float(st_stats.get("progress_pct", 0.0))
            stopped_by = st_stats.get("stopped_by", "")
            state["report_path"] = str(rep)
            text = rep.read_text(encoding="utf-8") if rep.is_file() else ""
            state["summary_text"] = text[:65536]
            state["ok"] = bool(res.get("ok"))
            state["status"] = "working" if stopped_by == "STOP_file" else "done"
            return
        elif suite == "gpu_mem":
            res = gpu_mem_oracle_tests.GpuMemSuiteRunner(s).run(mode=mode, pack=pack, client_runner=unit_runner)
            rep = Path(str(res.get("report_path") or ""))
        else:
            res = cod3_oracle_tests.Cod3OracleSuiteRunner(s).run(mode=mode, pack=pack, client_runner=unit_runner)
            rep = Path(str(res.get("report_path") or ""))

        state["report_path"] = str(rep)
        text = rep.read_text(encoding="utf-8") if rep.is_file() else ""
        state["summary_text"] = text[:65536]
        state["ok"] = bool(res.get("ok"))
        state["progress_pct"] = 100.0
        state["status"] = "done"

    def report(self, state: dict[str, Any]) -> str:
        body = state.get("summary_text") or ""
        rep = state.get("report_path") or ""
        unit_lbl = state.get("assigned_console_id") or state.get("console_id") or state.get("mode")
        header = (
            f"- **Suite:** `{state.get('suite')}` | **Mode:** `{state.get('mode')}` | **Unit:** `{unit_lbl}` | **Pack:** `{state.get('pack')}`\n"
            f"- **Report file:** `{rep}`\n\n"
        )
        return header + (body if body else "_No report text recorded._\n")
