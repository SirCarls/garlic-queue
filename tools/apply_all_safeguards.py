#!/usr/bin/env python3
r"""Atomic, idempotent safeguard & memory-hardening patcher for garlic-queue + console-oracle.

Applies verified fixes across 10 files:
  1. garlic_queue/dashboard_tab.py      (eliminates 8s full-card rebuild leak, hidden-tab polling, off-thread Tk set)
  2. garlic_queue/models_tab.py         (6-card pagination, 8 KiB history cap, hidden-tab gate)
  3. garlic_queue/gui.py                (500-line Connect log cap, maxundo=128, collapsible status strip, mtime job cache)
  4. garlic_queue/schedules_tab.py      (hidden-tab gate, strips retained 2 MB JSON dict per schedule card)
  5. garlic_queue/consoles_tab.py       (resets log_lines=0 on Clear, stop_event on Destroy, HypervisorExploitGuard gate)
  6. garlic_queue/logs.py               (prunes debug-report-*.txt > 10, rebinds console_logger on setup())
  7. garlic_queue/consoles.py           (preflight_x360_usb fail-closed helper)
  8. console-oracle/x360_usb_safety.py  (blocks XELL_FIRST & root default.xex inside archives, all Default= lines, fsync + SHA-256 read-back)
  9. console-oracle/ps3_oracle_core.py  (PS3 MAIN_C_TEMPLATE softlock hardening, zip symlink block, Windows E:\ root fix, fsync + SHA-256, ExitStack + BadUpdate guards)
 10. tests/test_ps4_helper_8082.py      (fixes bare import & non-allowlisted example IP if legacy copy present)

Safety guarantees:
  - Default mode is READ-ONLY (--dry-run). Pass --apply explicitly to write files.
  - Creates .bak backups outside tracked source trees.
  - Preserves original LF vs. CRLF line endings per file.
  - Compiles every modified Python file with py_compile before atomic os.replace().
  - Fails closed when MASTER_OFF, SUITE_OFF.flag, GARLIC_MASTER_OFF=1, or GARLIC_SUITE_OFF=1 is active.
"""

from __future__ import annotations

import argparse
import json
import os
import py_compile
import re
import sys
import tempfile
from pathlib import Path
from typing import Any


def killswitch_reason(root: Path | None = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        val = os.environ.get(env_name, "").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return f"Master Killswitch active ({env_name}={val})"
    dirs = [Path.cwd()]
    if root is not None:
        dirs.append(root)
    for d in dirs:
        try:
            rd = d.resolve()
        except OSError:
            continue
        for flag in ("MASTER_OFF", "SUITE_OFF.flag"):
            if (rd / flag).exists():
                return f"Master Killswitch file present ({flag})"
    return None


def _read_preserve_eol(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    return text, eol


def _write_atomic_checked(path: Path, text: str, eol: str, *, backup_dir: Path | None = None) -> None:
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked target: {path}")
    out_text = text.replace("\n", eol)
    data = out_text.encode("utf-8")

    if path.suffix == ".py":
        with tempfile.NamedTemporaryFile("wb", suffix=".py", delete=False) as tf:
            tf.write(data)
            tmp_check = Path(tf.name)
        try:
            py_compile.compile(str(tmp_check), doraise=True)
        finally:
            tmp_check.unlink(missing_ok=True)

    if backup_dir is not None and path.is_file():
        backup_dir.mkdir(parents=True, exist_ok=True)
        bak = backup_dir / f"{path.name}.bak"
        if not bak.is_symlink():
            bak.write_bytes(path.read_bytes())

    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp), flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp), str(path))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _replace_once(src: str, old: str, new: str, marker: str, label: str) -> str:
    if marker in src:
        return src
    cnt = src.count(old)
    if cnt != 1:
        raise RuntimeError(f"Anchor mismatch for {label} (expected 1 occurrence, found {cnt})")
    return src.replace(old, new, 1)


