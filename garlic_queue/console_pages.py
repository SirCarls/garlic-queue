"""Dedicated per-console page specifications and uncluttered UI builders for the Consoles tab.

Design principle:
- Every console page shows ONLY the 2-3 essential inputs and 1-2 primary actions up front.
- Advanced options (custom LLM model embedding, FTP credentials/profiles, alternate temp dirs,
  GPU/Memory oracle test packs, and PC-to-PC GLK1 notes) live inside clean collapsible drawers
  (`▸ Advanced ...`) and quick guides (`▸ Quick Guide`), collapsed by default.
- Direct PS4 delivery always uses 1-stream GoldHEN FTP (:2121); GLK1 (:8083) is strictly
  separated as a PC-to-PC relay option so encryption never breaks direct console connections.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable

from . import (
    build_work,
    cod3_oracle_tests,
    cod3_overnight_oracle,
    console_deploy,
    consoles,
    gpu_mem_oracle_tests,
    gui_dialogs,
    og_xbox_oracle,
    port_ps4_model,
    ps4_custom_pkg_studio,
    ps4_pkg_builder,
)

PS3_LAYOUT = """\
On this PC, in the oracle's folder: ps3-math-node.gnpdrm.pkg (or ps3-math-node.pkg)
Send to PS3 does two things through webMAN MOD:
  1. FTP upload (port 21) -> /dev_hdd0/packages/ps3-math-node.pkg
  2. asks webMAN to install -> http://<PS3>/install_ps3/dev_hdd0/packages/ps3-math-node.pkg
Installed on the PS3:
  /dev_hdd0/game/MATHV0001/  the app's folder (MATHV0001 = the App ID)
  PARAM.SFO                  name and ID the XMB shows ("PS3 Math Oracle")
  USRDIR/config.txt           key and port (text file the user can edit; optional)
  USRDIR/EBOOT.BIN           the program itself (the key is built into it)
USB stick instead: FAT32 + MBR, .pkg in top folder -> Package Manager -> Standard."""

X360_LAYOUT = """\
On this PC, in the oracle's folder: x360/xenon_oracle.elf32 (staged copy: done/x360/for-the-stick/xenon.elf)
Copy to USB stick puts it on a FAT32 stick in its top folder:
  <USB stick>/xenon.elf      the program (XeLL looks for exactly this name)
Update over Ethernet FTP (:21) WITHOUT unplugging the USB stick:
  1. Boot Aurora (xboxftp/xboxftp, NOVA :9999) or XeXMenu 1.2 (xbox/xbox, auto PASV->PORT fallback) with the USB stick plugged in.
     (XeLL Reloaded has NO FTP server — you must be in Aurora, XeXMenu 1.2, or FSD 3 to FTP.)
  2. Click 'Send xenon.elf -> /Usb0/ (FTP :21)' to update /Usb0/xenon.elf (1-stream atomic .part upload).
     .xex apps deploy to /Hdd1/Apps/GarlicOracle/ (FATX 42-char limit; root /default.xex E71 & NAND/Flash blocked).
  3. Launch XeLL Launch (Usb:\\Apps\\Garlic 360 Oracle\\default.xex) to boot the new /Usb0/xenon.elf.
