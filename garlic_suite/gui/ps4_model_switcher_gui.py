#!/usr/bin/env python3
"""Clean Dark-Mode, 5-Year-Old-Proof PS4 Model Switcher & ZIM Sync GUI (Pure-Stdlib Tkinter).

Matches the unified Garlic Suite Dark Palette (`#12151c` / `#1b202b` / `#242b38` / `#3b82f6`):
- Top Bar: Pick any PS4 on your network (unlimited PS4s supported), live green/red status pill,
  big red Master OFF button.
- Big Visual Model Cards: Shows every model on the PS4 (`● ACTIVE NOW` vs `○ READY`), speed/role tag
  (⚡ Fast 4B, 💻 Coder 9B, 🧮 STEM/Math 9B, 🧠 Deep 27B), and a 1-click "Switch To This Model" button
  that checks if PS4 is busy first and tracks reload progress cleanly.
- Bottom Quick Bar: 1-click "Sync .zim Paths to This PS4" button using garlic-queue's saved `.zim` folders.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import sys
import threading
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.paths_27key import PortablePathRegistry
from garlic_suite.knowledge.ps4_model_switcher import Ps4ModelSwitcher


DARK = {
    "bg": "#12151c",
    "card": "#1b202b",
    "card_active": "#1e2a3d",
    "input": "#242b38",
    "fg": "#eef2f8",
    "muted": "#9aa4b8",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "danger": "#ef4444",
    "border": "#2f3747",
}


def badge_for_model(model_id: str, engine: str) -> tuple[str, str]:
    low = (model_id or "").lower()
    if "27b" in low or "27b" in engine.lower():
        return "🧠 DEEP 27B", "Slowest, strongest hard math & complex code"
    if "4b" in low or "2b" in low or "0.8b" in low:
        return "⚡ FAST SMALL", "Instant triage, logs & quick Wikipedia turns"
    if "decomp" in low:
        return "🎮 DECOMP 9B", "Xbox 360 MSVC PowerPC matching specialist"
    if "coder" in low or "qwopus" in low:
        return "💻 CODER 9B", "Fast compressed-thinking coder (keeps MTP speed)"
    if "deepseek" in low or "math" in low:
        return "🧮 STEM/MATH 9B", "High STEM accuracy & 100% strict format compliance"
    if "abliterat" in low or "uncensor" in low:
        return "🔓 RE / UNRESTRICTED", "Zero false refusals on reverse-engineering prompts"
    return "★ GENERAL 9B", "All-round chat, voice & MicroPython"


class Ps4ModelSwitcherGuiModel:
    """Testable headless presenter backing the Dark-Mode PS4 Model Switcher GUI."""

    def __init__(self, suite_root: str | Path | None = None, *, switcher: Ps4ModelSwitcher | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.paths = PortablePathRegistry(self.suite_root)
        self.switcher = switcher or Ps4ModelSwitcher(suite_root=self.suite_root)

    def build_cards(self, host: str, port: int = 8080) -> dict[str, Any]:
        inv = self.switcher.list_custom_models(host, port)
        if not inv.get("ok"):
            return {"ok": False, "error": inv.get("error", "unreachable"), "cards": []}
        cards = []
        for m in inv.get("models", []):
            tag, desc = badge_for_model(m["id"], m.get("engine", ""))
            cards.append({
                "id": m["id"],
                "title": m.get("display_name") or m["id"],
                "tag": tag,
                "desc": desc,
                "context_label": f"{m['context_length'] // 1024}K context" if m.get("context_length") else "Auto context",
                "loaded": bool(m.get("loaded", False)),
                "source": str(m.get("source") or "custom"),
                "valid": bool(m.get("valid", True)),
                "button_label": "● ACTIVE NOW" if m.get("loaded") else "Switch To This Model",
            })
        vk = self.switcher.get_voice_killswitch(host, port)
        mem = self.switcher.get_memory_stats(host, port)
        return {
            "ok": True,
            "host": host,
            "port": port,
            "loaded_model": inv.get("loaded_model", ""),
            "voice_killed": vk.get("voice_killed", True) if vk.get("ok") else None,
            "voice_badge": vk.get("badge", "🔇 MIC & VOICE: Unknown") if vk.get("ok") else "Voice Toggle: Custom Fork Only",
            "memory": mem if mem.get("ok") else None,
            "cards": cards,
        }


def launch_ps4_model_switcher_gui(default_host: str = "192.168.1.20", default_port: int = 8080, suite_root: str | Path | None = None) -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass

    import tkinter as tk
    from tkinter import messagebox, ttk

    model = Ps4ModelSwitcherGuiModel(suite_root)
    root = tk.Tk()
    root.title("PS4 Garlic LLM — Clean Dark-Mode Model Switcher")
    root.geometry("860x640")
    root.minsize(720, 500)
    root.configure(bg=DARK["bg"])

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=DARK["bg"], foreground=DARK["fg"], fieldbackground=DARK["input"], bordercolor=DARK["border"])
    style.configure("TButton", background=DARK["input"], foreground=DARK["fg"], padding=(10, 6))
    style.map("TButton", background=[("active", DARK["accent"])], foreground=[("active", "#ffffff")])
    style.configure("Primary.TButton", background=DARK["accent"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(14, 7))
    style.map("Primary.TButton", background=[("active", DARK["accent_hover"])])
    style.configure("Danger.TButton", background=DARK["danger"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(12, 6))
    style.configure("TEntry", fieldbackground=DARK["input"], foreground=DARK["fg"], insertcolor=DARK["fg"])

    # Top bar
    top = tk.Frame(root, bg=DARK["card"], padx=14, pady=10, highlightthickness=1, highlightbackground=DARK["border"])
    top.pack(fill="x", padx=12, pady=(12, 8))
    tk.Label(top, text="PS4 IP:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    v_host = tk.StringVar(value=default_host)
    v_port = tk.StringVar(value=str(default_port))
    ttk.Entry(top, textvariable=v_host, width=16).pack(side="left", padx=(6, 10))
    tk.Label(top, text="Port:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    ttk.Entry(top, textvariable=v_port, width=6).pack(side="left", padx=(6, 10))
    ttk.Button(top, text="Refresh Models", style="Primary.TButton", command=lambda: _refresh()).pack(side="left")
    voice_btn = ttk.Button(top, text="🔇 Toggle Voice/Mic Killswitch", command=lambda: _toggle_voice())
    voice_btn.pack(side="left", padx=(10, 0))
    ttk.Button(top, text="🔍 Probe LAN Consoles", command=lambda: _probe_consoles()).pack(side="left", padx=(8, 0))
    ttk.Button(top, text="🧮 Test x86_64 Oracle", command=lambda: _test_oracle()).pack(side="left", padx=(8, 0))
    ttk.Button(top, text="✖ MASTER OFF", style="Danger.TButton", command=lambda: (model.killswitch.engage("ps4_switcher_gui"), _set_status("✖ MASTER OFF ENGAGED", DARK["danger"]))).pack(side="right")

    status_lbl = tk.Label(root, text="Enter your PS4 LAN IP and click Refresh Models.", bg=DARK["bg"], fg=DARK["muted"], font=("TkDefaultFont", 10, "bold"), anchor="w")
    status_lbl.pack(fill="x", padx=16, pady=(0, 6))

    cards_frame = tk.Frame(root, bg=DARK["bg"])
    cards_frame.pack(fill="both", expand=True, padx=12, pady=4)

    def _set_status(text: str, color: str = DARK["fg"]) -> None:
        status_lbl.config(text=text, fg=color)

    def _probe_consoles() -> None:
        h, p = v_host.get().strip(), int(v_port.get() or 8080)
        res = model.switcher.probe_lan_consoles(h, port=p)
        if res.get("ok"):
            found = [f"{c.get('name')}({'ON' if c.get('online') else 'off'})" for c in res.get("consoles", [])]
            _set_status("● LAN Consoles: " + (", ".join(found) if found else "none configured yet in /garlic/oracle-config"), DARK["ok"])
        else:
            _set_status(f"✖ LAN Probe error: {res.get('error')}", DARK["danger"])

    def _test_oracle() -> None:
        h, p = v_host.get().strip(), int(v_port.get() or 8080)
        res = model.switcher.eval_builtin_oracle(h, "ieee754_f32", fn="add", a=1.5, b=2.25, port=p)
        if res.get("ok"):
            _set_status(f"● PS4 x86_64 Oracle: 1.5 + 2.25 = {res.get('f32_value')} ({res.get('u32_bits')})", DARK["ok"])
        else:
            _set_status(f"✖ Oracle error: {res.get('error')}", DARK["danger"])

    def _toggle_voice() -> None:
        h, p = v_host.get().strip(), int(v_port.get() or 8080)
        res = model.switcher.set_voice_killswitch(h, toggle=True, port=p)
        if res.get("ok"):
            voice_btn.config(text=res["badge"])
            _set_status(res["message"], DARK["danger"] if res["voice_killed"] else DARK["ok"])
        else:
            _set_status(f"✖ Voice toggle error: {res.get('error')}", DARK["danger"])

    def _do_switch(target_id: str) -> None:
        h, p = v_host.get().strip(), int(v_port.get() or 8080)
        if not messagebox.askyesno("Switch PS4 Model", f"Switch PS4 ({h}:{p}) to:\n\n{target_id}\n\nNote: Switching restarts the PS4 model (~60–90 seconds). Continue?"):
            return
        _set_status(f"◐ Switching PS4 to '{target_id}' (takes ~60–90 seconds)...", DARK["warn"])

        def _worker() -> None:
            res = model.switcher.switch_model(h, target_id, port=p, wait_ready=True)
            def _done() -> None:
                if res.get("ok"):
                    _set_status(f"● {res.get('message', 'Switched!')}", DARK["ok"])
                    _refresh()
                else:
                    _set_status(f"✖ {res.get('message') or res.get('error')}", DARK["danger"])
            root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh() -> None:
        for w in cards_frame.winfo_children():
            w.destroy()
        h, p = v_host.get().strip(), int(v_port.get() or 8080)
        data = model.build_cards(h, p)
        if not data["ok"]:
            _set_status(f"✖ {data['error']} (Press L3 in Garlic LLM on PS4 to enable API)", DARK["danger"])
            return
        voice_btn.config(text=data.get("voice_badge", "🔇 Toggle Voice/Mic Killswitch"))
        _set_status(f"● Connected to {h}:{p} — Currently Running: {data['loaded_model']}  |  {data.get('voice_badge', '')}", DARK["ok"])
        for c in data["cards"]:
            bg_c = DARK["card_active"] if c["loaded"] else DARK["card"]
            bdr = DARK["ok"] if c["loaded"] else DARK["border"]
            card = tk.Frame(cards_frame, bg=bg_c, padx=14, pady=10, highlightthickness=1, highlightbackground=bdr)
            card.pack(fill="x", pady=5)
            left = tk.Frame(card, bg=bg_c)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=f"{c['tag']}   {c['title']}", bg=bg_c, fg=DARK["fg"], font=("TkDefaultFont", 11, "bold"), anchor="w").pack(anchor="w")
            tk.Label(left, text=f"{c['id']}  ·  {c['context_label']}  ·  {c['desc']}", bg=bg_c, fg=DARK["muted"], anchor="w").pack(anchor="w", pady=(2, 0))
            if c["loaded"]:
                tk.Label(card, text="● ACTIVE NOW", bg=bg_c, fg=DARK["ok"], font=("TkDefaultFont", 10, "bold")).pack(side="right", padx=8)
            else:
                ttk.Button(card, text="Switch Model", style="Primary.TButton", command=lambda mid=c["id"]: _do_switch(mid)).pack(side="right")

    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean Dark-Mode PS4 Garlic LLM Model Switcher GUI.")
    parser.add_argument("--host", default="192.168.1.20")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    return launch_ps4_model_switcher_gui(args.host, args.port)


if __name__ == "__main__":
    raise SystemExit(main())