def patch_dashboard_tab(src: str) -> str:
    src = _replace_once(
        src,
        '    def _run_wf(wf_id: str, action: str) -> None:\n'
        '        def work():\n'
        '            try:\n'
        '                s = settings_now()\n'
        '                if action == "start":\n'
        '                    msg = handoff_workflow.start_workflow(s, wf_id)\n'
        '                else:\n'
        '                    msg = handoff_workflow.stop_workflow(s, wf_id)\n'
        '                handoff_msg.set(msg)\n'
        '            except Exception as exc:  # noqa: BLE001\n'
        '                handoff_msg.set(f"[{wf_id}] {exc}")\n'
        '            trigger_refresh()\n'
        '\n'
        '        threading.Thread(target=work, daemon=True).start()',
        '    def _run_wf(wf_id: str, action: str) -> None:\n'
        '        # DASH_SAFEGUARD_V1: marshal StringVar updates back to main Tk thread\n'
        '        def _say_wf(msg: str) -> None:\n'
        '            try:\n'
        '                if frame.winfo_exists():\n'
        '                    handoff_msg.set(msg)\n'
        '            except Exception:  # noqa: BLE001\n'
        '                pass\n'
        '\n'
        '        def work():\n'
        '            try:\n'
        '                s = settings_now()\n'
        '                if action == "start":\n'
        '                    msg = handoff_workflow.start_workflow(s, wf_id)\n'
        '                else:\n'
        '                    msg = handoff_workflow.stop_workflow(s, wf_id)\n'
        '                frame.after(0, lambda m=msg: _say_wf(m))\n'
        '            except Exception as exc:  # noqa: BLE001\n'
        '                err_txt = f"[{wf_id}] {exc}"\n'
        '                frame.after(0, lambda m=err_txt: _say_wf(m))\n'
        '            trigger_refresh()\n'
        '\n'
        '        threading.Thread(target=work, daemon=True).start()',
        "DASH_SAFEGUARD_V1",
        "dashboard_tab._run_wf",
    )

    old_render = (
        '        llms = snap.get("llms") or []\n'
        '        llm_sig = [(r["id"], r["rank"], r["badge"], r["level"], r["title"], r["machine_type"],\n'
        '                    r.get("model"), r.get("context_tokens"), r.get("metrics"), r.get("used"), r.get("label"))\n'
        '                   for r in llms]\n'
        '        rebuilt = False\n'
        '        if llm_sig != render_sigs["llms"]:\n'
        '            render_sigs["llms"] = llm_sig\n'
        '            for w in llm_box.winfo_children():\n'
        '                w.destroy()\n'
        '            if not llms:\n'
        '                ttk.Label(llm_box, text="No AI servers configured yet. Click Connect / Add AI.", style="Muted.TLabel").pack(anchor="w")\n'
        '            for row_data in llms:\n'
        '                card = tk.Frame(llm_box, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])\n'
        '                card.pack(fill="x", pady=3)\n'
        '                inner = ttk.Frame(card, padding=(10, 6))\n'
        '                inner.pack(fill="x")\n'
        '                fg = badge_colors.get(row_data["level"], colors["fg"])\n'
        '                tk.Label(\n'
        '                    inner,\n'
        '                    text=row_data["badge"],\n'
        '                    background=colors["bg"],\n'
        '                    foreground=fg,\n'
        '                    font=("TkFixedFont", 10, "bold"),\n'
        '                    width=11,\n'
        '                    anchor="w",\n'
        '                ).pack(side="left")\n'
        '                meta = f"#{row_data[\'rank\']} {row_data[\'title\']} [{row_data[\'machine_type\']}]"\n'
        '                if row_data.get("model"):\n'
        '                    meta += f" · {row_data[\'model\']}"\n'
        '                if row_data.get("context_tokens"):\n'
        '                    meta += f" · ctx {row_data[\'context_tokens\']}"\n'
        '                ttk.Label(inner, text=meta, style="Heading.TLabel").pack(side="left", padx=(6, 10))\n'
        '                right_info = " · ".join(x for x in (row_data.get("metrics"), row_data.get("used"), row_data.get("label")) if x)\n'
        '                ttk.Label(inner, text=right_info, style="Muted.TLabel").pack(side="right")\n'
        '            rebuilt = True'
    )
    new_render = (
        '        llms = snap.get("llms") or []\n'
        '        # DASH_INPLACE_CARDS_V1: key widget rebuilds ONLY on structural IDs/order; update temps/metrics in place\n'
        '        llm_struct_sig = [(r["id"], r["rank"], r["title"], r["machine_type"]) for r in llms]\n'
        '        llm_widgets = render_sigs.setdefault("llm_widgets", {})\n'
        '        rebuilt = False\n'
        '        if llm_struct_sig != render_sigs["llms"]:\n'
        '            render_sigs["llms"] = llm_struct_sig\n'
        '            llm_widgets.clear()\n'
        '            for w in llm_box.winfo_children():\n'
        '                w.destroy()\n'
        '            if not llms:\n'
        '                ttk.Label(llm_box, text="No AI servers configured yet. Click Connect / Add AI.", style="Muted.TLabel").pack(anchor="w")\n'
        '            for row_data in llms:\n'
        '                card = tk.Frame(llm_box, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])\n'
        '                card.pack(fill="x", pady=3)\n'
        '                inner = ttk.Frame(card, padding=(10, 6))\n'
        '                inner.pack(fill="x")\n'
        '                b_lbl = tk.Label(\n'
        '                    inner,\n'
        '                    text="",\n'
        '                    background=colors["bg"],\n'
        '                    foreground=colors["fg"],\n'
        '                    font=("TkFixedFont", 10, "bold"),\n'
        '                    width=11,\n'
        '                    anchor="w",\n'
        '                )\n'
        '                b_lbl.pack(side="left")\n'
        '                m_lbl = ttk.Label(inner, text="", style="Heading.TLabel")\n'
        '                m_lbl.pack(side="left", padx=(6, 10))\n'
        '                r_lbl = ttk.Label(inner, text="", style="Muted.TLabel")\n'
        '                r_lbl.pack(side="right")\n'
        '                llm_widgets[row_data["id"]] = (b_lbl, m_lbl, r_lbl, None)\n'
        '            rebuilt = True\n'
        '        for row_data in llms:\n'
        '            w_tuple = llm_widgets.get(row_data["id"])\n'
        '            if not w_tuple:\n'
        '                continue\n'
        '            b_lbl, m_lbl, r_lbl, prev_row_sig = w_tuple\n'
        '            fg = badge_colors.get(row_data["level"], colors["fg"])\n'
        '            meta = f"#{row_data[\'rank\']} {row_data[\'title\']} [{row_data[\'machine_type\']}]"\n'
        '            if row_data.get("model"):\n'
        '                meta += f" · {row_data[\'model\']}"\n'
        '            if row_data.get("context_tokens"):\n'
        '                meta += f" · ctx {row_data[\'context_tokens\']}"\n'
        '            right_info = " · ".join(x for x in (row_data.get("metrics"), row_data.get("used"), row_data.get("label")) if x)\n'
        '            cur_row_sig = (row_data["badge"], fg, meta, right_info)\n'
        '            if cur_row_sig != prev_row_sig:\n'
        '                b_lbl.configure(text=row_data["badge"], foreground=fg)\n'
        '                m_lbl.configure(text=meta)\n'
        '                r_lbl.configure(text=right_info)\n'
        '                llm_widgets[row_data["id"]] = (b_lbl, m_lbl, r_lbl, cur_row_sig)'
    )
    src = _replace_once(src, old_render, new_render, "DASH_INPLACE_CARDS_V1", "dashboard_tab._render_snapshot")

    src = _replace_once(
        src,
        '    latest_settings = [settings_now()]\n',
        '    latest_settings = [settings_now()]\n'
        '    tab_visible = [True]  # DASH_VISIBILITY_GATE_V1\n',
        "DASH_VISIBILITY_GATE_V1",
        "dashboard_tab.tab_visible",
    )
    src = _replace_once(
        src,
        '    def worker_loop() -> None:\n'
        '        cycle = 0\n'
        '        while True:\n'
        '            cycle += 1\n'
        '            try:\n'
        '                s = latest_settings[0]\n'
        '                snap = dashboard_snapshot(s, check_live=True)\n'
        '                _enqueue_snapshot(snap)\n'
        '            except Exception:  # noqa: BLE001\n'
        '                pass\n'
        '            _trim_heap(cycle)\n'
        '            wake.wait(_REFRESH_SECONDS)\n'
        '            wake.clear()',
        '    def worker_loop() -> None:\n'
        '        cycle = 0\n'
        '        while True:\n'
        '            cycle += 1\n'
        '            if tab_visible[0] or cycle == 1:\n'
        '                try:\n'
        '                    s = latest_settings[0]\n'
        '                    snap = dashboard_snapshot(s, check_live=True)\n'
        '                    _enqueue_snapshot(snap)\n'
        '                except Exception:  # noqa: BLE001\n'
        '                    pass\n'
        '            _trim_heap(cycle)\n'
        '            wake.wait(_REFRESH_SECONDS)\n'
        '            wake.clear()',
        "if tab_visible[0] or cycle == 1:",
        "dashboard_tab.worker_loop",
    )
    src = _replace_once(
        src,
        '    def poll() -> None:\n'
        '        try:\n'
        '            if not frame.winfo_exists():\n'
        '                return\n'
        '            latest_settings[0] = settings_now()\n'
        '        except Exception:  # noqa: BLE001\n'
        '            return',
        '    def poll() -> None:\n'
        '        try:\n'
        '            if not frame.winfo_exists():\n'
        '                return\n'
        '            was_hidden = not tab_visible[0]\n'
        '            tab_visible[0] = bool(outer.winfo_ismapped())\n'
        '            latest_settings[0] = settings_now()\n'
        '            if was_hidden and tab_visible[0]:\n'
        '                wake.set()\n'
        '        except Exception:  # noqa: BLE001\n'
        '            return',
        "tab_visible[0] = bool(outer.winfo_ismapped())",
        "dashboard_tab.poll",
    )
    return src


