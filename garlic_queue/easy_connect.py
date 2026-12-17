"""5-Year-Old-Easy Key Setup, Universal Client Connector & Encrypted PS3/PS4/PS5/XEX/ELF Builder.

Pure Python standard library — zero external dependencies.

1. **1-Click Secret Key Setup (`EasyKeyManager`):**
   Generates human-typable secret passphrases (`garlic-wolf-7429-a9f3`) or saves any key you
   paste outside the repo (`chmod 600`, `O_NOFOLLOW`), displaying only your 12-hex `key_id` badge.
2. **Easy Connection Guides (`EasyClientConnector`):**
   Plain-English 3-step guides & auto-config generators for **Consoles** (PS4, PS3, Xbox 360,
   PS5, PS2, Original Xbox), **Local LLMs** (Ollama, LM Studio, llama.cpp, vLLM, PS4 `:8080`,
   and `glk1://` encrypted PC-to-PC links), **Cloud APIs**, and **AI Agents (MCP)**.
3. **All-Console PKG / XEX / ELF / XBE Creator + Encrypted Delivery (`UniversalArtifactDeliverer`):**
   - **PS3 `.pkg`:** Generates real binary `\x00PSF` `PARAM.SFO` (`CATEGORY=HG`, `PS3_SYSTEM_VER`),
     validates `.pkg` (`\x7fCNT`) / `EBOOT.BIN` (`\x7fELF`), seals into `GLKPKG01`, and delivers over `GLK1` AEAD.
   - **PS4 `.pkg`:** Delegates to `ps4_pkg_builder` (`GRLCCST01`, real binary `\x00PSF` `param.sfo` + `.gp4`,
     blocks all 6 stock `PSAI*` Title IDs, `GLK1` AEAD `:8083` or 1-stream GoldHEN FTP `:2121`).
   - **PS5 `.pkg` / `.elf`:** Generates PS5 `param.json` (`titleId`, `contentId`), validates `\x7fELF` / `\x7fCNT`,
     seals into `GLKPKG01`, and streams over `GLK1` AEAD (`:8084`).
   - **Xbox 360 `.xex` / `xenon.elf`:** Validates `XEX2` / `ELF32-BE` magic, enforces root USB safety
     (blocks `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, root `default.xex`),
     seals into `GLKPKG01`, and streams over `GLK1` AEAD (`:8083`).
   - **PS2 `.elf` / `.irx` & Original Xbox `.xbe`:** Validates ELF32-LE / `XBEH` headers, seals into
     `GLKPKG01`, and delivers over `GLK1` AEAD (`:8085` / `:8086`).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import secrets
import sys
from typing import Any

from . import lan_auth_transport

_EASY_WORDS_A = (
    "garlic", "rocket", "falcon", "cobalt", "amber", "granite", "summit", "harbor",
    "cedar", "quartz", "copper", "nebula", "beacon", "compass", "lantern", "anvil",
)
_EASY_WORDS_B = (
    "wolf", "tiger", "eagle", "otter", "lynx", "bear", "raven", "badger",
    "comet", "orbit", "prism", "spark", "shield", "bridge", "anchor", "atlas",
)


def default_keys_dir() -> Path:
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "garlic-queue" / "keys"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return (Path(xdg) if xdg else (Path.home() / ".config")) / "garlic-queue" / "keys"


class EasyKeyManager:
    """5-year-old-easy secret key generator, saver (`chmod 600`), and `key_id` verifier."""

    @staticmethod
    def generate_easy_key() -> str:
        w1 = secrets.choice(_EASY_WORDS_A)
        w2 = secrets.choice(_EASY_WORDS_B)
        num = f"{secrets.randbelow(9000) + 1000}"
        tail = secrets.token_hex(3)
        return f"{w1}-{w2}-{num}-{tail}"

    @classmethod
    def save_easy_key(
        cls,
        key_text: str | None = None,
        *,
        profile: str = "main",
        keys_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        clean_profile = "".join(c for c in str(profile or "main").strip().lower() if c.isalnum() or c in "-_") or "main"
        raw_key = (key_text or "").strip() or cls.generate_easy_key()
        if len(raw_key) < 8 or any(ch.isspace() for ch in raw_key):
            raise ValueError("Secret key must be at least 8 characters with no spaces (or leave blank to auto-make one!).")

        folder = Path(keys_dir).expanduser().resolve() if keys_dir else default_keys_dir()
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(folder, 0o700)

        target = folder / f"{clean_profile}.key"
        tmp = folder / f".{clean_profile}.{os.getpid()}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(tmp, flags, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(raw_key + "\n")
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if os.name == "posix":
            os.chmod(target, 0o600)

        kid = lan_auth_transport.key_fingerprint(raw_key.encode("utf-8"))
        return {
            "ok": True,
            "profile": clean_profile,
            "key_id": kid,
            "key_file": str(target),
            "auto_generated": not bool((key_text or "").strip()),
            "easy_tip": (
                f"Saved! Your Key Badge ID is [{kid}]. Put this same secret key on your other PC or console "
                "once, and all GLK1 encrypted links will unlock automatically."
            ),
        }

    @classmethod
    def check_key_status(cls, *, profile: str = "main", keys_dir: Path | str | None = None) -> dict[str, Any]:
        if keys_dir:
            kp = Path(keys_dir).expanduser().resolve() / f"{profile}.key"
            if kp.is_file() and not kp.is_symlink():
                txt = kp.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                if len(txt) >= 8:
                    return {
                        "configured": True,
                        "source": str(kp),
                        "key_id": lan_auth_transport.key_fingerprint(txt.encode("utf-8")),
                    }
        try:
            sec = lan_auth_transport.resolve_app_secret(key_server_name=profile)
            return {
                "configured": True,
                "source": "environment_or_user_keys_folder",
                "key_id": lan_auth_transport.key_fingerprint(sec),
            }
        except ValueError as exc:
            return {
                "configured": False,
                "source": "none",
                "key_id": "",
                "how_to_fix": str(exc),
            }


@dataclass(frozen=True)
class ClientConnectionGuide:
    client_id: str
    category: str
    display_name: str
    default_endpoint: str
    encryption_mode: str
    three_easy_steps: tuple[str, ...]
    quick_command: str
    silicon_or_safety_note: str


class EasyClientConnector:
    """Unified catalog & config generator for Consoles, Local LLMs, Cloud APIs, and AI Agents."""

    CATALOG: dict[str, ClientConnectionGuide] = {
        "ps4": ClientConnectionGuide(
            client_id="ps4",
            category="console",
            display_name="PlayStation 4 (Garlic-LLM :8080 & Encrypted GLK1 :8083 / Helper :8082)",
            default_endpoint="http://<PS4_IP>:8080/v1 | glk1://<PS4_IP>:8083",
            encryption_mode="GLK1 Mutual-Auth AEAD (:8083) + HMAC-SHA256 signed :8082 helper",
            three_easy_steps=(
                "1. Turn on GoldHEN on PS4 (FW 9.00-14.02, incl. 12.00 Vue-After-Free) and open Garlic-LLM (press L3 for LAN API).",
                "2. In garlic-queue, click 'Find my AI' (or type your PS4 IP like 192.168.1.20:8080 and click Connect).",
                "3. For custom .pkg builds (GRLCCST01), open Consoles -> PlayStation 4 -> 'Build Custom Garlic-LLM .pkg & Deliver'.",
            ),
            quick_command="bash garlic-queue.sh connect 192.168.1.20:8080",
            silicon_or_safety_note="PS4 is x86_64 Jaguar; never substitutes for Xbox 360 (--on x360) or PS3 (--on ps3).",
        ),
        "ps3": ClientConnectionGuide(
            client_id="ps3",
            category="console",
            display_name="PlayStation 3 (Cell PPU / SPU / RSX Hardware Oracle & .pkg Creator)",
            default_endpoint="http://<PS3_IP>:8080 | glk1://<HOST_IP>:8083 | webMAN FTP :21",
            encryption_mode="Private RFC 1918 LAN + Built-in PS3_API_KEY + GLK1/GLKPKG01 encrypted .pkg staging",
            three_easy_steps=(
                "1. On PS3 (HEN/CFW + webMAN MOD), open PS3 Math Oracle (or click 'Make PS3 App & Install via webMAN').",
                "2. Enter your PS3's home IP (e.g. 192.168.1.50) in Consoles -> PlayStation 3 and click Save Settings.",
                "3. Test anytime with: bash garlic-queue.sh oracle --on ps3 exec --op fadds --operands fa=1.5,fb=2.5",
            ),
            quick_command="bash garlic-queue.sh oracle status",
            silicon_or_safety_note="PS3 runs 64-bit PPU + non-IEEE Cell SPU (FTZ, no NaN/Inf). Use --on x360 for 32-bit PPC carry/CR0.",
        ),
        "x360": ClientConnectionGuide(
            client_id="x360",
            category="console",
            display_name="Xbox 360 (32-bit PPC CR0/Carry & VMX128 Hardware Oracle & .xex Creator)",
            default_endpoint="http://<X360_IP>:8080 | glk1://<HOST_IP>:8083 | FAT32 USB xenon.elf",
            encryption_mode="Private RFC 1918 LAN + Built-in X360_API_KEY + GLK1/GLKPKG01 encrypted .xex staging",
            three_easy_steps=(
                "1. Plug in a FAT32 USB stick and click Consoles -> Xbox 360 -> 'Build 360 Oracle & Copy to USB'.",
                "2. On Xbox 360 (Dashboard 17559), run Bad Update -> XeLL Launch so xenon.elf boots and displays its IP.",
                "3. Type that IP in Consoles -> Xbox 360 and run checks with --on x360.",
            ),
            quick_command="bash garlic-queue.sh oracle --on x360 exec --op addc --operands ra=0xffffffff,rb=1",
            silicon_or_safety_note="Never put updflash.bin, updxell.bin, kboot.conf, xenon.z, or stray default.xex at USB root.",
        ),
        "ps5": ClientConnectionGuide(
            client_id="ps5",
            category="console",
            display_name="PlayStation 5 (Zen 2 .pkg / .elf Creator & AnyPS5)",
            default_endpoint="glk1://<PS5_IP>:8084 (Encrypted) | etaHEN elfldr :9021 / FTP :1337",
            encryption_mode="GLK1 Mutual-Auth AEAD + GLKPKG01 sealed bundles + Private LAN etaHEN loader",
            three_easy_steps=(
                "1. Enable etaHEN on PS5 so elfldr (:9021) or FTP (:1337) is active on your private LAN.",
                "2. Stage & encrypt your PS5 .pkg / .elf with UniversalArtifactDeliverer (`--target ps5`).",
                "3. Deliver over GLK1 AEAD (:8084) or private LAN loader.",
            ),
            quick_command="python3 -m garlic_queue.easy_connect build --target ps5 --stage-dir ./stage_ps5",
            silicon_or_safety_note="PS5 is AMD Zen 2 x86-64 (AVX2/FMA3); keep separate from PS4 Jaguar (AVX1-only).",
        ),
        "ps2": ClientConnectionGuide(
            client_id="ps2",
            category="console",
            display_name="PlayStation 2 (FreeMCBoot FAT32 MBR USB & .elf / .irx Stage)",
            default_endpoint="USB mass0:/GARLIC_PS2/QUEUE_CHECK.ELF | glk1://<HOST_IP>:8085",
            encryption_mode="GLKPKG01 Encrypted PC-to-PC staging -> FAT32 MBR USB",
            three_easy_steps=(
                "1. Format a USB stick as FAT32 with an MBR partition table.",
                "2. Stage QUEUE_CHECK.ELF + queue_batch.tsv into mass0:/GARLIC_PS2/.",
                "3. Boot PS2 with FreeMCBoot -> launch QUEUE_CHECK.ELF -> read back queue_results.txt.",
            ),
            quick_command="python3 -m garlic_queue.easy_connect build --target ps2 --stage-dir ./stage_ps2",
            silicon_or_safety_note="Physical PS2 required for true MIPS R5900 + VU0/VU1 +/-FLT_MAX clamping.",
        ),
        "xbox": ClientConnectionGuide(
            client_id="xbox",
            category="console",
            display_name="Original Xbox (Pentium III x86-32 + 80-bit x87 + .xbe Creator)",
            default_endpoint="glk1://<XBOX_IP>:8086 | Private LAN FTP :21 (E:\\Apps\\GarlicOracle\\)",
            encryption_mode="GLK1 Mutual-Auth AEAD + GLKPKG01 sealed bundles",
            three_easy_steps=(
                "1. Build default.xbe using nxdk (or lift with xboxrecomp).",
                "2. Stage & seal via UniversalArtifactDeliverer (`--target xbox`).",
                "3. Deliver over GLK1 AEAD or private LAN to E:\\Apps\\GarlicOracle\\.",
            ),
            quick_command="python3 -m garlic_queue.easy_connect build --target xbox --stage-dir ./stage_xbox",
            silicon_or_safety_note="Original Xbox is x86 Pentium III (80-bit x87), NOT PowerPC Xbox 360.",
        ),
        "local_llm": ClientConnectionGuide(
            client_id="local_llm",
            category="local_llm",
            display_name="Local PC / Laptop LLM (Ollama, LM Studio, llama.cpp, vLLM, or glk1:// PC)",
            default_endpoint="http://127.0.0.1:1234/v1 | http://127.0.0.1:11434/v1 | glk1://<2ND_PC_IP>:8083",
            encryption_mode="Loopback zero-proxy + GLK1 Mutual-Auth AEAD (glk1://) across LAN PCs",
            three_easy_steps=(
                "1. Open LM Studio, Ollama, or llama-server on your PC and start its local server.",
                "2. Click 'Find my AI' in garlic-queue (or add `base_url = \"glk1://<2ND_PC_IP>:8083\"` for encrypted PC-to-PC chat).",
                "3. Click 'Make #1' / 'Move up' to pick which PC or console answers first.",
            ),
            quick_command="bash garlic-queue.sh connect",
            silicon_or_safety_note="System HTTP_PROXY variables are bypassed automatically for localhost & private LAN IPs.",
        ),
        "cloud_api": ClientConnectionGuide(
            client_id="cloud_api",
            category="api",
            display_name="Optional Cloud API (OpenAI-Compatible / NVIDIA NIM Opt-In)",
            default_endpoint="https://integrate.api.nvidia.com/v1 (Opt-in HTTPS)",
            encryption_mode="HTTPS TLS + Private chmod 600 key storage outside repo (Off by default)",
            three_easy_steps=(
                "1. Save your API key privately with: bash garlic-queue.sh key --server cloud",
                "2. Add [servers.cloud] in settings.toml BELOW your local PC & PS4 servers so cloud is only used as fallback.",
                "3. Verify anytime with: bash garlic-queue.sh doctor",
            ),
            quick_command="bash garlic-queue.sh key --server cloud",
            silicon_or_safety_note="Disabled by default so local/offline work never sends data off your LAN unexpectedly.",
        ),
        "ai_agent": ClientConnectionGuide(
            client_id="ai_agent",
            category="agent",
            display_name="AI Agents (Claude Code, Cline, Cursor, Claude Desktop, LM Studio)",
            default_endpoint="stdio MCP (`python3 -m garlic_queue mcp`)",
            encryption_mode="Local stdio process + GLK1 AEAD / HMAC-signed LAN calls + workflow chaining (`depends_on`)",
            three_easy_steps=(
                "1. Copy the MCP JSON config generated by `python3 -m garlic_queue.easy_connect agent-config`.",
                "2. Paste it into your agent's MCP settings (Claude Code, Cline, Cursor, or Claude Desktop).",
                "3. Chain multi-step workflows via `add_question` / `add_review` (`rigor`, `target`, `depends_on`, `context_from`).",
            ),
            quick_command="python3 -m garlic_queue.easy_connect agent-config",
            silicon_or_safety_note="Agents share your queue safely via slot locks without clobbering active jobs.",
        ),
    }

    @classmethod
    def get_guide(cls, client_id: str) -> dict[str, Any]:
        key = str(client_id or "").strip().lower()
        if key in ("", "all", "list"):
            return {
                "count": len(cls.CATALOG),
                "clients": sorted(cls.CATALOG),
                "guides": {k: asdict(v) for k, v in cls.CATALOG.items()},
            }
        if key not in cls.CATALOG:
            raise ValueError(f"Unknown client {client_id!r}; valid={sorted(cls.CATALOG)}")
        return asdict(cls.CATALOG[key])

    @staticmethod
    def mcp_agent_config(repo_dir: Path | str | None = None) -> dict[str, Any]:
        root = Path(repo_dir).expanduser().resolve() if repo_dir else Path(__file__).resolve().parent.parent
        return {
            "mcpServers": {
                "garlic-queue": {
                    "command": sys.executable,
                    "args": ["-m", "garlic_queue", "mcp"],
                    "cwd": str(root),
                    "env": {
                        "GARLIC_QUEUE_HOME": str(root),
                    },
                }
            }
        }


class UniversalArtifactDeliverer:
    """Unified PS3/PS4/PS5 `.pkg` & Xbox 360/PS2/Xbox `.xex`/`.elf`/`.xbe` creator, sealer & GLK1 sender."""

    TARGET_SPECS: dict[str, dict[str, Any]] = {
        "ps3": {
            "artifact_ext": ".pkg",
            "default_filename": "ps3-math-node.pkg",
            "default_glk1_port": 8083,
            "console_ftp_port": 21,
            "console_remote_dir": "/dev_hdd0/packages/",
            "expected_magics": (b"\x7fCNT", b"\x7fELF", b"SCE\x00"),
            "notes": "PS3HEN + webMAN MOD: generates binary \\x00PSF PARAM.SFO, seals into GLKPKG01, or streams over GLK1 AEAD.",
        },
        "ps4": {
            "artifact_ext": ".pkg",
            "default_filename": "Garlic-LLM-Custom.pkg",
            "default_glk1_port": 8083,
            "console_ftp_port": 2121,
            "console_remote_dir": "/data/pkg/",
            "expected_magics": (b"\x7fCNT",),
            "notes": "PS4 GoldHEN (FW 9.00-14.02): writes real binary \\x00PSF param.sfo + .gp4 (Title ID GRLCCST01).",
        },
        "ps5": {
            "artifact_ext": ".pkg",
            "default_filename": "ps5_oracle.elf",
            "default_glk1_port": 8084,
            "console_ftp_port": 1337,
            "console_remote_dir": "/data/pkg/",
            "expected_magics": (b"\x7fELF", b"\x7fCNT"),
            "notes": "PS5 etaHEN elfldr (:9021) / FTP (:1337): writes param.json, seals into GLKPKG01, or streams over GLK1 AEAD.",
        },
        "x360": {
            "artifact_ext": ".xex",
            "default_filename": "xenon.elf",
            "default_glk1_port": 8083,
            "console_ftp_port": 21,
            "console_remote_dir": "/Hdd1/Apps/GarlicOracle/",
            "expected_magics": (b"XEX2", b"XEX1", b"\x7fELF"),
            "notes": "Xbox 360 XeLL / Bad Update: blocks updflash.bin/updxell.bin/kboot.conf/xenon.z/vmlinux & root default.xex.",
        },
        "xbox": {
            "artifact_ext": ".xbe",
            "default_filename": "default.xbe",
            "default_glk1_port": 8086,
            "console_ftp_port": 21,
            "console_remote_dir": "/E/Apps/GarlicOracle/",
            "expected_magics": (b"XBEH",),
            "notes": "Original Xbox (nxdk / xboxrecomp): Pentium III x86-32 + 80-bit x87.",
        },
        "ps2": {
            "artifact_ext": ".elf",
            "default_filename": "QUEUE_CHECK.ELF",
            "default_glk1_port": 8085,
            "console_ftp_port": 21,
            "console_remote_dir": "/mass0:/GARLIC_PS2/",
            "expected_magics": (b"\x7fELF",),
            "notes": "PS2 FreeMCBoot FAT32 MBR USB (mass0:/GARLIC_PS2/): MIPS R5900 EE + IOP .IRX.",
        },
    }

    @classmethod
    def stage_seal_and_deliver(
        cls,
        *,
        target: str,
        stage_dir: Path | str,
        artifact_file: Path | str | None = None,
        host: str = "",
        port: int | None = None,
        explicit_key: str | bytes | None = None,
        seal_bundle: bool = True,
        transmit_glk1: bool = False,
        title_id: str = "GRLCCST01",
        app_title: str = "Garlic Queue Console Node",
    ) -> dict[str, Any]:
        """Stage a PS3/PS4/PS5 `.pkg` or X360/PS2/Xbox `.xex`/`.elf`/`.xbe`, seal with `GLKPKG01`, and send via `GLK1`."""
        tkey = str(target or "").strip().lower()
        if tkey not in cls.TARGET_SPECS:
            raise ValueError(f"Unknown target {target!r}; valid={sorted(cls.TARGET_SPECS)}")
        spec = cls.TARGET_SPECS[tkey]

        sdir = Path(stage_dir).expanduser().resolve()
        sdir.mkdir(parents=True, exist_ok=True)

        ps4_stage_info: dict[str, Any] | None = None
        extra_metadata_files: list[str] = []

        if tkey == "ps4":
            from . import ps4_pkg_builder
            ps4_stage_info = ps4_pkg_builder.stage_custom_pkg(
                sdir,
                title_id=title_id,
                app_title=app_title,
                generate_binary_sfo=True,
                require_binary_sfo=True,
            )
        elif tkey == "ps3":
            from . import ps4_pkg_builder
            ps3_dir = sdir / f"ps3_pkg_{title_id.lower()}"
            (ps3_dir / "USRDIR").mkdir(parents=True, exist_ok=True)
            sfo = ps3_dir / "PARAM.SFO"
            sfo.write_bytes(
                ps4_pkg_builder.build_binary_param_sfo(
                    title_id, app_title, category="HG", system_ver=0x04930000
                )
            )
            extra_metadata_files.append(str(sfo))
        elif tkey == "ps5":
            ps5_dir = sdir / f"ps5_pkg_{title_id.lower()}" / "sce_sys"
            ps5_dir.mkdir(parents=True, exist_ok=True)
            pjson = ps5_dir / "param.json"
            pjson.write_text(
                json.dumps(
                    {
                        "titleId": title_id,
                        "contentId": f"IV0000-{title_id}_00-GARLICPS5NODE001",
                        "applicationCategoryType": 0,
                        "localizedParameters": {"defaultLanguage": "en-US", "en-US": {"titleName": app_title}},
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            extra_metadata_files.append(str(pjson))

        manifest = {
            "schema": 2,
            "target": tkey,
            "title_id": title_id,
            "app_title": app_title,
            "artifact_ext": spec["artifact_ext"],
            "default_filename": spec["default_filename"],
            "console_remote_dir": spec["console_remote_dir"],
            "metadata_files": extra_metadata_files,
            "notes": spec["notes"],
        }
        manifest_path = sdir / f"{tkey}_build_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        sealed_res: dict[str, Any] | None = None
        glk1_res: dict[str, Any] | None = None

        if artifact_file:
            art_path = Path(artifact_file).expanduser().resolve()
            if art_path.is_symlink() or not art_path.is_file():
                raise FileNotFoundError(f"Artifact file not found: {art_path}")
            with art_path.open("rb") as _fh:
                head = _fh.read(16)
            if not any(head.startswith(m) for m in spec["expected_magics"]):
                raise ValueError(
                    f"{art_path.name} header {head[:4]!r} does not match expected {tkey.upper()} magics {spec['expected_magics']!r}."
                )
            secret = lan_auth_transport.resolve_app_secret(explicit_key)
            if seal_bundle:
                gpkg_out = sdir / (art_path.name + ".gpkg")
                sealed_res = lan_auth_transport.seal_pkg_bundle(
                    art_path,
                    gpkg_out,
                    secret=secret,
                    metadata={"target": tkey, "title_id": title_id},
                )
                sealed_res["key_id"] = lan_auth_transport.key_fingerprint(secret)

            if transmit_glk1:
                if not host:
                    raise ValueError("transmit_glk1=True requires a private LAN or loopback host IP.")
                dest_port = int(port or spec["default_glk1_port"])
                cli = lan_auth_transport.AuthenticatedLanClient(host=host, port=dest_port, secret=secret)
                glk1_res = cli.upload_artifact_encrypted(art_path)

        return {
            "ok": True,
            "target": tkey,
            "stage_dir": str(sdir),
            "manifest_path": str(manifest_path),
            "metadata_files": extra_metadata_files,
            "ps4_stage": ps4_stage_info,
            "sealed_bundle": sealed_res,
            "glk1_transfer": glk1_res,
            "notes": spec["notes"],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="5-Year-Old-Easy Key Setup, Client Connector & Encrypted Builder.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    k_p = sub.add_parser("key", help="Auto-generate or save an easy secret key (chmod 600)")
    k_p.add_argument("--value", default="", help="Leave blank to auto-generate an easy key")
    k_p.add_argument("--profile", default="main")

    c_p = sub.add_parser("connect-guide", help="Show 3-step connection guide for consoles, LLMs, APIs, or agents")
    c_p.add_argument("--client", default="all")

    a_p = sub.add_parser("agent-config", help="Print ready-to-paste MCP JSON config for AI agents")
    a_p.add_argument("--repo-dir", default=None)

    b_p = sub.add_parser("build", help="Stage, seal (.gpkg AEAD), and optionally GLK1-send PS3/PS4/PS5/X360/Xbox/PS2 artifact")
    b_p.add_argument("--target", required=True, choices=sorted(UniversalArtifactDeliverer.TARGET_SPECS))
    b_p.add_argument("--stage-dir", required=True)
    b_p.add_argument("--artifact", default="")
    b_p.add_argument("--host", default="")
    b_p.add_argument("--port", type=int, default=0)
    b_p.add_argument("--send-glk1", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "key":
        print(json.dumps(EasyKeyManager.save_easy_key(args.value or None, profile=args.profile), indent=2))
        return 0
    if args.cmd == "connect-guide":
        print(json.dumps(EasyClientConnector.get_guide(args.client), indent=2))
        return 0
    if args.cmd == "agent-config":
        print(json.dumps(EasyClientConnector.mcp_agent_config(args.repo_dir), indent=2))
        return 0
    res = UniversalArtifactDeliverer.stage_seal_and_deliver(
        target=args.target,
        stage_dir=args.stage_dir,
        artifact_file=args.artifact or None,
        host=args.host,
        port=args.port or None,
        transmit_glk1=args.send_glk1,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
