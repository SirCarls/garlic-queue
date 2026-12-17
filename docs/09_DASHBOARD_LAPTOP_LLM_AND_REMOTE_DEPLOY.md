# 09 — v4.0 Operator Dashboard, Laptop/iGPU LLM Setup, Unlimited Conflict-Free Fleet & Remote Ethernet Deploy

## 1. Your Laptop + PS3 + PS4 (`garlic-llm`) Offline Auto-Workflow (Generic & COD3-Ready)
The suite remains **100% generic** (zero hardcoded game paths, secrets, or personal info), while plugging directly into your COD3 static recompilation folder (or any other project) via the **3. Auto-Workflow & Jobs** tab or CLI:
```bash
python3 -I garlic_run.py garlic_suite.ops.offline_workflow --project "/path/to/your/project" --name "MyProject" --preset xbox360_rexglue_ppc
```
How your 3 active machines divide work cleanly offline:
- **Laptop (Local LLM + Suite Dashboard + Host `.zim` Broker):**
  - Run `python3 -I garlic_run.py garlic_suite.llm.local_llm_installer` to inspect RAM, dedicated GPU (NVIDIA/AMD), or **Integrated Graphics (iGPU)** limits safely.
  - **Careful iGPU Protection:** Integrated graphics share DDR4/DDR5 system RAM; the installer automatically caps `-ngl` (`10` on <=8 GB RAM, `24` on >8 GB RAM) and enforces `75C` warm / `82C` cooling pause / `72C` resume across **both** `nvidia-smi` and Linux AMD/Intel `hwmon`/`thermal_zone` sensors (fixing the old `nvidia-smi`-only gap!).
  - Use **4. Connect & Fleet -> Setup Laptop LLM (Pick Path)...** to pick any local/UNC folder via GUI with severe path edge-case validation.
- **PS4 (`garlic-llm` on `:8080`):**
  - Strictly bounded to `<= 4096` tokens with host-mediated Wikipedia & StackOverflow `.zim` clarification (`NEED_WIKI:` / `NEED_SO:` / `NEED_CLARIFY:` -> `<=900`-char `[HOST_FACT]`).
  - The same host clarification broker works for **Laptop LLMs** and any LAN LLM that cannot directly see your `.zim` files!
- **PS3 (`--on ps3`):**
  - Handles 64-bit Cell PPU + non-IEEE Cell SPU FTZ/RTZ/Smax checks live over LAN.
  - Any Xbox 360 32-bit `CR0`/`XER[CA]` carry or VMX128 checks in an `xbox360_rexglue_ppc` workflow are **automatically held and stamped `Not assessed`** until your Xbox 360 is booted — never silently substituted onto PS3!

## 2. Unbounded Fleet, Overhauled Status Symbols & Zero Same-Console Conflicts
- **Unlimited LLMs & Oracles:** No fixed cap on how many servers or consoles you add.
- **Same-Console Multi-Instance Conflict Guard (`fleet_manager.py`):** Adding two PS3s, two PS4s, or two Xbox 360s automatically assigns unique node IDs (`ps4_1`, `ps4_2`), blocks duplicate `(IP, port)` collisions, and assigns isolated local relay ports (`18100+`) and per-node lock slot files (`<node_id>_slot-0.lock`).
- **Overhauled Status Symbols & Online Counters:**
  - `● READY` (green) | `◐ BUSY (1/4 slots)` (cyan) | `▲ WARM (77C)` (amber) | `❄ COOLING` (orange) | `○ OFFLINE (Not assessed)` (grey) | `⬚ PLANNED` (slate) | `◈ USB STAGED` (purple) | `✖ MASTER OFF` (red)
  - Pinned top bar always displays: `● ARMED | LLMs Online: X/Y (Slots M/N) | Oracles Online: A/B` next to the red **✖ EMERGENCY MASTER OFF** button.

## 3. Remote Ethernet Installs Across ALL Ethernet-Capable Consoles (`remote_deploy.py`)
All pushes default to `--dry-run`, reject non-RFC1918 public IPs, verify executable magic + SHA-256, and hard-block flash/NAND/system paths:
| Console | Ethernet Hardware | Default Port & Safe Remote Path | Hard-Blocked Hazards |
| --- | --- | --- | --- |
| **Xbox 360** | Built-in RJ-45 (connect after XeUnshackle/XeLL loads) | FTP `:21` -> `/Hdd1/Homebrew/<App>/default.xex` or `/Usb0/BadUpdatePayload/default.xex` | Root `default.xex` (**E71 hazard!**), `/Flash/`, `updflash.bin`, `updxell.bin` |
| **PS3** | Built-in Gigabit Ethernet | webMAN MOD FTP `:21` -> `/dev_hdd0/packages/` | `/dev_flash/`, `/dev_blind/`, `/dev_rewrite/` |
| **PS4** | Built-in Gigabit Ethernet | GoldHEN FTP `:2121` -> `/data/pkg/` (`:9090` Payloader, `:9020` WebKitty) | `/system/`, `/system_ex/`, `/update/` |
| **PS5** | Built-in Gigabit Ethernet | etaHEN FTP `:2121` -> `/data/homebrew/` (`:9021` ELF Loader) | `/system/`, `/system_ex/`, `/update/` |
| **PS2** | Built-in on Slim; Sony Network Adapter on Phat (USB fallback on GameStar SATA clones) | wLaunchELF PS2Net FTP `:21` -> `/mass/0/GARLIC_PS2/` or `/mc/0/APPS/` | `/rom0/`, `/rom1/` |
| **Original Xbox** | Built-in RJ-45 Ethernet | Rocky5/UnleashX FTP `:21` -> `/E/Apps/<App>/default.xbe` | `/C/`, `/C/xboxdash.xbe` |
| **Wii U** | USB Ethernet (AX88772) / LAN | FTPiiU Everywhere `:21` -> `/wiiu/apps/` | `/fs/vol/storage_slc/`, `storage_mlc/sys/` |
| **Switch** | OLED Dock Ethernet / USB LAN | ftpd `:5000` -> `/switch/` | `/atmosphere/package3`, `/bootloader/` |

## 4. Double-Checked Xbox 360 Bad Update + ABadAvatar v1.3-beta + XeUnshackle v1.03 Rules
1. Confirm Dashboard `2.0.17559.0` and an animated avatar (not grayed out).
2. Disconnect Ethernet & forget Wi-Fi; disable Auto-Off and Auto Sign-In.
3. Format USB as FAT32 directly on the Xbox 360 (never auto-format from PC).
4. Stage `bibarub/Xbox360BadUpdate` (`avatar-v1.3-beta`, fallback `shutterbug2000/ABadAvatar` `vPB1.0`) + `Byrom90/XeUnshackle` (`v1.03`, SHA-256 `dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c`) inside `BadUpdatePayload/default.xex` + `launch.ini`.
5. Use Winchester XeLL on 360 E (Winchester), or `v0.993` `xell-2f.bin` on Xenon–Corona.
6. Stay on the Sign-In screen (do NOT sign into the exploit profile) until 2 LEDs swap -> XeUnshackle runs. Plug Ethernet in only afterward.

## 5. Extended & Private Modules (Strictly Excluded From Public Releases)
Use **7. Modules & Terminal -> Add Private Modules Folder...** (or `--private-dir`) to point to your local mirror of `Private_non-release-scripts/modules`. Private modules load into the GUI/Ask/Workflow locally and are automatically skipped during clean release exports.