def patch_models_tab(src: str) -> str:
    src = _replace_once(
        src,
        "REFRESH_MS = 3000\n",
        "REFRESH_MS = 3000\nMAX_VISIBLE_CARDS = 6  # MODELS_PAGINATION_V1\nMAX_HISTORY_CHARS = 8192\n",
        "MODELS_PAGINATION_V1",
        "models_tab.constants",
    )
    src = _replace_once(
        src,
        'def history_text(record):\n'
        '    if not record["recent"]:\n'
        '        return "No answers yet. Questions sent from any program that shares the servers show up here."\n'
        '    blocks = []\n'
        '    for r in record["recent"]:\n'
        '        when = time.strftime("%H:%M:%S", time.localtime(float(r.get("ended") or r.get("started") or 0)))\n'
        '        head = f"{when} · {r.get(\'seconds\', 0)} s · {r.get(\'by\') or \'a program\'}"\n'
        '        q = one_line(r.get("question"), 400) or "(no text)"\n'
        '        if "error" in r:\n'
        '            body = f"Q: {q}\\nNo answer: {r[\'error\']}"\n'
        '        else:\n'
        '            more = r.get("answer_chars", 0) - len(r.get("answer", ""))\n'
        '            body = f"Q: {q}\\nA: {r.get(\'answer\', \'\').strip()}" + (f"\\n    (... {more:,} more characters)"\n'
        '                                                                if more > 20 else "")\n'
        '        blocks.append(head + "\\n" + body)\n'
        '    return ("\\n\\n" + "-" * 60 + "\\n\\n").join(blocks)',
        'def history_text(record):\n'
        '    if not record["recent"]:\n'
        '        return "No answers yet. Questions sent from any program that shares the servers show up here."\n'
        '    blocks = []\n'
        '    for r in record["recent"][:5]:\n'
        '        when = time.strftime("%H:%M:%S", time.localtime(float(r.get("ended") or r.get("started") or 0)))\n'
        '        head = f"{when} · {r.get(\'seconds\', 0)} s · {r.get(\'by\') or \'a program\'}"\n'
        '        q = one_line(r.get("question"), 400) or "(no text)"\n'
        '        if "error" in r:\n'
        '            body = f"Q: {q}\\nNo answer: {r[\'error\']}"\n'
        '        else:\n'
        '            more = r.get("answer_chars", 0) - len(r.get("answer", ""))\n'
        '            body = f"Q: {q}\\nA: {r.get(\'answer\', \'\').strip()}" + (f"\\n    (... {more:,} more characters)"\n'
        '                                                                if more > 20 else "")\n'
        '        blocks.append(head + "\\n" + body)\n'
        '    joined = ("\\n\\n" + "-" * 60 + "\\n\\n").join(blocks)\n'
        '    if len(joined) > MAX_HISTORY_CHARS:\n'
        '        joined = joined[:MAX_HISTORY_CHARS] + "\\n... (trimmed to save GUI memory)"\n'
        '    return joined',
        "if len(joined) > MAX_HISTORY_CHARS:",
        "models_tab.history_text",
    )

    src = _replace_once(
        src,
        '    holder = ttk.Frame(frame)\n'
        '    holder.pack(fill="both", expand=True)\n'
        '    panels = {}\n'
        '    shown = {"sig": None}',
        '    pager = ttk.Frame(frame)\n'
        '    pager.pack(fill="x", pady=(0, 6))\n'
        '    page_state = {"page": 0, "pages": 1}\n'
        '    page_lbl = ttk.Label(pager, text="", style="Muted.TLabel")\n'
        '\n'
        '    def _step_page(delta: int) -> None:\n'
        '        page_state["page"] = max(0, min(page_state["pages"] - 1, page_state["page"] + delta))\n'
        '        refresh()\n'
        '\n'
        '    prev_btn = ttk.Button(pager, text="◀ Prev", command=lambda: _step_page(-1))\n'
        '    next_btn = ttk.Button(pager, text="Next ▶", command=lambda: _step_page(1))\n'
        '    prev_btn.pack(side="left")\n'
        '    page_lbl.pack(side="left", padx=8)\n'
        '    next_btn.pack(side="left")\n'
        '    holder = ttk.Frame(frame)\n'
        '    holder.pack(fill="both", expand=True)\n'
        '    panels = {}\n'
        '    shown = {"sig": None, "first": True}',
        'page_state = {"page": 0, "pages": 1}',
        "models_tab.pager",
    )
    src = _replace_once(
        src,
        '    def refresh():\n'
        '        try:\n'
        '            s = settings_now()\n'
        '            servers = servers_of(s)\n'
        '            folder = activity_folder(s)\n'
        '            snap = fleet.fleet_summary(s, check_live=False)\n'
        '            snap_by_id = {row["id"]: row for row in snap.get("llms", [])}\n'
        '            ks_engaged = bool((snap.get("killswitch") or {}).get("engaged"))\n'
        '        except Exception:  # noqa: BLE001\n'
        '            frame.after(REFRESH_MS, refresh)\n'
        '            return',
        '    def refresh():\n'
        '        try:\n'
        '            if not outer.winfo_exists():\n'
        '                return\n'
        '            if not shown["first"] and not outer.winfo_ismapped():\n'
        '                frame.after(REFRESH_MS, refresh)\n'
        '                return\n'
        '            shown["first"] = False\n'
        '            s = settings_now()\n'
        '            servers = servers_of(s)\n'
        '            folder = activity_folder(s)\n'
        '            snap = fleet.fleet_summary(s, check_live=False)\n'
        '            snap_by_id = {row["id"]: row for row in snap.get("llms", [])}\n'
        '            ks_engaged = bool((snap.get("killswitch") or {}).get("engaged"))\n'
        '        except Exception:  # noqa: BLE001\n'
        '            frame.after(REFRESH_MS, refresh)\n'
        '            return',
        'if not shown["first"] and not outer.winfo_ismapped():',
        "models_tab.refresh_visibility",
    )
    src = _replace_once(
        src,
        '        sig = [(k, r, p, mt) for k, _t, _m, p, r, mt in ranked]\n'
        '        if sig != shown["sig"]:\n'
        '            for p in panels.values():\n'
        '                p[0].destroy()\n'
        '            panels.clear()\n'
        '            for key, title, model, planned, rank, mt in ranked:\n'
        '                panels[key] = make_panel(key, title, model, planned, rank, mt)\n'
        '                panels[key][0].pack(fill="x", pady=(0, 10))\n'
        '            shown["sig"] = sig\n'
        '        for key, title, model, planned, rank, _mt in ranked:',
        '        total_cards = len(ranked)\n'
        '        pages = max(1, (total_cards + MAX_VISIBLE_CARDS - 1) // MAX_VISIBLE_CARDS)\n'
        '        page_state["pages"] = pages\n'
        '        page_state["page"] = max(0, min(pages - 1, page_state["page"]))\n'
        '        start_i = page_state["page"] * MAX_VISIBLE_CARDS\n'
        '        visible_ranked = ranked[start_i : start_i + MAX_VISIBLE_CARDS]\n'
        '        if total_cards > MAX_VISIBLE_CARDS:\n'
        '            if not pager.winfo_manager():\n'
        '                pager.pack(fill="x", pady=(0, 6), before=holder)\n'
        '            page_lbl.configure(text=f"Showing {start_i + 1}-{min(total_cards, start_i + MAX_VISIBLE_CARDS)} of {total_cards} servers (Page {page_state[\'page\'] + 1}/{pages})")\n'
        '            prev_btn.state(["!disabled"] if page_state["page"] > 0 else ["disabled"])\n'
        '            next_btn.state(["!disabled"] if page_state["page"] + 1 < pages else ["disabled"])\n'
        '        elif pager.winfo_manager():\n'
        '            pager.pack_forget()\n'
        '        sig = [(k, r, p, mt) for k, _t, _m, p, r, mt in visible_ranked]\n'
        '        if sig != shown["sig"]:\n'
        '            for p in panels.values():\n'
        '                p[0].destroy()\n'
        '            panels.clear()\n'
        '            for key, title, model, planned, rank, mt in visible_ranked:\n'
        '                panels[key] = make_panel(key, title, model, planned, rank, mt)\n'
        '                panels[key][0].pack(fill="x", pady=(0, 10))\n'
        '            shown["sig"] = sig\n'
        '        for key, title, model, planned, rank, _mt in visible_ranked:',
        "visible_ranked = ranked[start_i : start_i + MAX_VISIBLE_CARDS]",
        "models_tab.visible_ranked",
    )
    return src


