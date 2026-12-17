"""The window's Models tab: each model server in user priority order, what it is working on now,
and its last answers across every program sharing the servers.
"""
from __future__ import annotations

import time

from . import config, fleet, server_activity

REFRESH_MS = 3000
MAX_VISIBLE_CARDS = 6  # MODELS_PAGINATION_V1
MAX_HISTORY_CHARS = 8192


def servers_of(settings):
    """[(key, title, model, planned)] in the user's chosen priority order (server_order)."""
    out = []
    for name in config.ordered_server_names(settings):
        if name == "main":
            out.append(("main", settings.server_name or "Model", settings.model, False))
        else:
            table = (settings.servers or {}).get(name) or {}
            out.append((f"server:{name}", name, table.get("model", ""), False))
    for name, table in (getattr(settings, "planned_servers", None) or {}).items():
        out.append((f"server:{name}", name, table.get("model", ""), True))
    return out


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def one_line(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def now_line(record, clock=time.time):
    working = record["working"]
    if not working:
        return "Idle."
    parts = []
    for w in working:
        parts.append(f"Answering for {w.get('by') or 'a program'} ({ago(clock() - float(w.get('started') or 0))} so "
                     f"far): {one_line(w.get('question'), 220) or '(no text)'}")
    return "\n".join(parts)


def history_text(record):
    if not record["recent"]:
        return "No answers yet. Questions sent from any program that shares the servers show up here."
    blocks = []
    for r in record["recent"][:5]:
        when = time.strftime("%H:%M:%S", time.localtime(float(r.get("ended") or r.get("started") or 0)))
        head = f"{when} · {r.get('seconds', 0)} s · {r.get('by') or 'a program'}"
        q = one_line(r.get("question"), 400) or "(no text)"
        if "error" in r:
            body = f"Q: {q}\nNo answer: {r['error']}"
        else:
            more = r.get("answer_chars", 0) - len(r.get("answer", ""))
            body = f"Q: {q}\nA: {r.get('answer', '').strip()}" + (f"\n    (... {more:,} more characters)"
                                                                if more > 20 else "")
        blocks.append(head + "\n" + body)
    joined = ("\n\n" + "-" * 60 + "\n\n").join(blocks)
    if len(joined) > MAX_HISTORY_CHARS:
        joined = joined[:MAX_HISTORY_CHARS] + "\n... (trimmed to save GUI memory)"
    return joined


def build(parent, settings_now, colors, state_of=None, on_make_first=None, on_add_server=None):
    """The Models tab. Honors server_order, displays #1/#2 priority + hardware badges, and lets the user click Make #1."""
    import tkinter as tk
    from tkinter import ttk
    from .gui import LIGHT_COLORS, scroll_area, set_text, text_box, wrap_labels
    from .pool import activity_folder

    outer, frame = scroll_area(parent, colors, padding=14)
    head = ttk.Frame(frame)
    head.pack(fill="x")
    ttk.Label(head, text="Your AI servers: priority, hardware & live activity", style="Title.TLabel").pack(side="left")
    if on_add_server is not None:
        ttk.Button(head, text="+ Add AI / Configure Local LLM...", command=on_add_server).pack(side="right")
    from . import gui_dialogs as _gd
    ttk.Button(head, text="PS4 Custom Switcher...", command=_gd.launch_ps4_switcher_gui).pack(side="right", padx=(0, 8))
    ttk.Label(frame, wraplength=760, justify="left", style="Muted.TLabel",
              text="Shown in your priority order (#1 is asked first). Unlimited [servers.*] entries are supported. "
                   "RAM, GPU/iGPU, thermal state, and active questions appear here. Keys are never shown.").pack(
        anchor="w", pady=(2, 8)
    )
    pager = ttk.Frame(frame)
    pager.pack(fill="x", pady=(0, 6))
    page_state = {"page": 0, "pages": 1}
    page_lbl = ttk.Label(pager, text="", style="Muted.TLabel")

    def _step_page(delta: int) -> None:
        page_state["page"] = max(0, min(page_state["pages"] - 1, page_state["page"] + delta))
        refresh()

    prev_btn = ttk.Button(pager, text="◀ Prev", command=lambda: _step_page(-1))
    next_btn = ttk.Button(pager, text="Next ▶", command=lambda: _step_page(1))
    prev_btn.pack(side="left")
    page_lbl.pack(side="left", padx=8)
    next_btn.pack(side="left")
    holder = ttk.Frame(frame)
    holder.pack(fill="both", expand=True)
    panels = {}
    shown = {"sig": None, "first": True}
    level_color = {"ok": LIGHT_COLORS["ok"], "warn": LIGHT_COLORS["warn"], "bad": LIGHT_COLORS["bad"], "idle": colors["muted"]}

    def make_panel(key, title, model, planned, rank, mtype="auto"):
        box = tk.Frame(holder, background=colors["panel"], highlightthickness=1,
                       highlightbackground=colors.get("border", colors["panel"]))
        top = tk.Frame(box, background=colors["panel"])
        top.pack(fill="x", padx=10, pady=(8, 2))
        dot = tk.Label(top, text="· [IDLE]", font=("TkFixedFont", 10, "bold"), background=colors["panel"],
                       foreground=colors["muted"])
        dot.pack(side="left")
        badge = "Planned" if planned else ("#1 First" if rank == 1 else f"#{rank} Backup")
        badge_fg = colors["accent"] if rank == 1 else colors["muted"]
        tk.Label(top, text=f"[{badge}]", background=colors["panel"], foreground=badge_fg,
                 font=("TkDefaultFont", 10, "bold")).pack(side="left", padx=(6, 6))
        mtag = f" [{mtype}]" if mtype and mtype != "auto" else ""
        name = tk.Label(top, text=f"{title}{mtag}" + (f" · {model}" if model else ""), background=colors["panel"],
                        foreground=colors["fg"], font=("TkDefaultFont", 11, "bold"))
        name.pack(side="left", padx=(0, 10))
        if on_make_first and not planned and rank > 1:
            raw_name = "main" if key == "main" else key.split(":", 1)[1]
            ttk.Button(top, text="★ Make #1",
                       command=lambda n=raw_name: (on_make_first(n), frame.after(150, refresh))).pack(side="right")
        state = tk.Label(top, text="planned: not set up yet" if planned else "", background=colors["panel"],
                         foreground=colors["muted"], anchor="w", justify="left", wraplength=520)
        state.pack(side="left", fill="x", expand=True)
        now = tk.Label(box, text="", background=colors["panel"], foreground=colors["fg"], anchor="w",
                       justify="left", wraplength=740)
        now.pack(fill="x", padx=10, pady=(0, 4))
        area, text = text_box(box, colors, height=7, read_only=True)
        text.configure(wrap="word")
        area.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        wrap_labels(box)
        return box, dot, name, state, now, text

    def refresh():
        try:
            if not outer.winfo_exists():
                return
            if not shown["first"] and not outer.winfo_ismapped():
                frame.after(REFRESH_MS, refresh)
                return
            shown["first"] = False
            s = settings_now()
            servers = servers_of(s)
            folder = activity_folder(s)
            snap = fleet.fleet_summary(s, check_live=False)
            snap_by_id = {row["id"]: row for row in snap.get("llms", [])}
            ks_engaged = bool((snap.get("killswitch") or {}).get("engaged"))
        except Exception:  # noqa: BLE001
            frame.after(REFRESH_MS, refresh)
            return
        ranked = []
        r_idx = 0
        for key, title, model, planned in servers:
            raw_id = "main" if key == "main" else key.split(":", 1)[1]
            mtype = (snap_by_id.get(raw_id) or {}).get("machine_type", "auto")
            if planned:
                ranked.append((key, title, model, True, 0, mtype))
            else:
                r_idx += 1
                ranked.append((key, title, model, False, r_idx, mtype))
        total_cards = len(ranked)
        pages = max(1, (total_cards + MAX_VISIBLE_CARDS - 1) // MAX_VISIBLE_CARDS)
        page_state["pages"] = pages
        page_state["page"] = max(0, min(pages - 1, page_state["page"]))
        start_i = page_state["page"] * MAX_VISIBLE_CARDS
        visible_ranked = ranked[start_i : start_i + MAX_VISIBLE_CARDS]
        if total_cards > MAX_VISIBLE_CARDS:
            if not pager.winfo_manager():
                pager.pack(fill="x", pady=(0, 6), before=holder)
            page_lbl.configure(text=f"Showing {start_i + 1}-{min(total_cards, start_i + MAX_VISIBLE_CARDS)} of {total_cards} servers (Page {page_state['page'] + 1}/{pages})")
            prev_btn.state(["!disabled"] if page_state["page"] > 0 else ["disabled"])
            next_btn.state(["!disabled"] if page_state["page"] + 1 < pages else ["disabled"])
        elif pager.winfo_manager():
            pager.pack_forget()
        sig = [(k, r, p, mt) for k, _t, _m, p, r, mt in visible_ranked]
        if sig != shown["sig"]:
            for p in panels.values():
                p[0].destroy()
            panels.clear()
            for key, title, model, planned, rank, mt in visible_ranked:
                panels[key] = make_panel(key, title, model, planned, rank, mt)
                panels[key][0].pack(fill="x", pady=(0, 10))
            shown["sig"] = sig
        for key, title, model, planned, rank, _mt in visible_ranked:
            _, dot, _, state, now, text = panels[key]
            raw_id = "main" if key == "main" else key.split(":", 1)[1]
            metrics = (snap_by_id.get(raw_id) or {}).get("metrics", "")
            cache = getattr(text, "_cache", {})
            if planned:
                badge, lvl, _ = fleet.symbol_for("kill" if ks_engaged else "planned")
                fg = level_color.get(lvl, colors["muted"])
                now_txt = "Never asked until it's set up: open Connect > Add AI / Configure Local LLM or run Find my consoles."
                if cache.get("sig") != ("planned", badge, fg, now_txt):
                    dot.configure(text=badge, foreground=fg)
                    now.configure(text=now_txt)
                    set_text(text, "")
                    text._cache = {"sig": ("planned", badge, fg, now_txt)}
                continue
            if ks_engaged:
                badge, lvl, desc = fleet.symbol_for("kill")
                fg = level_color["bad"]
                st_txt = f"{desc}" + (f" · {metrics}" if metrics else "")
            elif state_of:
                level, words = state_of(key) or ("idle", "")
                wlow = words.lower()
                if "slowing" in wlow or "holding back" in wlow or "cooling" in wlow or "grace" in wlow:
                    st_key, level = "cooling", "warn"
                elif "busy" in wlow or "answering" in wlow:
                    st_key = "busy"
                elif "ram" in wlow:
                    st_key, level = "ram-low", "warn"
                else:
                    st_key = "online" if level == "ok" else ("cooling" if level == "warn" else ("offline" if level == "bad" else "idle"))
                badge, lvl, _ = fleet.symbol_for(st_key)
                fg = level_color.get(level, level_color.get(lvl, colors["muted"]))
                st_txt = f"{metrics} · {words}" if metrics and words else (words or metrics)
            else:
                badge, fg, st_txt = "· [IDLE]", colors["muted"], ""
            record = server_activity.load(folder, raw_id)
            now_txt = now_line(record)
            new_text = history_text(record)
            sig_row = (badge, fg, st_txt, now_txt)
            if cache.get("hdr") != sig_row:
                dot.configure(text=badge, foreground=fg)
                state.configure(text=st_txt)
                now.configure(text=now_txt)
                cache["hdr"] = sig_row
            if getattr(text, "_shown", None) != new_text:
                set_text(text, new_text)
                text._shown = new_text
            text._cache = cache
        frame.after(REFRESH_MS, refresh)

    frame.after(200, refresh)
    return outer
