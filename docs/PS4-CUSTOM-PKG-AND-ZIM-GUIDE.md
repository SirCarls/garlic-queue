# PS4 Custom `.pkg` Builder, Mutual-Auth `GLK1` AEAD Transport, Oracle Contention & Universal `.zim` Guide

This guide documents the verified PS4 `.pkg` packaging pipeline, mutually-authenticated end-to-end encrypted local transport (`GLK1` AEAD), current-console + network-oracle contention rules, and universal offline `.zim` lookup logic across `garlic-queue` (and any embedded `garlic-queue` instance inside a game recompilation workspace).

---

## 1. Mutually-Authenticated End-to-End Encrypted LAN Transport (`garlic_queue/lan_auth_transport.py`)

Anything sent between `garlic-queue` nodes, PCs, or custom PS4/helper endpoints is protected by **`GLK1` Mutual-Auth AEAD**—stronger than standard one-way HTTPS and faster on local hardware:

* **Mutual Application Authentication Before Any Payload Is Parsed (`HMAC-SHA256` 3-Way Challenge-Response):**
  * `GLKH` (client `key_id` fingerprint + UTC timestamp + 128-bit random nonce) -> `GLKS` (server 128-bit nonce + `HMAC-SHA256` server proof) -> `GLKC` (`HMAC-SHA256` client proof).
  * Any unauthenticated LAN scanner, port-prober, or spoofed peer is dropped immediately before a single request byte is parsed.
* **End-to-End Authenticated Encryption (`BLAKE2b-512` CTR + `HMAC-SHA256` Encrypt-then-MAC):**
  * Derives directional session keys via `HKDF-SHA256` and authenticates `(magic || version || flags || monotonic_seq_u64 || ciphertext)` on every frame—preventing passive LAN sniffing, tampering, or replay attacks without X.509 certificate sprawl.
  * Derived key buffers are zero-wiped (`zero_bytearray()`) immediately on session close.
* **Streaming Sealed `.gpkg` Bundles (`seal_pkg_bundle` / `unseal_pkg_bundle`, `GLKPKG01`):**
  * Encrypts and authenticates `.pkg` builds in 1 MiB streaming chunks (< 16 MB RAM even for 12.1 GB packages) so `.pkg` artifacts cannot be read or modified without your application key.
* **Authenticated PS4 `:8082` / `:8083` Helper (`garlic_queue/ps4_helper_8082.py`):**
  * Automatically enforces `X-Garlic-Auth` (`HMAC-SHA256` over key-id, timestamp, nonce, method, path, and body SHA-256) whenever bound to a non-loopback LAN IP, plus full `GLK1` binary AEAD support on `:8083`.
* **GoldHEN FTP (`:2121`) Hygiene (`deliver_pkg_via_ftp` & `cleanup_remote_pkg_via_ftp`):**
  * GoldHEN's stock FTP daemon speaks unencrypted TCP on your local LAN: `deliver_pkg_via_ftp()` enforces RFC 1918 / loopback hosts, `\x7fCNT` magic, `/data/pkg/` paths, and post-upload `ftp.size()` verification, and provides `cleanup_remote_pkg_via_ftp()` to delete `/data/pkg/*.pkg` immediately after installation.

---

## 2. PS4 Custom `.pkg` Builder (`garlic_queue/ps4_pkg_builder.py` & `ps4_pkg_creator_gui.py`)

* **Supported PS4 Firmwares:** `9.00`, `9.04`, `11.00`, `11.52`, **`12.00`** (Vue-After-Free `CUSA00960` + GoldHEN `payload.bin`), `12.02`, `12.50`, `13.50`, `13.52`, `14.00`, and `14.02`. Always block Sony update servers (`62.210.38.117` / `0.0.0.0`) and never update past `14.02`.
* **Real Binary `PARAM.SFO` (`\x00PSF` v1.1):** `build_binary_param_sfo()` and `parse_binary_param_sfo()` generate and validate real binary Orbis `sce_sys/param.sfo` files automatically (`CATEGORY=gd`, `FORMAT=obs`, sorted keys) so `OrbisPkgTool`, `orbis-pub-cmd`, and `orbis-pub-gen` accept staged builds directly.
* **Non-Overwrite Title ID Protection:** Blocks all 6 upstream stock Garlic-LLM / GarlicDiffusion IDs (`PSAI00001`, `PSAI00002`, `PSAI00003`, `PSAI00009`, `PSAI00027`, `PSAI00029`) plus legacy placeholders. Safe built-in presets:
  * **`custom_garlic_llm` (`GRLCCST01`):** Isolated Custom Multi-Model Garlic-LLM Fork (`/data/garlic_custom/`, `/data/pkg/Garlic-LLM-Custom.pkg`).
  * **`standalone_helper` (`GRLCHLP01`):** Standalone PS4 utility app (`:8082` / `GLK1 :8083`).
  * **`standalone_oracle` (`GRLO00001`):** Standalone AMD Jaguar `x86_64` hardware oracle (`:8082` / `GLK1 :8083`).