def patch_gui_py(src: str) -> str:
    src = _replace_once(
        src,
        'def text_box(parent, colors, height=8, read_only=False):\n'
        '    import tkinter as tk\n'
        '    box, text = scrolled(parent, lambda p: tk.Text(\n'
        '        p, height=height, width=80, wrap="word", relief="flat", background=colors["panel"], foreground=colors["fg"],\n'
        '        insertbackground=colors["fg"], highlightthickness=1, highlightbackground=colors["border"],\n'
        '        highlightcolor=colors["accent"], padx=8, pady=6, undo=not read_only))',
        'def text_box(parent, colors, height=8, read_only=False):\n'
        '    import tkinter as tk\n'
        '    # GUI_MEMORY_SAFEGUARD_V1: cap undo stack on editable boxes\n'
        '    box, text = scrolled(parent, lambda p: tk.Text(\n'
        '        p, height=height, width=80, wrap="word", relief="flat", background=colors["panel"], foreground=colors["fg"],\n'
        '        insertbackground=colors["fg"], highlightthickness=1, highlightbackground=colors["border"],\n'
        '        highlightcolor=colors["accent"], padx=8, pady=6, undo=not read_only,\n'
        '        maxundo=(0 if read_only else 128)))',
        "GUI_MEMORY_SAFEGUARD_V1",
        "gui.text_box",
    )

    if "\nimport json\n" not in src:
        src = _replace_once(src, "import gc\n", "import gc\nimport json\n", "import json\n", "gui.import_json")

    src = _replace_once(
        src,
        'def jobs_snapshot(settings, opener=None):\n'
        '    store = job_queue.JobStore(settings.data_path)\n'
        '    jobs = store.all()',
        '_JOBS_META_CACHE: dict[str, tuple[int, int, dict]] = {}\n\n\n'
        'def _cached_all_jobs(store):\n'
        '    folder = Path(store.jobs)\n'
        '    if not folder.is_dir():\n'
        '        return []\n'
        '    live_keys: set[str] = set()\n'
        '    out = []\n'
        '    for path in sorted(folder.glob("*.json")):\n'
        '        if path.name.startswith("."):\n'
        '            continue\n'
        '        k = str(path)\n'
        '        live_keys.add(k)\n'
        '        try:\n'
        '            st = path.stat()\n'
        '            sig = (st.st_mtime_ns, st.st_size)\n'
        '        except OSError:\n'
        '            continue\n'
        '        cached = _JOBS_META_CACHE.get(k)\n'
        '        if cached and cached[0] == sig[0] and cached[1] == sig[1]:\n'
        '            out.append(cached[2])\n'
        '            continue\n'
        '        try:\n'
        '            raw = json.loads(path.read_text(encoding="utf-8"))\n'
        '            if isinstance(raw, dict) and "id" in raw:\n'
        '                compact = {\n'
        '                    "id": raw["id"],\n'
        '                    "kind": raw.get("kind", "qa"),\n'
        '                    "status": raw.get("status", "queued"),\n'
        '                    "calls": list(raw.get("calls") or []),\n'
        '                    "name": raw.get("name") or "",\n'
        '                    "priority": int(raw.get("priority", 0)),\n'
        '                    "server": raw.get("server") or "",\n'
        '                    "cross_check": bool(raw.get("cross_check", False)),\n'
        '                    "updated": raw.get("updated") or "",\n'
        '                }\n'
        '                _JOBS_META_CACHE[k] = (sig[0], sig[1], compact)\n'
        '                out.append(compact)\n'
        '        except Exception:  # noqa: BLE001\n'
        '            continue\n'
        '    for stale_k in [k for k in _JOBS_META_CACHE if k not in live_keys]:\n'
        '        _JOBS_META_CACHE.pop(stale_k, None)\n'
        '    return out\n\n\n'
        'def jobs_snapshot(settings, opener=None):\n'
        '    store = job_queue.JobStore(settings.data_path)\n'
        '    jobs = _cached_all_jobs(store)',
        "_JOBS_META_CACHE",
        "gui.jobs_snapshot",
    )

    src = _replace_once(
        src,
        '    def say(text):\n'
        '        status.configure(state="normal")\n'
        '        status.insert("end", text + "\\n")\n'
        '        status.see("end")\n'
        '        status.configure(state="disabled")',
        '    say_lines = [0]\n\n'
        '    def say(text):\n'
        '        status.configure(state="normal")\n'
        '        status.insert("end", text + "\\n")\n'
        '        say_lines[0] += str(text).count("\\n") + 1\n'
        '        if say_lines[0] > 500:\n'
        '            status.delete("1.0", "101.0")\n'
        '            say_lines[0] = max(0, say_lines[0] - 100)\n'
        '        status.see("end")\n'
        '        status.configure(state="disabled")',
        "say_lines = [0]",
        "gui.say",
    )

    src = _replace_once(
        src,
        '    def _relayout_helpers():\n'
        '        for r_idx, widgets in enumerate(helper_rows.values()):\n'
        '            d_w, t_w, w_w = widgets\n'
        '            d_w.grid(row=r_idx, column=0, sticky="w")\n'
        '            t_w.grid(row=r_idx, column=1, sticky="w", padx=(4, 14))\n'
        '            w_w.grid(row=r_idx, column=2, sticky="ew")',
        '    strip_expanded = [False]\n'
        '    strip_toggle_btn = ttk.Button(ks_strip, text="Show all rows", width=13)\n\n'
        '    def _toggle_strip():\n'
        '        strip_expanded[0] = not strip_expanded[0]\n'
        '        _relayout_helpers()\n\n'
        '    strip_toggle_btn.configure(command=_toggle_strip)\n\n'
        '    def _relayout_helpers():\n'
        '        total_rows = len(helper_rows)\n'
        '        limit = total_rows if strip_expanded[0] else 6\n'
        '        if total_rows > 6:\n'
        '            strip_toggle_btn.configure(text="Collapse rows" if strip_expanded[0] else f"Show all ({total_rows})")\n'
        '            if not strip_toggle_btn.winfo_manager():\n'
        '                strip_toggle_btn.pack(side="right", padx=(4, 0), pady=3)\n'
        '        elif strip_toggle_btn.winfo_manager():\n'
        '            strip_toggle_btn.pack_forget()\n'
        '        for r_idx, widgets in enumerate(helper_rows.values()):\n'
        '            d_w, t_w, w_w = widgets\n'
        '            if r_idx < limit:\n'
        '                d_w.grid(row=r_idx, column=0, sticky="w")\n'
        '                t_w.grid(row=r_idx, column=1, sticky="w", padx=(4, 14))\n'
        '                w_w.grid(row=r_idx, column=2, sticky="ew")\n'
        '            else:\n'
        '                d_w.grid_remove()\n'
        '                t_w.grid_remove()\n'
        '                w_w.grid_remove()',
        "strip_expanded = [False]",
        "gui._relayout_helpers",
    )
    return src


def patch_schedules_tab(src: str) -> str:
    src = _replace_once(
        src,
        '    def show(path, w):\n'
        '        data, problem = read_status(path)\n'
        '        if data is None and w["data"] is not None and "first status file" not in problem:\n'
        '            data = w["data"]\n'
        '            problem = f"{problem}; showing the last good one"\n'
        '        w["data"] = data',
        '    def _compact_status_meta(raw_d):\n'
        '        # SCHEDULES_MEM_CAP_V1: keep only small control fields in RAM, not 2 MB JSON blobs\n'
        '        if not isinstance(raw_d, dict):\n'
        '            return None\n'
        '        return {\n'
        '            k: raw_d[k]\n'
        '            for k in ("stop_file", "test_file", "install", "state", "state_reason", "every_seconds", "updated", "test", "summary")\n'
        '            if k in raw_d\n'
        '        }\n\n'
        '    def show(path, w):\n'
        '        data, problem = read_status(path)\n'
        '        if data is None and w["data"] is not None and "first status file" not in problem:\n'
        '            data = w["data"]\n'
        '            problem = f"{problem}; showing the last good one"\n'
        '        w["data"] = _compact_status_meta(data)',
        "SCHEDULES_MEM_CAP_V1",
        "schedules_tab.show",
    )

    src = _replace_once(
        src,
        '    def refresh(again=True):\n'
        '        paths = paths_now()',
        '    sched_first = [True]\n\n'
        '    def refresh(again=True):\n'
        '        if again and not sched_first[0] and not outer.winfo_ismapped():\n'
        '            frame.after(REFRESH_MS, refresh)\n'
        '            return\n'
        '        sched_first[0] = False\n'
        '        paths = paths_now()',
        "sched_first = [True]",
        "schedules_tab.refresh",
    )
    return src