Blocked root files (refused): updflash.bin, updxell.bin, kboot.conf, xenon.z, vmlinux.
On the 360: start XeLL (IPTVHaxx / BadAvatar -> XeLL, or eject on RGH/Peer Pressure)."""

PS4_LAYOUT = """\
Custom Multi-Model Garlic-LLM Fork (Title ID: GRLCCST01 — isolated from PSAI00001/02/03/09/27/29):
  - Already have a compiled .pkg? Pick it in 'Prebuilt .pkg File' and click 'Build & Send .pkg to PS4'.
  - Building from source? Point 'garlic-llm Repo' to your cloned garlic-llm folder (runs patcher + build_chat.py --custom).
  - Direct to PS4: uses 1-stream GoldHEN FTP (:2121 -> /data/pkg/) with 64-bit LIST size check (handles >4 GiB PKGs).
  - Reserve GLK1 (:8083) strictly for PC-to-PC relays (PS4 does not listen on GLK1 :8083 natively).
  - On PS4 (FW 9.00-14.02 incl. 12.00 Vue-After-Free): Settings -> GoldHEN -> Package Installer (HDD/All), then delete staged .pkg."""

PS2_LAYOUT = """\
PlayStation 2 (MIPS R5900 EE / VU0-VU1 / GS — strictly isolated from Xbox 360 & PS3):
  - USB stick (Ethernet-free): FAT32 + MBR stick, stage QUEUE_CHECK.ELF and optional MY_MOD.IRX under mass0:/GARLIC_PS2/.
  - Boot via FreeMCBoot -> Configure OSDSYS -> Save CNF to MC0.
  - Network Adaptor / Ethernet (optional): enable uLaunchELF PS2Net or OPL FTP server (:21) and deploy .elf / .irx directly."""

OG_XBOX_LAYOUT = """\
Original Xbox (32-bit x86 Pentium III little-endian + NV2A — strictly isolated from Xbox 360 PPC32 & PS3 PPC64):
  - FTP deploy (:21): requires EvolutionX, UnleashX, or XBMC dashboard FTP server (default login: xbox / xbox) -> /E/Apps/GarlicOracle/default.xbe.
  - x87 Math Oracle: evaluates IA-32 / x87 control-word checks (0x027F, 0x007F, 0x0E7F) and xboxkrnl.exe ordinals (1..378).
  - Never touches /C/ dashboard files; always verifies private-LAN IP, FATX 42-char limits, and XBEH magic before upload."""

PC_LAYOUT = """\
PC Host & Network Oracles Overview:
  - PC host x86-64 / x87 (x87_eval) covers PC and Original Xbox float math only; never substitutes for Cell/RSX or Xenon/Xenos.
  - Use GLK1 Mutual-Auth AEAD (:8083) strictly for encrypted PC-to-PC transfers; direct console transfers use each console's native FTP/USB.
  - Offline consoles always stamp 'Not assessed'. Use 'Find My Consoles on Private LAN' to discover active PS3/Xbox 360 oracles."""


@dataclass(frozen=True)
class ConsolePageSpec:
    """Declarative metadata for one dedicated per-console page inside the Consoles tab."""

    cid: str
    title: str
    subtitle: str
    header: str
    arch: str
    transport: str
    layout_doc: str


CONSOLE_PAGE_SPECS: tuple[ConsolePageSpec, ...] = (
    ConsolePageSpec(
        cid="ps4",
        title="PlayStation 4",
        subtitle="Garlic-LLM .pkg + GoldHEN FTP :2121",
        header="PlayStation 4 — Garlic-LLM & GoldHEN FTP",
        arch="x86-64 AMD Jaguar + GCN",
        transport="GoldHEN FTP :2121 / HTTP :8080 & :8082",
        layout_doc=PS4_LAYOUT,
    ),
    ConsolePageSpec(
        cid="ps3",
        title="PlayStation 3",
        subtitle="Cell Oracle + webMAN MOD :21",
        header="PlayStation 3 — Cell PPU/SPU Oracle",
        arch="Cell BE (PPC64 + 6x SPU) + RSX",
        transport="webMAN MOD FTP :21 / HTTP :80 / Oracle :8080",
        layout_doc=PS3_LAYOUT,
    ),
    ConsolePageSpec(
        cid="x360",
        title="Xbox 360",
        subtitle="PPC32 Oracle + XeLL USB / FTP :21",
        header="Xbox 360 — Xenon PPC32 / VMX128 Oracle",
        arch="Xenon PPC32 / VMX128 + Xenos",
        transport="FAT32 USB (XeLL) / FTP :21 / Oracle :8080 / NOVA :9999",
        layout_doc=X360_LAYOUT,
    ),
    ConsolePageSpec(
        cid="ps2",
        title="PlayStation 2",
        subtitle="FreeMCBoot USB + PS2Net FTP :21",
        header="PlayStation 2 — FreeMCBoot USB & PS2Net",
        arch="MIPS R5900 EE / VU0-VU1 + GS",
        transport="FAT32 MBR USB (mass0:/) / PS2Net FTP :21",
        layout_doc=PS2_LAYOUT,
    ),
    ConsolePageSpec(
        cid="og_xbox",
        title="Original Xbox",
        subtitle="x86-32 / NV2A + Dashboard FTP :21",
        header="Original Xbox — x86-32 / NV2A & FTP",
        arch="x86-32 Pentium III / x87 + NV2A",
        transport="UnleashX / XBMC / EvolutionX FTP :21",
        layout_doc=OG_XBOX_LAYOUT,
    ),
    ConsolePageSpec(
        cid="pc",
        title="PC & Network",
        subtitle="Fleet Discovery + Global Work Dir",
        header="PC Host, Fleet Discovery & Temp Work Dir",
        arch="x86-64 / x87 Host",
        transport="LAN Discovery / GLK1 PC-to-PC :8083",
        layout_doc=PC_LAYOUT,
    ),
)

CONSOLE_PAGE_MAP: dict[str, ConsolePageSpec] = {spec.cid: spec for spec in CONSOLE_PAGE_SPECS}
CONSOLE_TARGETS: tuple[tuple[str, str, str], ...] = tuple(
    (spec.cid, spec.title, spec.subtitle) for spec in CONSOLE_PAGE_SPECS
)

_CID_ALIASES: dict[str, str] = {
    "xbox": "og_xbox",
    "ogxbox": "og_xbox",
    "og-xbox": "og_xbox",
    "original_xbox": "og_xbox",
}


def normalize_console_id(cid: str) -> str:
    """Resolve a console page id (including aliases like 'xbox' -> 'og_xbox')."""
    key = str(cid or "").strip().lower()
    key = _CID_ALIASES.get(key, key)
    if key not in CONSOLE_PAGE_MAP:
        valid = ", ".join(CONSOLE_PAGE_MAP)
        raise ValueError(f"Unknown console page {cid!r}; expected one of: {valid}")
    return key


def get_page_spec(cid: str) -> ConsolePageSpec:
    """Return the `ConsolePageSpec` for `cid` (or raise ValueError if unknown)."""
    return CONSOLE_PAGE_MAP[normalize_console_id(cid)]


def _render_page_banner(ctx: Any, spec: ConsolePageSpec, *, live_keys: tuple[str, ...] = (), static_status: str = "") -> None:
    """Render a compact per-console header bar with architecture, transport, and status."""
    tk = ctx.tk
    colors = ctx.colors
    banner = tk.Frame(
        ctx.deck_holder,
        background=colors["panel"],
        highlightthickness=1,
        highlightbackground=colors["border"],
        padx=12,
        pady=8,
    )
    banner.pack(fill="x", pady=(0, 10))

    tk.Label(
        banner,
        text=f"{spec.arch}   •   {spec.transport}",
        background=colors["panel"],
        foreground=colors["muted"],
        font=("TkDefaultFont", 9),
        anchor="w",
    ).pack(anchor="w")

    if live_keys:
        for which in live_keys:
            name = "PlayStation 3" if which == "ps3" else "Xbox 360"
            light_w = ctx.status_light(banner, colors, name, background=colors["panel"])
            light_w.pack(anchor="w", pady=(4, 0))
            ctx.register_page_light(which, light_w)
    elif static_status:
        tk.Label(
            banner,
            text=static_status,
            background=colors["panel"],
            foreground=colors["fg"],
            font=("TkDefaultFont", 9),
            anchor="w",
            justify="left",
        ).pack(anchor="w", pady=(4, 0))


def _make_collapsible(ctx: Any, title: str, *, initially_open: bool = False) -> Any:
    """Create a clean collapsible section so advanced options & guides stay out of the way."""
    tk = ctx.tk
    ttk = ctx.ttk
    colors = ctx.colors

    box = tk.Frame(
        ctx.deck_holder,
        background=colors["panel"],
        highlightthickness=1,
        highlightbackground=colors["border"],
        padx=10,
        pady=6,
    )
    box.pack(fill="x", pady=(0, 8))

    is_open = {"v": bool(initially_open)}
    body = ttk.Frame(box)
    body.columnconfigure(1, weight=1)

    def _toggle() -> None:
        is_open["v"] = not is_open["v"]
        btn.configure(text=("▾ " if is_open["v"] else "▸ ") + title)
        if is_open["v"]:
            body.pack(fill="x", pady=(8, 2))
        else:
            body.pack_forget()

    btn = tk.Button(
        box,
        text=("▾ " if initially_open else "▸ ") + title,
        anchor="w",
        background=colors["panel"],
        foreground=colors["fg"],
        activebackground=colors["select"],
        activeforeground="#ffffff",
        relief="flat",
        font=("TkDefaultFont", 9, "bold"),
        command=_toggle,
    )
    btn.pack(fill="x")
    if initially_open:
        body.pack(fill="x", pady=(8, 2))
    return body


def _add_quick_guide(ctx: Any, title: str, text: str) -> None:
    """Add a collapsed-by-default quick guide drawer at the bottom of a console page."""
    body = _make_collapsible(ctx, title, initially_open=False)
    ctx.ttk.Label(body, text=text, style="Muted.TLabel", justify="left", wraplength=680).grid(
        row=0, column=0, columnspan=3, sticky="w"
    )


def _deploy_console_file_via_ftp(
    ctx: Any,
    *,
    deploy_target: str,
    ip_field: str,
    title: str,
    filetypes: list[tuple[str, str]],
    user_field: str | None = None,
    pass_field: str | None = None,
    profile_field: str | None = None,
    trigger_ps3_install: bool = False,
    remote_dir: str = "",
    remote_filename: str = "",
    local_path: str | None = None,
    confirm_note: str = "",
) -> None:
    """Shared safe FTP pre-flight dry-run + confirmation + background upload helper."""
    host = ctx.fields[ip_field].get().strip()
    if not host:
        defaults = console_deploy.CONSOLE_DEPLOY_DEFAULTS.get(deploy_target, {})
        hint = defaults.get("ip_hint", "")
        ctx.push_line(f"[WARN] Enter the {defaults.get('name', deploy_target)} private-LAN IP first. {hint}".strip())
        return
    picked = local_path if local_path else ctx.filedialog.askopenfilename(title=title, filetypes=filetypes, parent=ctx.outer)
    if not picked:
        return
    eff_rdir = remote_dir
    eff_rname = remote_filename
    if deploy_target == "x360" and not eff_rdir and Path(picked).suffix.lower() in (".elf", ".elf32"):
        # XeLL Reloaded only boots xenon.elf from the root of /Usb0 (or /Hdd1), never from /Hdd1/Apps/GarlicOracle/.
        eff_rdir = "/Usb0"
        eff_rname = eff_rname or "xenon.elf"
        if not confirm_note:
            confirm_note = (
                "\n\nXbox 360 must be in Aurora or XeXMenu 1.2 (XeLL has no FTP server). "
                "After upload, launch XeLL Launch to boot /Usb0/xenon.elf."
            )
    s_now = ctx.current_settings()
    ftp_profile = ctx.fields[profile_field].get().strip().lower() if profile_field and profile_field in ctx.fields else ""
    username = ctx.fields[user_field].get().strip() if user_field and user_field in ctx.fields else None
    password = ctx.fields[pass_field].get() if pass_field and pass_field in ctx.fields else None
    try:
        target_uid = (ctx.active_unit_id() if callable(getattr(ctx, "active_unit_id", None)) else "") or deploy_target
        dry = console_deploy.deploy_artifact(
            s_now,
            deploy_target,
            host,
            picked,
            console_id=target_uid,
            remote_dir=eff_rdir,
            remote_filename=eff_rname,
            username=username or None,
            password=password,
            ftp_profile=ftp_profile,
            dry_run=True,
            trigger_ps3_install=trigger_ps3_install,
        )
    except Exception as exc:  # noqa: BLE001
        ctx.push_line(f"[FAIL] Pre-flight check blocked: {exc}")
        return
    plan = dry["plan"]
    ftp_user = dry.get("ftp_user") or "anonymous"
    if not ctx.messagebox.askyesno(
        f"Confirm {plan['console_type'].upper()} FTP :{plan['port']} Deploy",
        f"Upload {plan['local_file']} ({plan['magic']}, {plan['size_bytes']:,} B)\n"
        f"to ftp://{ftp_user}@{plan['host']}:{plan['port']}{plan['remote_dir']}/{plan['remote_filename']}?"
        f"{confirm_note}",
        parent=ctx.outer,
    ):
        return
    ctx.run_bg(
        f"Deploy {plan['console_type'].upper()} via FTP",
        lambda: ctx.push_line(
            f"[OK] {console_deploy.deploy_artifact(s_now, deploy_target, host, picked, console_id=target_uid, remote_dir=eff_rdir, remote_filename=eff_rname, username=username or None, password=password, ftp_profile=ftp_profile, dry_run=False, trigger_ps3_install=trigger_ps3_install)['message']}"
        ),
    )


def _add_gpu_mem_section(ctx: Any, parent: Any, *, row_start: int, console_key: str, live_label: str) -> None:
    """Compact GPU & Memory Oracle test pack runner inside an Advanced drawer."""
    ttk = ctx.ttk
    pack_items = list(gpu_mem_oracle_tests.PACK_LABELS.items())
    label_to_pack = {lbl: key for key, lbl in pack_items}
    pack_var = ctx.fields[f"{console_key}_gpu_pack"]

    def _run_suite(mode: str) -> None:
        pk = label_to_pack.get(pack_var.get(), "all")

        def _job() -> None:
            res = gpu_mem_oracle_tests.GpuMemSuiteRunner(ctx.current_settings()).run(
                mode=mode, pack=pk, log_fn=ctx.push_line
            )
            ctx.last_reports[console_key] = str(res.get("report_path") or "")

        ctx.run_bg(f"GPU/Memory Tests ({mode}, {pk})", _job)

    ttk.Separator(parent, orient="horizontal").grid(row=row_start, column=0, columnspan=3, sticky="ew", pady=(8, 6))
    ttk.Label(parent, text="GPU & Memory Oracle Tests", style="Heading.TLabel").grid(
        row=row_start + 1, column=0, columnspan=3, sticky="w", pady=(0, 4)
    )
    row_p = ttk.Frame(parent)
    row_p.grid(row=row_start + 2, column=0, columnspan=3, sticky="ew", pady=(0, 6))
    ttk.Label(row_p, text="Test Pack:").pack(side="left", padx=(0, 6))
    ttk.Combobox(row_p, textvariable=pack_var, state="readonly", values=[lbl for _, lbl in pack_items], width=44).pack(side="left")

    row_b = ttk.Frame(parent)
    row_b.grid(row=row_start + 3, column=0, columnspan=3, sticky="w")
    ttk.Button(row_b, text="Offline Pre-Check", command=lambda: _run_suite("offline")).pack(side="left")
    ttk.Button(row_b, text=live_label, command=lambda: _run_suite(console_key)).pack(side="left", padx=(8, 0))
    ttk.Button(row_b, text="Compare PS3 vs 360", command=lambda: _run_suite("compare")).pack(side="left", padx=(8, 0))
    ttk.Button(
        row_b,
        text="Latest Report",
        command=lambda: ctx.push_line(
            f"[REPORT] {ctx.last_reports.get(console_key)}"
            if ctx.last_reports.get(console_key)
            else "[NOTE] Run a test pack first to generate a report."
        ),
    ).pack(side="left", padx=(8, 0))


def _add_cod3_oracle_section(ctx: Any, parent: Any, *, row_start: int, console_key: str, live_label: str) -> None:
    """CoD3-targeted PS3 & Xbox 360 hardware oracle test pack runner (no LLM)."""
    ttk = ctx.ttk
    pack_items = list(cod3_oracle_tests.PACK_LABELS.items())
    label_to_pack = {lbl: key for key, lbl in pack_items}
    pack_var = ctx.fields[f"{console_key}_cod3_pack"]

    def _run_suite(mode: str) -> None:
        pk = label_to_pack.get(pack_var.get(), "all")

        def _job() -> None:
            res = cod3_oracle_tests.Cod3OracleSuiteRunner(ctx.current_settings()).run(
                mode=mode, pack=pk, log_fn=ctx.push_line
            )
            ctx.last_reports[f"{console_key}_cod3"] = str(res.get("report_path") or "")

        ctx.run_bg(f"CoD3 Oracle Tests ({mode}, {pk})", _job)

    def _run_overnight(mode: str) -> None:
        def _job() -> None:
            res = cod3_overnight_oracle.Cod3OvernightRunner(ctx.current_settings()).run(
                mode=mode, hours=8.0, cases_per_cycle=250, log_fn=ctx.push_line
            )
            ctx.last_reports[f"{console_key}_cod3"] = str(res.get("summary_path") or "")

        ctx.run_bg(f"CoD3 Overnight Soak ({mode}, 8h)", _job)

    def _stop_overnight() -> None:
        s_now = ctx.current_settings()
        rep_dir = Path(s_now.data_path) / "reports" if getattr(s_now, "data_path", None) else Path("data/reports")
        dirs = sorted(rep_dir.glob("overnight-cod3-*")) if rep_dir.is_dir() else []
        stopped = []
        for d in dirs:
            pf = d / "progress.json"
            if pf.is_file():
                try:
                    if json.loads(pf.read_text(encoding="utf-8")).get("stopped_by") == "running":
                        (d / "STOP").write_text("stop\n", encoding="utf-8")
                        stopped.append(d.name)
                except Exception:  # noqa: BLE001
                    pass
        if not stopped and dirs:
            (dirs[-1] / "STOP").write_text("stop\n", encoding="utf-8")
            stopped.append(dirs[-1].name)
        ctx.push_line(
            f"[STOP] Requested graceful stop in {', '.join(stopped)}"
            if stopped
            else "[NOTE] No active CoD3 overnight run directory found."
        )

    ttk.Separator(parent, orient="horizontal").grid(row=row_start, column=0, columnspan=3, sticky="ew", pady=(8, 6))
    ttk.Label(parent, text="CoD3 Hardware Oracle Tests (PS3 / X360, no LLM)", style="Heading.TLabel").grid(
        row=row_start + 1, column=0, columnspan=3, sticky="w", pady=(0, 4)
    )
    row_p = ttk.Frame(parent)
    row_p.grid(row=row_start + 2, column=0, columnspan=3, sticky="ew", pady=(0, 6))
    ttk.Label(row_p, text="CoD3 Pack:").pack(side="left", padx=(0, 6))
    ttk.Combobox(row_p, textvariable=pack_var, state="readonly", values=[lbl for _, lbl in pack_items], width=48).pack(side="left")

    row_b = ttk.Frame(parent)
    row_b.grid(row=row_start + 3, column=0, columnspan=3, sticky="w")
    ttk.Button(row_b, text="Offline Pre-Check", command=lambda: _run_suite("offline")).pack(side="left")
    ttk.Button(row_b, text=live_label, command=lambda: _run_suite(console_key)).pack(side="left", padx=(8, 0))
    ttk.Button(row_b, text="Compare PS3 vs 360", command=lambda: _run_suite("compare")).pack(side="left", padx=(8, 0))
    ttk.Button(
        row_b,
        text="Latest CoD3 Report",
        command=lambda: ctx.push_line(
            f"[REPORT] {ctx.last_reports.get(f'{console_key}_cod3')}"
            if ctx.last_reports.get(f"{console_key}_cod3")
            else "[NOTE] Run a CoD3 pack first to generate a report."
        ),
    ).pack(side="left", padx=(8, 0))

    row_o = ttk.Frame(parent)
    row_o.grid(row=row_start + 4, column=0, columnspan=3, sticky="w", pady=(6, 0))
    ttk.Button(row_o, text=f"Overnight 8h ({console_key.upper()})", command=lambda: _run_overnight(console_key)).pack(side="left")
    ttk.Button(row_o, text="Overnight 8h (Compare PS3 vs 360)", command=lambda: _run_overnight("compare")).pack(side="left", padx=(8, 0))
    ttk.Button(row_o, text="Stop Overnight", command=_stop_overnight).pack(side="left", padx=(8, 0))


def _build_ps4_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    ps4_ip = ctx.fields["ps4_ip"].get().strip()
    _render_page_banner(
        ctx,
        spec,
        static_status=(
            f"PS4 IP: {ps4_ip or '(not set)'}   •   Direct GoldHEN FTP :{ctx.fields['ps4_ftp_port'].get().strip() or '2121'} "
            "(plain LAN FTP — never uses GLK1)"
        ),
    )

    ps4_nb = ttk.Notebook(ctx.deck_holder)
    ps4_nb.pack(fill="both", expand=True)
    main_tab = ttk.Frame(ps4_nb, padding=4)
    custom_tab = ttk.Frame(ps4_nb, padding=4)
    ps4_nb.add(main_tab, text="PS4 Delivery & Setup")
    ps4_nb.add(custom_tab, text="Garlic Custom Package")

    orig_holder = ctx.deck_holder
    ctx.deck_holder = main_tab
    try:
        # --- Main Card: Simple, obvious 3-field setup + 2 clear buttons
        c_main = ctx.make_card(ctx.deck_holder, "Send or Build Garlic-LLM (.pkg) for PS4")
        ctx.add_row(c_main, 0, "PS4 LAN IP", ctx.fields["ps4_ip"])
        ctx.add_row(c_main, 1, "Prebuilt .pkg (easiest)", ctx.fields["ps4_existing_pkg"], browse="pkg")
        ctx.add_row(c_main, 2, "OR garlic-llm Repo", ctx.fields["ps4_repo"], browse="dir")
        done_p = ctx.resolve_done_dir("ps4") if hasattr(ctx, "resolve_done_dir") else build_work.resolve_done_dir("ps4")
        done_row = ttk.Frame(c_main)
        done_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 2))
        ttk.Label(done_row, text=f"Done Builds (stays): {done_p}", style="Muted.TLabel").pack(side="left")
        if hasattr(ctx, "open_done_dir"):
            ttk.Button(done_row, text="Open Done Folder", command=lambda: ctx.open_done_dir("ps4")).pack(side="right")

        b_row = ttk.Frame(c_main)
        b_row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 2))
        b1 = ttk.Button(
            b_row,
            text="Build & Send .pkg to PS4 (FTP :2121)",
            style="Big.TButton",
            command=lambda: ctx.run_ps4_one_click(deliver_ftp=True),
        )
        b1.pack(side="left")
        ctx.step_buttons.append(b1)

        def _check_ps4_oracles() -> None:
            res = ps4_pkg_builder.assess_ps4_and_network_oracles(
                ps4_host=ctx.fields["ps4_ip"].get().strip(),
                network_oracles=ctx.collect_network_oracles(),
            )
            tag = "[OK]" if res.get("ok") else "[NOTE]"
            ctx.push_line(f"{tag} PS4 & Oracles: {res.get('summary') or res.get('status') or json.dumps(res)[:240]}")

        ttk.Button(
            b_row,
            text="Check PS4 & Oracles",
            command=lambda: ctx.run_bg("Check PS4 & Network Oracles", _check_ps4_oracles),
        ).pack(side="left", padx=(8, 0))
        b3 = ttk.Button(b_row, text="Delete Staged .pkg", command=ctx.cleanup_ps4_remote_pkg)
        b3.pack(side="left", padx=(8, 0))
        ctx.step_buttons.append(b3)

        # --- Collapsible Advanced Card: Custom LLMs, Budget, Temp Dir, Oracle Sync & Studios
        adv = _make_collapsible(ctx, "Advanced: Custom LLM Models, Build Mode, Temp Dir & Studios", initially_open=False)
        mode_row = ttk.Frame(adv)
        mode_row.grid(row=0, column=0, columnspan=3, sticky="ew", pady=3)
        ttk.Label(mode_row, text="Build Mode:").pack(side="left", padx=(0, 6))
        ttk.Combobox(
            mode_row,
            textvariable=ctx.fields["ps4_build_mode"],
            state="readonly",
            values=("dual", "27b", "thin-shell"),
            width=12,
        ).pack(side="left", padx=(0, 12))
        ttk.Label(mode_row, text="PS4 Model:").pack(side="left", padx=(0, 6))
        ttk.Combobox(
            mode_row,
            textvariable=ctx.fields["ps4_revision"],
            state="readonly",
            values=tuple(ps4_custom_pkg_studio.PS4_REVISIONS.keys()),
            width=16,
        ).pack(side="left", padx=(0, 12))
        ttk.Label(mode_row, text="Free HDD (GiB):").pack(side="left", padx=(0, 4))
        ttk.Entry(mode_row, textvariable=ctx.fields["ps4_free_gib"], width=7).pack(side="left")

        ctx.add_row(adv, 1, "Embed Models (csv)", ctx.fields["ps4_embed_models"])
        preset_row = ttk.Frame(adv)
        preset_row.grid(row=2, column=0, columnspan=3, sticky="ew", pady=3)
        ttk.Label(preset_row, text="Add LLM Preset:").pack(side="left", padx=(0, 6))
        preset_slugs = tuple(port_ps4_model.CURATED_PS4_PRESETS.keys())
        preset_pick = ctx.tk.StringVar(master=ctx.outer, value=preset_slugs[0] if preset_slugs else "")
        ttk.Combobox(preset_row, textvariable=preset_pick, state="readonly", values=preset_slugs, width=28).pack(side="left", padx=(0, 6))

        def _add_preset_slug() -> None:
            slug = preset_pick.get().strip()
            if not slug:
                return
            cur = [s.strip() for s in ctx.fields["ps4_embed_models"].get().split(",") if s.strip()]
            if slug not in cur:
                cur.append(slug)
                ctx.fields["ps4_embed_models"].set(", ".join(cur))

        def _check_hdd_budget() -> None:
            embeds = [s.strip() for s in ctx.fields["ps4_embed_models"].get().split(",") if s.strip()]
            mode_now = ctx.fields["ps4_build_mode"].get().strip().lower()
            try:
                free_gib = float(ctx.fields["ps4_free_gib"].get().strip() or "150")
            except ValueError:
                ctx.push_line("[FAIL] Free HDD (GiB) must be a number (e.g. 150).")
                return
            budget = port_ps4_model.plan_ps4_storage_budget(
                embeds,
                (),
                free_gib=free_gib,
                thin_shell=(mode_now in ("thin-shell", "thin_shell")),
                include_stock_dual=(mode_now == "dual"),
            )
            tag = "[OK]" if budget.get("ok") else "[FAIL]"
            ctx.push_line(
                f"{tag} PS4 2x HDD Budget ({budget.get('mode')}): PKG ~{budget.get('pkg_gib')} GiB | "
                f"2x FTP Peak ~{budget.get('ftp_install_peak_gib')} GiB | Free after install ~{budget.get('remaining_free_gib')} GiB"
            )
            if budget.get("warning"):
                ctx.push_line(f"[WARN] {budget['warning']}")

        ttk.Button(preset_row, text="Add", command=_add_preset_slug).pack(side="left")
        ttk.Button(preset_row, text="Check 2x HDD Budget", command=_check_hdd_budget).pack(side="left", padx=(8, 0))

        ctx.add_row(adv, 3, "Custom Title ID", ctx.fields["ps4_title_id"])
        ctx.add_row(adv, 4, "GoldHEN FTP Port", ctx.fields["ps4_ftp_port"])
        ctx.add_row(adv, 5, "PKG Builder Bin (opt)", ctx.fields["ps4_builder_bin"], browse="file")
        ctx.add_row(adv, 6, "Temp Build Dir (opt)", ctx.fields["ps4_work_dir"], browse="dir")

        adv_btns = ttk.Frame(adv)
        adv_btns.grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 2))
        b2 = ttk.Button(adv_btns, text="Only Stage / Build .pkg", command=lambda: ctx.run_ps4_one_click(deliver_ftp=False))
        b2.pack(side="left")
        ctx.step_buttons.append(b2)

        def _sync_oracles_ps4() -> None:
            res = ps4_pkg_builder.sync_oracles_manifest_via_ftp(
                ctx.fields["ps4_ip"].get().strip(),
                ctx.collect_network_oracles(),
                port=int(ctx.fields["ps4_ftp_port"].get().strip() or "2121"),
            )
            tag = "[OK]" if res.get("ok") else "[FAIL]"
            ctx.push_line(f"{tag} Sync Oracles -> PS4: {res.get('message') or json.dumps(res)[:240]}")

        ttk.Button(
            adv_btns,
            text="Sync Oracles -> PS4",
            command=lambda: ctx.run_bg("Sync Oracles to PS4", _sync_oracles_ps4),
        ).pack(side="left", padx=(8, 0))
        ttk.Button(adv_btns, text="PKG Creator Window...", command=ctx.open_ps4_pkg_window).pack(side="left", padx=(8, 0))
        ttk.Button(adv_btns, text="Multi-Model Studio...", command=ctx.open_ps4_custom_studio).pack(side="left", padx=(8, 0))

        _add_quick_guide(ctx, "Quick Guide: How PS4 Delivery Works", spec.layout_doc)
    finally:
        ctx.deck_holder = orig_holder

    # --- Sub-tab 2: Embedded Garlic Custom Package panel (from modules/garlic_custom_pkg.py)
    ps4_panels = getattr(ctx, "ps4_panels", None) or []
    panel_builder = getattr(ctx, "build_panel_tab", None)
    if ps4_panels and panel_builder:
        for _title, p_build, p_problem in ps4_panels:
            panel_widget = panel_builder(custom_tab, p_build, p_problem, ctx.colors)
            panel_widget.pack(fill="both", expand=True)
    else:
        ttk.Label(
            custom_tab,
            text="Garlic Custom Package module is not installed in modules/ here. You can still open Multi-Model Studio:",
            style="Muted.TLabel",
            wraplength=640,
            justify="left",
        ).pack(anchor="w", pady=(8, 8))
        ttk.Button(custom_tab, text="Open Multi-Model Studio...", command=ctx.open_ps4_custom_studio).pack(anchor="w")


def _build_ps3_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    _render_page_banner(ctx, spec, live_keys=("ps3",))

    c_main = ctx.make_card(ctx.deck_holder, "PlayStation 3 Oracle Setup")
    ttk.Checkbutton(c_main, text="Enable PlayStation 3 oracle", variable=ctx.use_ps3).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 4)
    )
    ctx.add_row(c_main, 1, "PS3 LAN IP", ctx.fields["ps3_ip"])

    b_row = ttk.Frame(c_main)
    b_row.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 2))
    b1 = ttk.Button(
        b_row,
        text="Make PS3 App & Install via webMAN",
        style="Big.TButton",
        command=lambda: ctx.ps3_one_click(install=True),
    )
    b1.pack(side="left")
    ctx.step_buttons.append(b1)
    ttk.Button(
        b_row,
        text="Self-Test PS3",
        command=lambda: ctx.run_bg("Self-test PS3", lambda: ctx.get_backend() and ctx.get_backend().action_selftest(ctx.cfg_dict(), "ps3")),
    ).pack(side="left", padx=(8, 0))
    ttk.Button(
        b_row,
        text="Save Settings",
        command=lambda: ctx.save_backend_cfg() and ctx.push_line("[OK] PS3 settings saved."),
    ).pack(side="left", padx=(8, 0))

    adv = _make_collapsible(ctx, "Advanced: webMAN Credentials, Direct FTP, Temp Dir & GPU/Memory Tests", initially_open=False)
    ctx.add_row(adv, 0, "Oracle Port", ctx.fields["port"])
    ctx.add_row(adv, 1, "webMAN FTP User", ctx.fields["ftp_user"])
    ctx.add_row(adv, 2, "webMAN FTP Pass", ctx.fields["ftp_pass"], secret=True)
    ctx.add_row(adv, 3, "Oracle Folder", ctx.folder_var, browse="dir")
    ctx.add_row(adv, 4, "Alternate Temp Dir (opt)", ctx.fields["ps3_work_dir"], browse="dir")

    adv_btns = ttk.Frame(adv)
    adv_btns.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 2))
    b2 = ttk.Button(adv_btns, text="Only Make .pkg", command=lambda: ctx.ps3_one_click(install=False))
    b2.pack(side="left")
    ctx.step_buttons.append(b2)
    ttk.Button(
        adv_btns,
        text="Deploy .pkg / .self via FTP :21...",
        command=lambda: _deploy_console_file_via_ftp(
            ctx,
            deploy_target="ps3",
            ip_field="ps3_ip",
            title="Pick PS3 .pkg / .self / .elf to Deploy via webMAN FTP :21",
            filetypes=[("PS3 Packages & Binaries", "*.pkg *.self *.elf"), ("All files", "*.*")],
            user_field="ftp_user",
            pass_field="ftp_pass",
            trigger_ps3_install=True,
        ),
    ).pack(side="left", padx=(8, 0))

    _add_gpu_mem_section(ctx, adv, row_start=6, console_key="ps3", live_label="Run Live on PS3")
    _add_cod3_oracle_section(ctx, adv, row_start=10, console_key="ps3", live_label="Run CoD3 on PS3")
    _add_quick_guide(ctx, "Quick Guide: Where PS3 Files Go", spec.layout_doc)


def _build_x360_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    _render_page_banner(ctx, spec, live_keys=("x360",))

    c_main = ctx.make_card(ctx.deck_holder, "Xbox 360 Oracle Setup")
    ttk.Checkbutton(c_main, text="Enable Xbox 360 oracle (--on x360)", variable=ctx.use_360).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 4)
    )
    ctx.add_row(c_main, 1, "Xbox 360 LAN IP", ctx.fields["x360_ip"])
    ctx.add_row(c_main, 2, "FAT32 USB Target (opt)", ctx.fields["x360_usb"], browse="dir")
    done_x = ctx.resolve_done_dir("x360") if hasattr(ctx, "resolve_done_dir") else build_work.resolve_done_dir("x360")
    done_x_row = ttk.Frame(c_main)
    done_x_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 2))
    ttk.Label(done_x_row, text=f"Done Builds (stays after temp clean): {done_x}", style="Muted.TLabel").pack(side="left")
    if hasattr(ctx, "open_done_dir"):
        ttk.Button(done_x_row, text="Open Done Folder", command=lambda: ctx.open_done_dir("x360")).pack(side="right")

    b_row = ttk.Frame(c_main)
    b_row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 2))
    b1 = ttk.Button(b_row, text="Build 360 Oracle & Stage", style="Big.TButton", command=ctx.x360_one_click)
    b1.pack(side="left")
    ctx.step_buttons.append(b1)
    b_local = ttk.Button(b_row, text="Build Local Only", command=lambda: ctx.x360_one_click(stage_only=True))
    b_local.pack(side="left", padx=(8, 0))
    ctx.step_buttons.append(b_local)
    ttk.Button(
        b_row,
        text="Self-Test 360",
        command=lambda: ctx.run_bg("Self-test 360", lambda: ctx.get_backend() and ctx.get_backend().action_selftest(ctx.cfg_dict(), "x360")),
    ).pack(side="left", padx=(8, 0))
    def _send_built_xenon_elf() -> None:
        s_now = ctx.current_settings()
        candidates = [Path(done_x) / "for-the-stick" / "xenon.elf"]
        wf = consoles.work_folder(s_now)
        if wf:
            candidates.append(Path(wf) / "x360" / "xenon_oracle.elf32")
        of = consoles.oracle_folder(s_now)
        if of:
            candidates.append(Path(of) / "x360" / "xenon_oracle.elf32")
        existing = [p for p in candidates if p.is_file()]
        found = str(max(existing, key=lambda p: p.stat().st_mtime)) if existing else None
        _deploy_console_file_via_ftp(
            ctx,
            deploy_target="x360",
            ip_field="x360_ip",
            title="Pick built xenon.elf / xenon_oracle.elf32 to send to /Usb0/xenon.elf",
            filetypes=[("Xbox 360 XeLL ELF", "*.elf *.elf32"), ("All files", "*.*")],
            user_field="x360_ftp_user",
            pass_field="x360_ftp_pass",
            profile_field="x360_ftp_profile",
            remote_dir="/Usb0",
            remote_filename="xenon.elf",
            local_path=found,
            confirm_note=(
                "\n\nRequires Aurora (xboxftp/xboxftp) or XeXMenu 1.2 (xbox/xbox) running with your USB stick plugged in "
                "(XeLL has no FTP server). After upload, launch XeLL Launch to boot /Usb0/xenon.elf."
            ),
        )

    b_row2 = ttk.Frame(c_main)
    b_row2.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 2))
    ttk.Button(
        b_row2,
        text="Send xenon.elf -> /Usb0/ (FTP :21)",
        command=_send_built_xenon_elf,
    ).pack(side="left")
    ttk.Button(
        b_row2,
        text="Deploy .xex / .elf via FTP :21...",
        command=lambda: _deploy_console_file_via_ftp(
            ctx,
            deploy_target="x360",
            ip_field="x360_ip",
            title="Pick Xbox 360 .xex or .elf to Deploy via FTP :21",
            filetypes=[("Xbox 360 Binaries", "*.xex *.elf *.elf32"), ("All files", "*.*")],
            user_field="x360_ftp_user",
            pass_field="x360_ftp_pass",
            profile_field="x360_ftp_profile",
        ),
    ).pack(side="left", padx=(8, 0))
    ttk.Label(
        c_main,
        text="FTP :21 needs Aurora (xboxftp/xboxftp) or XeXMenu 1.2 (xbox/xbox, auto PASV->PORT) — XeLL has no FTP server.",
        style="Muted.TLabel",
        wraplength=680,
        justify="left",
    ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))

    adv = _make_collapsible(ctx, "Advanced: FTP Profile (Aurora/XeXMenu/FSD), 360 E, Temp Dir & GPU/Memory Tests", initially_open=False)
    prof_row = ttk.Frame(adv)
    prof_row.grid(row=0, column=0, columnspan=3, sticky="ew", pady=3)
    ttk.Label(prof_row, text="FTP Server Profile:").pack(side="left", padx=(0, 6))
    prof_box = ttk.Combobox(
        prof_row,
        textvariable=ctx.fields["x360_ftp_profile"],
        state="readonly",
        values=("aurora", "xexmenu", "fsd"),
        width=12,
    )
    prof_box.pack(side="left", padx=(0, 10))
    ttk.Label(prof_row, text="User:").pack(side="left", padx=(0, 4))
    ttk.Entry(prof_row, textvariable=ctx.fields["x360_ftp_user"], width=12).pack(side="left", padx=(0, 10))
    ttk.Label(prof_row, text="Pass:").pack(side="left", padx=(0, 4))
    ttk.Entry(prof_row, textvariable=ctx.fields["x360_ftp_pass"], show="•", width=12).pack(side="left")

    def _on_x360_profile(_event: Any = None) -> None:
        u, p = console_deploy.default_ftp_credentials("x360", ftp_profile=ctx.fields["x360_ftp_profile"].get())
        ctx.fields["x360_ftp_user"].set(u)
        ctx.fields["x360_ftp_pass"].set(p)

    prof_box.bind("<<ComboboxSelected>>", _on_x360_profile)

    ctx.add_row(adv, 1, "Oracle Port", ctx.fields["x360_port"])
    ctx.add_row(adv, 2, "Alternate Temp Dir (opt)", ctx.fields["x360_work_dir"], browse="dir")
    e_chk = ttk.Checkbutton(adv, text="Xbox 360 E (Winchester XeLL build)", variable=ctx.fields["x360_is_e"], onvalue="1", offvalue="")
    e_chk.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 4))
    if not ctx.use_360.get():
        e_chk.state(["disabled"])

    adv_btns = ttk.Frame(adv)
    adv_btns.grid(row=4, column=0, columnspan=3, sticky="w", pady=(2, 2))
    ttk.Button(
        adv_btns,
        text="Compare PS3 vs 360",
        command=lambda: ctx.run_bg("Compare PS3 vs 360", lambda: ctx.get_backend() and ctx.get_backend().action_compare(ctx.cfg_dict())),
    ).pack(side="left")
    ttk.Button(
        adv_btns,
        text="BadAvatar USB Builder...",
        command=lambda: gui_dialogs.launch_badavatar_builder_gui(consoles.oracle_folder(ctx.current_settings()), ctx.push_line),
    ).pack(side="left", padx=(8, 0))

    _add_gpu_mem_section(ctx, adv, row_start=5, console_key="x360", live_label="Run Live on Xbox 360")
    _add_cod3_oracle_section(ctx, adv, row_start=9, console_key="x360", live_label="Run CoD3 on Xbox 360")
    _add_quick_guide(ctx, "Quick Guide: Xbox 360 USB & XeLL Rules", spec.layout_doc)


def _build_ps2_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    usb_path = ctx.fields["ps2_usb"].get().strip()
    _render_page_banner(
        ctx,
        spec,
        static_status=f"FAT32 USB: {usb_path or '(not selected)'}   •   Ethernet-free FreeMCBoot staging",
    )

    c_main = ctx.make_card(ctx.deck_holder, "PlayStation 2 USB Staging (FreeMCBoot)")
    ctx.add_row(c_main, 0, "FAT32 MBR USB Path", ctx.fields["ps2_usb"], browse="dir")

    def _check_ps2_usb() -> None:
        usb = ctx.fields["ps2_usb"].get().strip()
        if not usb:
            ctx.push_line("[WARN] Pick a FAT32 MBR USB folder first.")
            return
        target_dir = Path(usb) / "GARLIC_PS2"
        if not Path(usb).is_dir():
            ctx.push_line(f"[FAIL] PS2 USB path does not exist: {usb}")
            return
        ctx.push_line(f"[OK] PS2 USB root reachable: {usb} (stage folder: {target_dir}, exists={target_dir.is_dir()})")

    ttk.Button(c_main, text="Check PS2 USB Folder", style="Big.TButton", command=_check_ps2_usb).grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(8, 2)
    )

    adv = _make_collapsible(ctx, "Advanced: Optional PS2Net FTP (:21) & Temp Dir", initially_open=False)
    ctx.add_row(adv, 0, "PS2 LAN IP (opt FTP)", ctx.fields["ps2_ip"])
    ctx.add_row(adv, 1, "Alternate Temp Dir (opt)", ctx.fields["ps2_work_dir"], browse="dir")
    adv_btns = ttk.Frame(adv)
    adv_btns.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 2))
    ttk.Button(
        adv_btns,
        text="Deploy .elf / .irx via FTP :21...",
        command=lambda: _deploy_console_file_via_ftp(
            ctx,
            deploy_target="ps2",
            ip_field="ps2_ip",
            title="Pick PS2 .elf / .irx to Deploy via PS2Net FTP :21",
            filetypes=[("PS2 Homebrew / Modules", "*.elf *.irx"), ("All files", "*.*")],
        ),
    ).pack(side="left")
    ttk.Button(
        adv_btns,
        text="Builder Studio...",
        command=lambda: gui_dialogs.launch_console_builder_studio_gui(consoles.oracle_folder(ctx.current_settings()), ctx.push_line),
    ).pack(side="left", padx=(8, 0))

    _add_quick_guide(ctx, "Quick Guide: FreeMCBoot USB & PS2Net", spec.layout_doc)


def _build_og_xbox_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    xb_ip = ctx.fields["og_xbox_ip"].get().strip()
    _render_page_banner(
        ctx,
        spec,
        static_status=f"Original Xbox IP: {xb_ip or '(not set)'}   •   Default FTP login: xbox / xbox (/C/ protected)",
    )

    c_main = ctx.make_card(ctx.deck_holder, "Original Xbox FTP Deploy (UnleashX / XBMC / EvolutionX)")
    ctx.add_row(c_main, 0, "Original Xbox LAN IP", ctx.fields["og_xbox_ip"])
    ttk.Button(
        c_main,
        text="Deploy .xbe / .bin via FTP :21...",
        style="Big.TButton",
        command=lambda: _deploy_console_file_via_ftp(
            ctx,
            deploy_target="xbox",
            ip_field="og_xbox_ip",
            title="Pick Original Xbox .xbe / .bin to Deploy via FTP :21",
            filetypes=[("Original Xbox Executables", "*.xbe *.bin"), ("All files", "*.*")],
            user_field="og_xbox_ftp_user",
            pass_field="og_xbox_ftp_pass",
        ),
    ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 2))

    adv = _make_collapsible(ctx, "Advanced: FTP Credentials, Temp Dir & x87 Math Oracle", initially_open=False)
    ctx.add_row(adv, 0, "FTP User (default: xbox)", ctx.fields["og_xbox_ftp_user"])
    ctx.add_row(adv, 1, "FTP Pass (default: xbox)", ctx.fields["og_xbox_ftp_pass"], secret=True)
    ctx.add_row(adv, 2, "Alternate Temp Dir (opt)", ctx.fields["og_xbox_work_dir"], browse="dir")

    ttk.Separator(adv, orient="horizontal").grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 6))
    ttk.Label(adv, text="x87 / Pentium III / NV2A Math Oracle Check", style="Heading.TLabel").grid(
        row=4, column=0, columnspan=3, sticky="w", pady=(0, 4)
    )
    row_op = ttk.Frame(adv)
    row_op.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(0, 6))
    ttk.Label(row_op, text="Op:").pack(side="left", padx=(0, 4))
    ttk.Combobox(
        row_op,
        textvariable=ctx.fields["og_xbox_op"],
        state="readonly",
        values=("add", "sub", "mul", "div", "fsin", "fcos"),
        width=8,
    ).pack(side="left", padx=(0, 10))
    ttk.Label(row_op, text="a:").pack(side="left", padx=(0, 4))
    ttk.Entry(row_op, textvariable=ctx.fields["og_xbox_a"], width=10).pack(side="left", padx=(0, 10))
    ttk.Label(row_op, text="b:").pack(side="left", padx=(0, 4))
    ttk.Entry(row_op, textvariable=ctx.fields["og_xbox_b"], width=10).pack(side="left", padx=(0, 10))
    ttk.Label(row_op, text="CW:").pack(side="left", padx=(0, 4))
    ttk.Combobox(row_op, textvariable=ctx.fields["og_xbox_cw"], values=("0x027F", "0x007F", "0x0E7F"), width=9).pack(side="left")

    def _run_og_math() -> None:
        op = ctx.fields["og_xbox_op"].get().strip() or "add"
        cw = ctx.fields["og_xbox_cw"].get().strip() or "0x027F"
        try:
            a_val = float(ctx.fields["og_xbox_a"].get().strip() or "0")
            b_val = float(ctx.fields["og_xbox_b"].get().strip() or "0")
            res = og_xbox_oracle.eval_og_xbox_math(op, a_val, b_val, cw_hex=cw)
        except Exception as exc:  # noqa: BLE001
            ctx.push_line(f"[FAIL] Original Xbox math check failed: {exc}")
            return
        ctx.push_line(f"[OK] Original Xbox x87 ({op}, cw={cw}) -> {res['result_hex']} ({res['result_f64']})")
        ctx.push_line(json.dumps(res, indent=2))

    ttk.Button(adv, text="Run x87 Math Check", command=_run_og_math).grid(row=6, column=0, columnspan=3, sticky="w")
    _add_quick_guide(ctx, "Quick Guide: Original Xbox FTP & /C/ Safety", spec.layout_doc)


def _build_pc_page(ctx: Any, spec: ConsolePageSpec) -> None:
    ttk = ctx.ttk
    _render_page_banner(ctx, spec, live_keys=("ps3", "x360"))

    c_main = ctx.make_card(ctx.deck_holder, "Fleet Discovery & Global Build / Temp Work Directory")
    ctx.add_row(c_main, 0, "Global Work / Temp Dir", ctx.fields["global_work_dir"], browse="dir")

    def _check_work_space() -> None:
        raw = ctx.fields["global_work_dir"].get().strip()
        try:
            root_p = build_work.validate_work_dir(raw) if raw else build_work.default_work_root(ctx.current_settings())
        except ValueError as exc:
            ctx.push_line(f"[FAIL] {exc}")
            return
        free_g = build_work.work_dir_free_gib(root_p)
        ctx.push_line(f"[OK] Global build/temp root: {root_p} ({free_g if free_g is not None else '?'} GiB free)")
        for cid in ("ps4", "ps3", "x360", "ps2", "og_xbox"):
            try:
                cp = ctx.resolve_work_dir(cid)
                cf = build_work.work_dir_free_gib(cp)
                ctx.push_line(f"     {cid:8s} -> {cp} ({cf if cf is not None else '?'} GiB free)")
            except ValueError as exc:
                ctx.push_line(f"     {cid:8s} -> [INVALID] {exc}")

    b_row = ttk.Frame(c_main)
    b_row.grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 2))
    ttk.Button(
        b_row,
        text="Find My Consoles on Private LAN",
        style="Big.TButton",
        command=lambda: ctx.run_bg(
            "Find Consoles",
            lambda: ctx.push_line(
                f"[OK] Discovery result: {ctx.get_backend().find_consoles()}"
                if ctx.get_backend()
                else "[WARN] Oracle engine not loaded."
            ),
        ),
    ).pack(side="left")
    ttk.Button(b_row, text="Check Work Dir & Free Space", command=_check_work_space).pack(side="left", padx=(8, 0))

    adv = _make_collapsible(ctx, "Advanced: Temp Cleanup, Offline Tests & PC-to-PC GLK1 Relay", initially_open=False)

    def _clean_all_temp(include_caches: bool) -> None:
        total_files = 0
        total_mib = 0.0
        for cid in ("ps4", "ps3", "x360", "ps2", "og_xbox"):
            try:
                cp = ctx.resolve_work_dir(cid)
            except ValueError:
                continue
            res = build_work.clean_work_dir(cp, include_caches=include_caches)
            total_files += int(res["removed_files"])
            total_mib += float(res["freed_mib"])
        kind = "temp + build caches" if include_caches else "temp files"
        ctx.push_line(f"[OK] Cleaned {kind} across all consoles: {total_files} file(s), {total_mib:.2f} MiB freed.")

    adv_btns = ttk.Frame(adv)
    adv_btns.grid(row=0, column=0, columnspan=3, sticky="w", pady=(2, 6))
    ttk.Button(adv_btns, text="Clean Temp Files", command=lambda: _clean_all_temp(False)).pack(side="left")
    ttk.Button(
        adv_btns,
        text="Clean Temp + Build Caches",
        command=lambda: ctx.messagebox.askyesno(
            "Clean Temp & Build Caches",
            "Delete temporary build files, HF/Zig caches, and staging dirs across all console work directories?",
            parent=ctx.outer,
        )
        and _clean_all_temp(True),
    ).pack(side="left", padx=(8, 0))
    ttk.Button(
        adv_btns,
        text="Offline GPU/Memory Pre-Check",
        command=lambda: ctx.run_bg(
            "Offline GPU/Memory Pre-Check",
            lambda: gpu_mem_oracle_tests.GpuMemSuiteRunner(ctx.current_settings()).run(
                mode="offline", pack="all", log_fn=ctx.push_line
            ),
        ),
    ).pack(side="left", padx=(8, 0))
    ttk.Button(
        adv_btns,
        text="Builder Studio...",
        command=lambda: gui_dialogs.launch_console_builder_studio_gui(consoles.oracle_folder(ctx.current_settings()), ctx.push_line),
    ).pack(side="left", padx=(8, 0))

    ttk.Separator(adv, orient="horizontal").grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 6))
    ttk.Label(
        adv,
        text=(
            "PC-to-PC Encrypted Relay (GLK1 :8083): strictly for PC-to-PC hops. "
            "Consoles (PS4, PS3, Xbox 360, PS2, Original Xbox) never speak GLK1 and are protected from accidental GLK1 port collisions."
        ),
        style="Muted.TLabel",
        justify="left",
        wraplength=680,
    ).grid(row=2, column=0, columnspan=3, sticky="w")

    _add_quick_guide(ctx, "Quick Guide: PC Host & GLK1 Isolation", spec.layout_doc)


PAGE_BUILDERS: dict[str, Callable[[Any, ConsolePageSpec], None]] = {
    "ps4": _build_ps4_page,
    "ps3": _build_ps3_page,
    "x360": _build_x360_page,
    "ps2": _build_ps2_page,
    "og_xbox": _build_og_xbox_page,
    "pc": _build_pc_page,
}


def build_console_page(cid: str, ctx: Any) -> ConsolePageSpec:
    """Render the dedicated console page for `cid` into `ctx.deck_holder` and return its spec."""
    norm = normalize_console_id(cid)
    spec = CONSOLE_PAGE_MAP[norm]
    PAGE_BUILDERS[norm](ctx, spec)
    return spec