---

## 3. Current Console & Network Oracle Contention Rules

* **Single Foreground App on PS4 (Orbis OS):** Running a standalone `:8082` app (`GRLO00001` / `GRLCHLP01`) closes or suspends Garlic-LLM (`:8080`). Inside `GRLCCST01`, whenever `:8080/health` reports `busy: true` or `waiting > 0`, both package pushes and `:8082` helper checks yield cleanly (`"Not assessed"`).
* **Strict Silicon Isolation Across Network Oracles:** `assess_ps4_and_network_oracles()` probes PS4 (`:8080`, `/garlic/memory`, `:8082`) and network oracles (`ps3`, `x360`, `pc_x86`, `ps2`) over RFC 1918 LAN only (no proxy, no HTTP redirects). PS4 (`x86_64`) **never** substitutes for `--on x360` (32-bit PPC CR0/XER[CA] carry & VMX128), `--on ps3` (64-bit Cell PPU & non-IEEE Cell SPU), or `ps2` (MIPS R5900 EE/VU/IOP). Offline or busy targets are always stamped `"Not assessed"`.
* **100% Raw-Math Passthrough:** Direct `ORACLE_EXEC` jobs omitting `rigor`, `keep`, and `avoid` remain completely untouched.

---

## 4. Universal Offline `.zim` Lookup Logic Across Every Tier (`garlic_queue/wiki.py` & `universal_zim_router_mod.py`)

| Target Tier | Policy & Key Safeguards |
|---|---|
| **Local PC / Laptop LLM** (LM Studio, Ollama, llama.cpp, vLLM) | Multi-archive `MultiZimWiki` (`wiki_zim` + `wiki_dirs`), up to 2,400 chars/excerpt, 3 rounds, ZIM v5 (`A/`) & v6 (`C/`) namespaces, newest `YYYY-MM` date strictly beats undated/unknown files. |
| **Stock PS4 Garlic-LLM v1.22** (`PSAI00001/02/27`) | Strictly host-mediated (`ask_ps4_with_wiki`); **append-only** messages preserve PS4 KV-cache prefix (avoiding 8–23 min re-prefills); `enable_thinking=false` on lookup turns; blank `model` avoids 60–90 s dual-PKG reload; zero `tools`/`functions` and zero `.zim` paths sent to PS4. |
| **Custom PS4 Garlic-LLM Fork** (`GRLCCST01`) | Same append-only KV-cache & zero-leak protections plus `/garlic/memory`-aware budget tightening (drops excerpt cap from 900 to 550 chars if `< 16 MiB` flex RAM is free). Standalone TV-only ZIM cluster reads stay capped `<= 4 MiB` and disable automatically when `:8080` API mode is active. |
| **SMB / UNC / Split-ZIM Edge Cases** | Bounded 3-second thread timeout on SMB/UNC/GVFS probes so a sleeping NAS never freezes the GUI or queue; split `.zimaa/.zimab` support; `(path, size, mtime_ns, title)` cache invalidation; `scrub_zim_paths()` strips all local/UNC `.zim` paths before any text reaches a model. |

---

## 5. Local Verification Commands

```bash
python3 -W error -m py_compile garlic_queue/lan_auth_transport.py garlic_queue/ps4_pkg_builder.py garlic_queue/ps4_pkg_creator_gui.py garlic_queue/ps4_helper_8082.py garlic_queue/consoles_tab.py tests/test_lan_auth_and_ps4_security.py
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_lan_auth_and_ps4_security.py" -v
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```