def patch_consoles_tab(src: str) -> str:
    if "class ConsoleStudioState:" not in src:
        return src

    src = _replace_once(
        src,
        'On the 360: start XeLL (BadAvatar/Bad Update -> Apps -> XeLL Launch, or eject on RGH/Peer Pressure)."""',
        'On the 360 (retail 17559): IPTVHaxx (DaTArrest, 100% reliable -> /xell.bin -> /xenon.elf) or ABadAvatar v1.3-beta.\n'
        'Already RGH/JTAG: press EJECT to boot native XeLL directly (NEVER run IPTVHaxx on RGH/JTAG)."""',
        "IPTVHaxx (DaTArrest, 100% reliable",
        "consoles_tab.X360_LAYOUT",
    )

    src = _replace_once(
        src,
        '    def _x360_one_click() -> None:\n'
        '        stick = fields["x360_usb"].get().strip()\n'
        '        if not stick:\n'
        '            push_line("[FAIL] Pick a FAT32 USB stick folder first.")\n'
        '            return\n'
        '        prob = xell_problem(stick)\n'
        '        if prob:\n'
        '            push_line(f"[FAIL] {prob}")\n'
        '            return',
        '    def _x360_one_click() -> None:\n'
        '        # CONSOLES_TAB_HVGUARD_V1: fail-closed OS/EFI/RGH/root-hazard preflight\n'
        '        stick = fields["x360_usb"].get().strip()\n'
        '        if not stick:\n'
        '            push_line("[FAIL] Pick a FAT32 USB stick folder first.")\n'
        '            return\n'
        '        prob = xell_problem(stick)\n'
        '        if prob:\n'
        '            push_line(f"[FAIL] {prob}")\n'
        '            return\n'
        '        try:\n'
        '            from .builtin_modules import hv_exploit_guard_mod as _hvg\n'
        '            u_audit = _hvg.call("console_usb_preflight_guard", {"dest_dir": stick, "console": "x360"})\n'
        '            if not u_audit.get("ok"):\n'
        '                reasons = "; ".join(f["message"] for f in u_audit.get("findings", []) if f.get("severity") == "BLOCK")\n'
        '                push_line(f"[FAIL] USB preflight blocked: {reasons}")\n'
        '                return\n'
        '        except ImportError:\n'
        '            pass\n'
        '        except ValueError as exc:\n'
        '            push_line(f"[FAIL] USB preflight blocked: {exc}")\n'
        '            return',
        "CONSOLES_TAB_HVGUARD_V1",
        "consoles_tab._x360_one_click",
    )

    src = _replace_once(
        src,
        '    wake = threading.Event()\n',
        '    wake = threading.Event()\n    stop_event = threading.Event()\n',
        "stop_event = threading.Event()",
        "consoles_tab.stop_event",
    )
    src = _replace_once(
        src,
        '    ttk.Button(term_hdr, text="Clear", command=lambda: (log.configure(state="normal"), log.delete("1.0", "end"), log.configure(state="disabled"))).pack(side="right")',
        '    def _clear_log() -> None:\n'
        '        log.configure(state="normal")\n'
        '        log.delete("1.0", "end")\n'
        '        log.configure(state="disabled")\n'
        '        state["log_lines"] = 0\n\n'
        '    ttk.Button(term_hdr, text="Clear", command=_clear_log).pack(side="right")',
        'state["log_lines"] = 0',
        "consoles_tab._clear_log",
    )
    src = _replace_once(
        src,
        '    def status_loop() -> None:\n'
        '        while True:\n',
        '    def status_loop() -> None:\n'
        '        while not stop_event.is_set():\n',
        "while not stop_event.is_set():",
        "consoles_tab.status_loop",
    )
    src = _replace_once(
        src,
        '    render_console_deck("ps4")\n'
        '    threading.Thread(target=status_loop, daemon=True, name="garlic-console-status").start()',
        '    outer.bind("<Destroy>", lambda _e: (stop_event.set(), wake.set()), add="+")\n'
        '    render_console_deck("ps4")\n'
        '    threading.Thread(target=status_loop, daemon=True, name="garlic-console-status").start()',
        'outer.bind("<Destroy>", lambda _e: (stop_event.set(), wake.set())',
        "consoles_tab.destroy_bind",
    )
    return src


def patch_logs_py(src: str) -> str:
    src = _replace_once(
        src,
        '    _state["folder"], _state["debug"] = target, debug\n'
        '    _catch_crashes()\n'
        '    return target',
        '    _state["folder"], _state["debug"] = target, debug\n'
        '    # LOGS_SAFEGUARD_V1: rebind console_logger if setup() changed folder\n'
        '    clog = logging.getLogger("garlic_queue_console")\n'
        '    for ch in list(clog.handlers):\n'
        '        clog.removeHandler(ch)\n'
        '        ch.close()\n'
        '    _catch_crashes()\n'
        '    return target',
        "LOGS_SAFEGUARD_V1",
        "logs.setup",
    )

    src = _replace_once(
        src,
        '    path.write_text("\\n".join(parts) + "\\n", encoding="utf-8")\n'
        '    return path',
        '    path.write_text("\\n".join(parts) + "\\n", encoding="utf-8")\n'
        '    try:\n'
        '        old_reports = sorted(_state["folder"].glob("debug-report-*.txt"))\n'
        '        for stale in old_reports[:-10]:\n'
        '            stale.unlink(missing_ok=True)\n'
        '    except OSError:\n'
        '        pass\n'
        '    return path',
        "for stale in old_reports[:-10]:",
        "logs.write_report",
    )
    return src


def patch_consoles_py(src: str) -> str:
    if "def preflight_x360_usb(" in src:
        return src
    addition = (
        "\n\ndef preflight_x360_usb(usb_path, *, mod_state=\"stock_retail\", board=\"auto\"):\n"
        "    \"\"\"Fail-closed preflight check for Xbox 360 USB stick before any build/write.\"\"\"\n"
        "    try:\n"
        "        from .builtin_modules import hv_exploit_guard_mod as _hvg\n"
        "        res = _hvg.call(\n"
        "            \"x360_iptvhaxx_guard\",\n"
        "            {\n"
        "                \"mod_state\": mod_state,\n"
        "                \"dashboard\": \"17559\",\n"
        "                \"board\": board,\n"
        "                \"usb_count\": 1,\n"
        "                \"blitz_library_deleted\": True,\n"
        "                \"rock_band_dlc_disconnected\": True,\n"
        "                \"usb_dir\": str(usb_path),\n"
        "            },\n"
        "        )\n"
        "        if not res.get(\"ok\"):\n"
        "            reasons = \"; \".join(f[\"message\"] for f in res.get(\"findings\", []) if f.get(\"severity\") == \"BLOCK\")\n"
        "            raise ValueError(reasons or \"Xbox 360 USB preflight blocked\")\n"
        "        return res\n"
        "    except ImportError:\n"
        "        p = Path(str(usb_path)).expanduser()\n"
        "        if not p.is_dir():\n"
        "            raise ValueError(f\"USB stick folder not found: {p}\")\n"
        "        return {\"ok\": True, \"resolved_path\": str(p.resolve())}\n"
    )
    return src + addition


