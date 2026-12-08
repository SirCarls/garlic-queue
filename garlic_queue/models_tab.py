"""The window's Models tab: each model server (the first one, every [servers.NAME], the planned ones), what it is
working on right now and its last answers.

Owner 2026-12-08: "make sure the garlic-queue shows the output for each connected llm." The record comes from
server_activity.py, which every program sharing the slots folder writes to (this window, a queue runner,
`garlic-queue ask`, scripts and agent apps), so the tab shows all of their questions, not just the window's own.
Keys are never in the record; only the start of each question and answer is kept.
"""
from __future__ import annotations

import time

from . import server_activity

REFRESH_MS = 3000


def servers_of(settings):
    """[(key, title, model, planned)] in the order questions go to them: key "main" or "server:NAME"."""
    out = [("main", settings.server_name or "Model", settings.model, False)]
    for name, table in (settings.servers or {}).items():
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
    """What the server is doing, in words."""
    working = record["working"]
    if not working:
        return "Idle."
    parts = []
    for w in working:
        parts.append(f"Answering for {w.get('by') or 'a program'} ({ago(clock() - float(w.get('started') or 0))} so "
                     f"far): {one_line(w.get('question'), 220) or '(no text)'}")
    return "\n".join(parts)


def history_text(record):
    """The last answers, newest first, as plain text for the tab's box."""
    if not record["recent"]:
        return "No answers yet. Questions sent from any program that shares the servers show up here."
    blocks = []
    for r in record["recent"]:
        when = time.strftime("%H:%M:%S", time.localtime(float(r.get("ended") or r.get("started") or 0)))
        head = f"{when}  ·  {r.get('seconds', 0)} s  ·  {r.get('by') or 'a program'}"
        q = one_line(r.get("question"), 400) or "(no text)"
        if "error" in r:
            body = f"Q: {q}\nNo answer: {r['error']}"
        else:
            more = r.get("answer_chars", 0) - len(r.get("answer", ""))
            body = f"Q: {q}\nA: {r.get('answer', '').strip()}" + (f"\n   (... {more:,} more characters)"
                                                                   if more > 20 else "")
        blocks.append(head + "\n" + body)
    return ("\n\n" + "-" * 60 + "\n\n").join(blocks)


def build(parent, settings_now, colors, state_of=None):
    """The tab. `settings_now()` gives the current settings; `state_of(key)` (optional) gives (level, words) of the
    server's line in the status bar, so the tab and the bar always agree."""
    import tkinter as tk
    from tkinter import ttk
    from .gui import LIGHT_COLORS, scroll_area, set_text, text_box
    from .pool import activity_folder

    outer, frame = scroll_area(parent, colors, padding=14)
    ttk.Label(frame, text="Your model servers: what each one is doing", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(frame, wraplength=760, justify="left", style="Muted.TLabel",
              text="Each server's current question and its last answers, from every program that uses them: this "
                   "window, the queue, garlic-queue ask, scripts and agent apps. Only the start of each question "
                   "and answer is kept. Keys are never shown.").pack(anchor="w", pady=(2, 8))
    holder = ttk.Frame(frame)
    holder.pack(fill="both", expand=True)
    panels = {}            # key -> (container, dot, title, state, now, text)
    shown = {"order": None}
    level_color = {"ok": LIGHT_COLORS["ok"], "warn": LIGHT_COLORS["warn"], "bad": LIGHT_COLORS["bad"]}

    def make_panel(key, title, model, planned):
        box = tk.Frame(holder, background=colors["panel"], highlightthickness=1,
                       highlightbackground=colors.get("border", colors["panel"]))
        top = tk.Frame(box, background=colors["panel"])
        top.pack(fill="x", padx=10, pady=(8, 2))
        dot = tk.Label(top, text="●", font=("TkDefaultFont", 13), background=colors["panel"],
                       foreground=colors["muted"])
        dot.pack(side="left")
        name = tk.Label(top, text=f"{title}" + (f"  ·  {model}" if model else ""), background=colors["panel"],
                        foreground=colors["fg"], font=("TkDefaultFont", 11, "bold"))
        name.pack(side="left", padx=(4, 10))
        state = tk.Label(top, text="planned: not set up yet" if planned else "", background=colors["panel"],
                         foreground=colors["muted"], anchor="w", justify="left", wraplength=560)
        state.pack(side="left", fill="x", expand=True)
        now = tk.Label(box, text="", background=colors["panel"], foreground=colors["fg"], anchor="w",
                       justify="left", wraplength=740)
        now.pack(fill="x", padx=10, pady=(0, 4))
        area, text = text_box(box, colors, height=7, read_only=True)
        text.configure(wrap="word")
        area.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        return box, dot, name, state, now, text

    def refresh():
        try:
            s = settings_now()
            servers = servers_of(s)
            folder = activity_folder(s)
        except Exception:  # noqa: BLE001 - a settings problem shows on the Connect tab
            frame.after(REFRESH_MS, refresh)
            return
        order = [k for k, *_ in servers]
        if order != shown["order"]:            # servers added, removed or switched on: lay the panels out again
            for p in panels.values():
                p[0].destroy()
            panels.clear()
            for key, title, model, planned in servers:
                panels[key] = make_panel(key, title, model, planned)
                panels[key][0].pack(fill="x", pady=(0, 10))
            shown["order"] = order
        for key, title, model, planned in servers:
            _, dot, _, state, now, text = panels[key]
            if planned:
                dot.configure(foreground=colors["muted"])
                now.configure(text="Never asked until it's set up: run its setup, copy its key here, then press "
                                   "Find my consoles (it pairs the server by its key).")
                set_text(text, "")
                continue
            if state_of:
                level, words = state_of(key) or ("wait", "")
                dot.configure(foreground=level_color.get(level, colors["muted"]))
                state.configure(text=words)
            record = server_activity.load(folder, "main" if key == "main" else key.split(":", 1)[1])
            now.configure(text=now_line(record))
            new_text = history_text(record)
            if getattr(text, "_shown", None) != new_text:     # don't reset the scroll position for nothing
                set_text(text, new_text)
                text._shown = new_text
        frame.after(REFRESH_MS, refresh)

    frame.after(200, refresh)
    return outer
