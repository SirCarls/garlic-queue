"""Secure GUI secret/key textbox helper: simple typing while actively focused, obfuscated when not accepting input."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable


def attach_focus_mask(
    entry: ttk.Entry,
    *,
    idle_ms: int = 8000,
    on_mask_change: Callable[[bool], None] | None = None,
) -> dict[str, Callable]:
    """Configure an Entry widget to be readable ONLY while actively accepting input, else obfuscated (`•`).

    Security properties:
    - Defaults immediately to `show="•"` (masked) when created or unfocused (`<FocusOut>`).
    - Automatically re-masks after `idle_ms` milliseconds without keystrokes even if focus remains inside.
    - Re-masks immediately on `<Return>`, `<Escape>`, `<Unmap>` (minimize/tab switch), or `mask_now()`.
    - Includes a manual lock switch (`lock_masked`) if the user prefers `•` even while typing on stream.
    """
    state: dict[str, object] = {"after_id": None, "locked": False, "masked": True}
    entry.configure(show="•")

    def _cancel_timer() -> None:
        aid = state["after_id"]
        if aid is not None:
            try:
                entry.after_cancel(aid)
            except tk.TclError:
                pass
            state["after_id"] = None

    def mask_now(_event=None) -> None:
        _cancel_timer()
        state["masked"] = True
        try:
            entry.configure(show="•")
        except tk.TclError:
            return
        if on_mask_change:
            on_mask_change(True)

    def _schedule_idle() -> None:
        _cancel_timer()
        if idle_ms > 0:
            try:
                state["after_id"] = entry.after(idle_ms, mask_now)
            except tk.TclError:
                pass

    def _accepting_input(_event=None) -> None:
        if state["locked"]:
            mask_now()
            return
        state["masked"] = False
        try:
            entry.configure(show="")
        except tk.TclError:
            return
        if on_mask_change:
            on_mask_change(False)
        _schedule_idle()

    def _key_activity(_event=None) -> None:
        if not state["locked"]:
            if state["masked"]:
                state["masked"] = False
                try:
                    entry.configure(show="")
                except tk.TclError:
                    return
                if on_mask_change:
                    on_mask_change(False)
            _schedule_idle()

    def toggle_lock() -> bool:
        state["locked"] = not bool(state["locked"])
        if state["locked"]:
            mask_now()
        else:
            try:
                if entry.focus_get() == entry:
                    _accepting_input()
                else:
                    mask_now()
            except tk.TclError:
                mask_now()
        return bool(state["locked"])

    entry.bind("<FocusIn>", _accepting_input, add="+")
    entry.bind("<KeyRelease>", _key_activity, add="+")
    entry.bind("<FocusOut>", mask_now, add="+")
    entry.bind("<Return>", mask_now, add="+")
    entry.bind("<Escape>", mask_now, add="+")
    entry.bind("<Unmap>", mask_now, add="+")
    return {"mask_now": mask_now, "toggle_lock": toggle_lock, "state": state}


def make_secret_field(
    parent,
    variable: tk.StringVar,
    *,
    width: int = 28,
    idle_ms: int = 8000,
) -> tuple[ttk.Frame, ttk.Entry, dict[str, Callable]]:
    """Build a compact frame containing a simple textbox (obfuscated when idle) + Lock Mask button."""
    holder = ttk.Frame(parent)
    entry = ttk.Entry(holder, textvariable=variable, width=width, show="•")
    entry.pack(side="left", fill="x", expand=True)
    lock_text = tk.StringVar(master=holder, value="Always hide")
    status_hint = tk.StringVar(master=holder, value="Hidden when unfocused")

    def _on_change(is_masked: bool) -> None:
        if ctrl["state"]["locked"]:
            status_hint.set("Locked hidden")
        elif is_masked:
            status_hint.set("Hidden (click to type)")
        else:
            status_hint.set("Editing (auto-hides on leave)")

    ctrl = attach_focus_mask(entry, idle_ms=idle_ms, on_mask_change=_on_change)

    def _toggle() -> None:
        locked = ctrl["toggle_lock"]()
        lock_text.set("Unlock typing" if locked else "Always hide")
        _on_change(bool(ctrl["state"]["masked"]))

    ttk.Button(holder, textvariable=lock_text, width=12, command=_toggle).pack(side="left", padx=(6, 0))
    ttk.Label(holder, textvariable=status_hint, style="Muted.TLabel").pack(side="left", padx=(6, 0))
    return holder, entry, ctrl