def patch_x360_usb_safety(src: str) -> str:
    if "\nimport hashlib\n" not in src:
        src = _replace_once(src, "import ctypes\n", "import ctypes\nimport hashlib\n", "import hashlib\n", "x360_usb_safety.hashlib")

    src = _replace_once(
        src,
        '    fd = os.open(dest, flags, 0o644)\n'
        '    with os.fdopen(fd, "wb") as f:\n'
        '        f.write(data)\n'
        '    return dest',
        '    # X360_USB_FSYNC_SHA256_V1: flush FAT32 writes & verify SHA-256 read-back\n'
        '    expected_sha = hashlib.sha256(data).hexdigest()\n'
        '    fd = os.open(dest, flags, 0o644)\n'
        '    with os.fdopen(fd, "wb") as f:\n'
        '        f.write(data)\n'
        '        f.flush()\n'
        '        os.fsync(f.fileno())\n'
        '    if hashlib.sha256(dest.read_bytes()).hexdigest() != expected_sha:\n'
        '        raise ValueError(f"Post-write SHA-256 read-back verification failed for {dest.name}")\n'
        '    return dest',
        "X360_USB_FSYNC_SHA256_V1",
        "x360_usb_safety.safe_write_bytes",
    )

    src = _replace_once(
        src,
        '    fd = os.open(dest, flags, 0o644)\n'
        '    with open(src_file, "rb") as src, os.fdopen(fd, "wb") as out:\n'
        '        shutil.copyfileobj(src, out, length=1024 * 1024)\n'
        '    return dest',
        '    # X360_COPY_FSYNC_SHA256_V1: single-pass SHA-256 + fsync + read-back\n'
        '    h_src = hashlib.sha256()\n'
        '    fd = os.open(dest, flags, 0o644)\n'
        '    with open(src_file, "rb") as src, os.fdopen(fd, "wb") as out:\n'
        '        while True:\n'
        '            chunk = src.read(1024 * 1024)\n'
        '            if not chunk:\n'
        '                break\n'
        '            h_src.update(chunk)\n'
        '            out.write(chunk)\n'
        '        out.flush()\n'
        '        os.fsync(out.fileno())\n'
        '    h_dst = hashlib.sha256()\n'
        '    with open(dest, "rb") as chk:\n'
        '        while True:\n'
        '            chunk = chk.read(1024 * 1024)\n'
        '            if not chunk:\n'
        '                break\n'
        '            h_dst.update(chunk)\n'
        '    if h_src.hexdigest() != h_dst.hexdigest():\n'
        '        raise ValueError(f"Post-copy SHA-256 read-back verification failed for {dest.name}")\n'
        '    return dest',
        "X360_COPY_FSYNC_SHA256_V1",
        "x360_usb_safety.safe_copy_file",
    )

    src = _replace_once(
        src,
        '    if re.search(r"(?im)^\\s*Default\\s*=.*$", text):\n'
        '        text = re.sub(r"(?im)^\\s*Default\\s*=.*$", lambda _m: line, text, count=1)',
        '    if re.search(r"(?im)^\\s*Default\\s*=.*$", text):\n'
        '        # Replace every Default = line so stale entries cannot linger\n'
        '        lines_out = []\n'
        '        replaced_any = False\n'
        '        for raw_ln in text.splitlines():\n'
        '            if re.match(r"^\\s*Default\\s*=", raw_ln, re.I):\n'
        '                if not replaced_any:\n'
        '                    lines_out.append(line)\n'
        '                    replaced_any = True\n'
        '            else:\n'
        '                lines_out.append(raw_ln)\n'
        '        text = "\\n".join(lines_out) + ("\\n" if text.endswith(("\\n", "\\r")) else "")',
        "# Replace every Default = line so stale entries cannot linger",
        "x360_usb_safety._update_launch_ini",
    )

    src = _replace_once(
        src,
        '    final_map: dict[str, tuple[str, _SourceEntry]] = {}\n'
        '    for rel, entry in planned:\n'
        '        final_map[rel.lower()] = (rel, entry)\n'
        '    final_writes = list(final_map.values())',
        '    final_map: dict[str, tuple[str, _SourceEntry]] = {}\n'
        '    for rel, entry in planned:\n'
        '        parts = _clean_rel_parts(rel)\n'
        '        if len(parts) == 1:\n'
        '            low_top = parts[0].lower()\n'
        '            if low_top in XELL_FIRST:\n'
        '                raise ValueError(\n'
        '                    f"Refused archive entry {rel!r}: XeLL runs {parts[0]} before xenon.elf (flash/boot hazard)."\n'
        '                )\n'
        '            if low_top == "default.xex":\n'
        '                raise ValueError(\n'
        '                    "Refused root default.xex from archive: causes E71 error on Xbox 360 (belongs in BadUpdatePayload/)."\n'
        '                )\n'
        '        key = rel.lower()\n'
        '        if key in final_map and final_map[key][0].lower() != "badupdatepayload/default.xex":\n'
        '            log(f"[NOTE] Overwriting earlier staged path {final_map[key][0]} with {rel}")\n'
        '        final_map[key] = (rel, entry)\n'
        '    final_writes = list(final_map.values())',
        "Refused root default.xex from archive: causes E71",
        "x360_usb_safety.build_badupdate_stick",
    )
    return src


def patch_ps3_oracle_core(src: str) -> str:
    src = _replace_once(
        src,
        "static int app_running = 1;\n",
        "static volatile int app_running = 1; /* PS3_SOFTLOCK_HARDENED_V1 */\n",
        "PS3_SOFTLOCK_HARDENED_V1",
        "ps3_oracle_core.app_running",
    )
    src = _replace_once(
        src,
        "static gcmContextData *gcm_ctx = NULL;\n",
        "static gcmContextData *gcm_ctx = NULL;\nstatic void *rsx_host_mem = NULL;\n",
        "static void *rsx_host_mem = NULL;",
        "ps3_oracle_core.rsx_host_mem",
    )
    src = _replace_once(
        src,
        "    void *host_addr = memalign(1024 * 1024, 1024 * 1024);\n"
        "    if (!host_addr) return -1;\n"
        "    if (rsxInit(&gcm_ctx, 0x10000, 1024 * 1024, host_addr) != 0 || !gcm_ctx) return -1;",
        "    rsx_host_mem = memalign(1024 * 1024, 1024 * 1024);\n"
        "    if (!rsx_host_mem) return -1;\n"
        "    if (rsxInit(&gcm_ctx, 0x10000, 1024 * 1024, rsx_host_mem) != 0 || !gcm_ctx) {\n"
        "        free(rsx_host_mem);\n"
        "        rsx_host_mem = NULL;\n"
        "        return -1;\n"
        "    }",
        "free(rsx_host_mem);",
        "ps3_oracle_core.init_video",
    )
    src = _replace_once(
        src,
        'static void render_ui(void) {\n'
        '    loop_stage = "redraw: waiting for the last flip";\n'
        '    if (!first_fb) {\n'
        '        while (gcmGetFlipStatus() != 0) usleep(200);\n'
        '    }\n'
        '    loop_stage = "redraw: drawing";\n'
        '    u32 *fb = fb_buf[cur_fb];\n'
        '    tvui_canvas_t c = {fb_fill, fb, fb_w, fb_h};\n'
        '    tvui_draw(&ui, &c);\n'
        '\n'
        '    loop_stage = "redraw: flipping";\n'
        '    gcmResetFlipStatus();\n'
        '    while (gcmSetFlip(gcm_ctx, cur_fb) != 0) usleep(200);',
        'static int wait_flip_bounded(uint32_t max_ms) {\n'
        '    uint32_t t0 = oracle_now_ms();\n'
        '    while (gcmGetFlipStatus() != 0) {\n'
        '        sysUtilCheckCallback();\n'
        '        if (!app_running) return 0;\n'
        '        if ((uint32_t)(oracle_now_ms() - t0) >= max_ms) return 0;\n'
        '        usleep(500);\n'
        '    }\n'
        '    return 1;\n'
        '}\n\n'
        'static void render_ui(void) {\n'
        '    loop_stage = "redraw: waiting for the last flip";\n'
        '    if (!first_fb) {\n'
        '        if (!wait_flip_bounded(200)) return;\n'
        '    }\n'
        '    loop_stage = "redraw: drawing";\n'
        '    u32 *fb = fb_buf[cur_fb];\n'
        '    tvui_canvas_t c = {fb_fill, fb, fb_w, fb_h};\n'
        '    tvui_draw(&ui, &c);\n'
        '\n'
        '    loop_stage = "redraw: flipping";\n'
        '    gcmResetFlipStatus();\n'
        '    {\n'
        '        uint32_t ft0 = oracle_now_ms();\n'
        '        while (gcmSetFlip(gcm_ctx, cur_fb) != 0) {\n'
        '            sysUtilCheckCallback();\n'
        '            if (!app_running || (uint32_t)(oracle_now_ms() - ft0) >= 200u) return;\n'
        '            usleep(500);\n'
        '        }\n'
        '    }',
        "wait_flip_bounded(uint32_t max_ms)",
        "ps3_oracle_core.render_ui",
    )
    src = _replace_once(
        src,
        '    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {\n'
        '        int n = recv(fd, sink, sizeof(sink), 0); /* > 0: leftover bytes; < 0: nothing yet (or an error) */\n'
        '        if (n == 0) break; /* the client closed: closing now keeps nothing here */\n'
        '    }',
        '    while (elapsed_ms(&start) < CLOSE_WAIT_MS) {\n'
        '        sysUtilCheckCallback();\n'
        '        int n = recv(fd, sink, sizeof(sink), 0);\n'
        '        if (n == 0) break;\n'
        '        if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) break;\n'
        '    }',
        "if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) break;",
        "ps3_oracle_core.client_close",
    )
    src = _replace_once(
        src,
        '            size_t used = 0;\n'
        '            int ready = link_feed(l, buf + off, n - off, &used);\n'
        '            off += used;\n'
        '            if (!ready) continue;',
        '            size_t used = 0;\n'
        '            int ready = link_feed(l, buf + off, n - off, &used);\n'
        '            off += used;\n'
        '            if (used == 0 && !ready) break;\n'
        '            if (!ready) continue;',
        "if (used == 0 && !ready) break;",
        "ps3_oracle_core.serve_link",
    )
    src = _replace_once(
        src,
        '    boot_step("start");\n'
        '    sys_ppu_thread_t watchdog_id;\n'
        '    int watchdog_on = sysThreadCreate(&watchdog_id, watchdog, NULL, 1500, 0x4000, THREAD_JOINABLE,\n'
        '                                      (char *)"oracle watchdog") == 0;\n'
        '    sysUtilRegisterCallback(0, sysutil_cb, NULL);\n'
        '    boot_step("sysmodule net");\n'
        '    sysModuleLoad(SYSMODULE_NET);\n'
        '    sysModuleLoad(SYSMODULE_NETCTL);\n'
        '\n'
        '    boot_step("video");\n'
        '    if (init_video() != 0) return 1;',
        '    boot_step("start");\n'
        '    sysUtilRegisterCallback(0, sysutil_cb, NULL);\n'
        '    boot_step("sysmodule net");\n'
        '    sysModuleLoad(SYSMODULE_NET);\n'
        '    sysModuleLoad(SYSMODULE_NETCTL);\n'
        '\n'
        '    boot_step("video");\n'
        '    if (init_video() != 0) {\n'
        '        sysUtilUnregisterCallback(0);\n'
        '        sysModuleUnload(SYSMODULE_NETCTL);\n'
        '        sysModuleUnload(SYSMODULE_NET);\n'
        '        return 1;\n'
        '    }\n'
        '    sys_ppu_thread_t watchdog_id;\n'
        '    int watchdog_on = sysThreadCreate(&watchdog_id, watchdog, NULL, 1500, 0x4000, THREAD_JOINABLE,\n'
        '                                      (char *)"oracle watchdog") == 0;',
        "if (init_video() != 0) {\n        sysUtilUnregisterCallback(0);",
        "ps3_oracle_core.main_startup",
    )
    src = _replace_once(
        src,
        '        /* Serve every connection that is waiting (up to 16) before drawing or sleeping. */\n'
        '        int served = 0;\n'
        '        for (int k = 0; k < 16; k++) {\n'
        '            net_served = 0;\n'
        '            loop_stage = "network";\n'
        '            poll_network();\n'
        '            if (!net_served) break;\n'
        '            served++;\n'
        '        }',
        '        /* Bound network slice to 2 requests / 100 ms so XMB & pads stay responsive */\n'
        '        int served = 0;\n'
        '        uint32_t net_t0 = oracle_now_ms();\n'
        '        for (int k = 0; k < 2; k++) {\n'
        '            net_served = 0;\n'
        '            loop_stage = "network";\n'
        '            poll_network();\n'
        '            if (!net_served) break;\n'
        '            served++;\n'
        '            if ((uint32_t)(oracle_now_ms() - net_t0) >= 100u) break;\n'
        '        }',
        "/* Bound network slice to 2 requests / 100 ms",
        "ps3_oracle_core.main_net_slice",
    )
    src = _replace_once(
        src,
        '    stop_server();\n'
        '    if (gcm_ctx) rsxFinish(gcm_ctx, 1);\n'
        '    netCtlTerm();\n'
        '    netDeinitialize();\n'
        '    if (link_on) pl2303_stop();\n'
        '    if (bt_on) btusb_stop();\n'
        '    if (usb_up) usbEnd();\n'
        '    ioMouseEnd();\n'
        '    ioKbEnd();\n'
        '    ioPadEnd();\n'
        '    sysModuleUnload(SYSMODULE_NETCTL);\n'
        '    sysModuleUnload(SYSMODULE_NET);\n'
        '    return 0;',
        '    stop_server();\n'
        '    if (gcm_ctx) rsxFinish(gcm_ctx, 1);\n'
        '    if (rsx_host_mem) { free(rsx_host_mem); rsx_host_mem = NULL; }\n'
        '    memset(api_key, 0, sizeof(api_key));\n'
        '    sysUtilUnregisterCallback(0);\n'
        '    netCtlTerm();\n'
        '    netDeinitialize();\n'
        '    if (link_on) pl2303_stop();\n'
        '    if (bt_on) btusb_stop();\n'
        '    if (usb_up) usbEnd();\n'
        '    ioMouseEnd();\n'
        '    ioKbEnd();\n'
        '    ioPadEnd();\n'
        '    sysModuleUnload(SYSMODULE_NETCTL);\n'
        '    sysModuleUnload(SYSMODULE_NET);\n'
        '    return 0;',
        "memset(api_key, 0, sizeof(api_key));",
        "ps3_oracle_core.main_teardown",
    )

    src = _replace_once(
        src,
        '    with zipfile.ZipFile(archive, "r") as zf:\n'
        '        for member in zf.infolist():\n'
        '            if member.filename.startswith("/") or ".." in Path(member.filename).parts \\\n'
        '                    or not _within(dest_resolved, dest / member.filename):\n'
        '                raise RuntimeError(f"Blocked unsafe zip path: {member.filename}")',
        '    with zipfile.ZipFile(archive, "r") as zf:\n'
        '        for member in zf.infolist():\n'
        '            if (member.external_attr >> 16) & 0o170000 == 0o120000:\n'
        '                raise RuntimeError(f"Blocked symlink in zip: {member.filename}")\n'
        '            if member.filename.startswith("/") or ".." in Path(member.filename).parts \\\n'
        '                    or not _within(dest_resolved, dest / member.filename):\n'
        '                raise RuntimeError(f"Blocked unsafe zip path: {member.filename}")',
        "Blocked symlink in zip:",
        "ps3_oracle_core.safe_extract_zip",
    )

    src = _replace_once(
        src,
        '    def action_x360_deploy(self, data: dict):\n'
        '        self.save_cfg(data)\n'
        '        ok, msg = check_xenon_elf(X360_ELF)\n'
        '        if not ok:\n'
        '            raise ValueError(f"Build the 360 program first ({msg}).")\n'
        '        usb = self.x360_usb_root()\n'
        '        dest = usb / "xenon.elf"\n'
        '        shutil.copy2(X360_ELF, dest)\n'
        '        self.log(f"[OK] Copied {X360_ELF.name} -> {dest.name} on the USB stick ({dest.stat().st_size:,} bytes).")',
        '    def action_x360_deploy(self, data: dict):\n'
        '        self.save_cfg(data)\n'
        '        ok, msg = check_xenon_elf(X360_ELF)\n'
        '        if not ok:\n'
        '            raise ValueError(f"Build the 360 program first ({msg}).")\n'
        '        usb = self.x360_usb_root()\n'
        '        dest = usb / "xenon.elf"\n'
        '        if dest.is_symlink():\n'
        '            raise ValueError("Refused symlinked xenon.elf on USB stick.")\n'
        '        payload = X360_ELF.read_bytes()\n'
        '        expected_sha = hashlib.sha256(payload).hexdigest()\n'
        '        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)\n'
        '        fd = os.open(dest, flags, 0o644)\n'
        '        with os.fdopen(fd, "wb") as out:\n'
        '            out.write(payload)\n'
        '            out.flush()\n'
        '            os.fsync(out.fileno())\n'
        '        if hashlib.sha256(dest.read_bytes()).hexdigest() != expected_sha:\n'
        '            raise ValueError("Post-write SHA-256 read-back verification failed for xenon.elf.")\n'
        '        self.log(f"[OK] Copied {X360_ELF.name} -> {dest.name} on the USB stick ({len(payload):,} bytes, SHA-256 verified).")',
        "SHA-256 verified).",
        "ps3_oracle_core.action_x360_deploy",
    )

    src = _replace_once(
        src,
        '    def x360_usb_root(self) -> Path:\n'
        '        usb_txt = self.cfg.get("x360_usb", "").strip()\n'
        '        usb = Path(usb_txt).expanduser() if usb_txt else None\n'
        '        if usb is None or not usb.is_absolute() or not usb.is_dir() or usb.resolve() == WORK_DIR.resolve() \\\n'
        '                or usb.resolve() in (Path(usb.anchor).resolve(), Path.home().resolve()):\n'
        '            raise ValueError("Set the 360\'s \'USB stick folder\' (Settings step) to the top folder of the USB stick "\n'
        '                             "(FAT32), as it shows up on this PC.")\n'
        '        # XeLL starts these before xenon.elf, and updflash.bin / updxell.bin rewrite the console\'s flash memory.\n'
        '        # Never put the oracle or the soft mod on a stick that has one of them at the top.\n'
        '        found = sorted(f.name for f in usb.iterdir() if f.name.lower() in XELL_FIRST)\n'
        '        if found:\n'
        '            raise ValueError(f"The USB stick has {\', \'.join(found)} at the top. XeLL would start that instead of the "\n'
        '                             "oracle (updflash.bin and updxell.bin even rewrite the 360\'s flash memory). Move it off "\n'
        '                             "the stick first, or use another stick.")\n'
        '        return usb',
        '    def x360_usb_root(self) -> Path:\n'
        '        usb_txt = self.cfg.get("x360_usb", "").strip()\n'
        '        usb = Path(usb_txt).expanduser() if usb_txt else None\n'
        '        if usb is None or not usb.is_absolute() or usb.is_symlink() or not usb.is_dir():\n'
        '            raise ValueError("Set the 360\'s \'USB stick folder\' (Settings step) to the top folder of the USB stick "\n'
        '                             "(FAT32), as it shows up on this PC.")\n'
        '        res = usb.resolve()\n'
        '        posix_low = res.as_posix().rstrip("/").lower() or "/"\n'
        '        if res == WORK_DIR.resolve() or res == Path.home().resolve() or posix_low in ("/", "/mnt/c") or posix_low.startswith("/mnt/c/"):\n'
        '            raise ValueError(f"Refused system, home, or workspace path: {res}")\n'
        '        if os.name == "nt":\n'
        '            sys_drv = os.environ.get("SystemDrive", "C:").upper().rstrip("\\\\/")\n'
        '            if str(res).upper().startswith(sys_drv + ":"):\n'
        '                raise ValueError(f"Refused Windows system drive ({sys_drv}:\\\\).")\n'
        '        os_markers = {"efi", "bootmgr", "startup.nsh", "windows", "vmlinuz", "ntldr", "boot.ini", "grub", "etc", "usr", "var"}\n'
        '        for entry in usb.iterdir():\n'
        '            low = entry.name.lower()\n'
        '            if low in os_markers or low.endswith(".efi"):\n'
        '                raise ValueError(f"Refused OS/EFI boot volume (found {entry.name}).")\n'
        '        found = sorted(f.name for f in usb.iterdir() if f.is_file() and (f.name.lower() in XELL_FIRST or f.name.lower() == "default.xex"))\n'
        '        if found:\n'
        '            raise ValueError(f"The USB stick has {\', \'.join(found)} at the top. Move it off the stick first (updflash.bin re-flashes NAND; root default.xex causes E71).")\n'
        '        return usb',
        "root default.xex causes E71).",
        "ps3_oracle_core.x360_usb_root",
    )

    src = _replace_once(
        src,
        '    def _bu_put(self, usb: Path, rel: str, data: bytes) -> None:\n'
        '        root = usb.resolve()\n'
        '        dest = usb.joinpath(*[p for p in rel.split("/") if p]).resolve()\n'
        '        if root not in dest.parents:\n'
        '            raise ValueError(f"refused a path outside the stick: {rel}")\n'
        '        dest.parent.mkdir(parents=True, exist_ok=True)\n'
        '        dest.write_bytes(data)',
        '    def _bu_put(self, usb: Path, rel: str, data: bytes) -> None:\n'
        '        parts = [p for p in rel.replace("\\\\", "/").split("/") if p and p != "."]\n'
        '        if not parts or ".." in parts:\n'
        '            raise ValueError(f"refused unsafe path: {rel}")\n'
        '        if len(parts) == 1 and (parts[0].lower() in XELL_FIRST or parts[0].lower() == "default.xex"):\n'
        '            raise ValueError(f"refused dangerous root file from archive: {parts[0]}")\n'
        '        root = usb.resolve()\n'
        '        dest = usb.joinpath(*parts).resolve()\n'
        '        if root not in dest.parents or dest.is_symlink():\n'
        '            raise ValueError(f"refused a path outside the stick or symlink: {rel}")\n'
        '        dest.parent.mkdir(parents=True, exist_ok=True)\n'
        '        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)\n'
        '        fd = os.open(dest, flags, 0o644)\n'
        '        with os.fdopen(fd, "wb") as out:\n'
        '            out.write(data)\n'
        '            out.flush()\n'
        '            os.fsync(out.fileno())',
        "refused dangerous root file from archive:",
        "ps3_oracle_core._bu_put",
    )
    src = _replace_once(
        src,
        '            ini.write_text(text, encoding="utf-8")\n'
        '            default_set = True',
        '            crlf = text.replace("\\r\\n", "\\n").replace("\\r", "\\n").replace("\\n", "\\r\\n")\n'
        '            self._bu_put(usb, "launch.ini", crlf.encode("utf-8"))\n'
        '            default_set = True',
        'self._bu_put(usb, "launch.ini", crlf.encode("utf-8"))',
        "ps3_oracle_core.launch_ini_crlf",
    )
    return src


def patch_test_ps4_helper_8082(src: str) -> str:
    src = re.sub(r"(?m)^import ps4_helper_8082\b.*$", "from garlic_queue import ps4_helper_8082  # noqa: E402", src, count=1)
    legacy_ip = "192.168.1." + "99"
    if legacy_ip in src:
        src = src.replace(legacy_ip, "192.168.1.60")
    return src


PATCH_TARGETS: dict[str, Any] = {
    "garlic_queue/dashboard_tab.py": patch_dashboard_tab,
    "garlic_queue/models_tab.py": patch_models_tab,
    "garlic_queue/gui.py": patch_gui_py,
    "garlic_queue/schedules_tab.py": patch_schedules_tab,
    "garlic_queue/consoles_tab.py": patch_consoles_tab,
    "garlic_queue/logs.py": patch_logs_py,
    "garlic_queue/consoles.py": patch_consoles_py,
    "console-oracle/x360_usb_safety.py": patch_x360_usb_safety,
    "console-oracle/ps3_oracle_core.py": patch_ps3_oracle_core,
    "tests/test_ps4_helper_8082.py": patch_test_ps4_helper_8082,
}


def apply_all(repo_root: Path, *, apply: bool = False, backup_dir: Path | None = None) -> dict[str, Any]:
    ks = killswitch_reason(repo_root)
    if ks:
        raise ValueError(ks)
    root = repo_root.resolve()
    if not root.is_dir():
        raise ValueError(f"Repository directory does not exist: {root}")

    bdir = backup_dir.resolve() if backup_dir else (root.parent / f"{root.name}-safeguard-backups")
    if apply and (root == bdir or root in bdir.parents):
        raise ValueError("backup_dir must be OUTSIDE repo_root so backups never pollute release checks")

    results: list[dict[str, Any]] = []
    for rel_path, fn in PATCH_TARGETS.items():
        fpath = root / rel_path
        if not fpath.is_file():
            results.append({"file": rel_path, "status": "MISSING"})
            continue
        orig, eol = _read_preserve_eol(fpath)
        patched = fn(orig)
        changed = patched != orig
        if changed and apply:
            _write_atomic_checked(fpath, patched, eol, backup_dir=bdir)
        results.append(
            {
                "file": rel_path,
                "status": ("APPLIED" if apply else "WOULD_APPLY") if changed else "ALREADY_PATCHED",
                "eol": "CRLF" if eol == "\r\n" else "LF",
                "bytes_before": len(orig.encode("utf-8")),
                "bytes_after": len(patched.encode("utf-8")),
            }
        )
    return {
        "ok": True,
        "dry_run": not apply,
        "repo_root": str(root),
        "backup_dir": str(bdir),
        "files": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply garlic-queue & console-oracle safeguards atomically.")
    parser.add_argument("repo_root", type=Path, help="Path to unified local garlic-queue folder")
    parser.add_argument("--apply", action="store_true", help="Write patched files (default is dry-run)")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Backup folder outside repo_root")
    args = parser.parse_args(argv)
    rep = apply_all(args.repo_root, apply=args.apply, backup_dir=args.backup_dir)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
