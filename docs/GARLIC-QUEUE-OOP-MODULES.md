# garlic-queue Built-In & Portable Drop-In OOP Modules

Self-contained, pure-Python-stdlib OOP modules built to match `garlic_queue/modules.py` (`NAME`, `ABOUT`, `helper(settings)`, `TOOLS`, `call(name, args)`, `check(settings)`) so `garlic-queue` auto-discovers them immediately from `garlic_queue/builtin_modules/` or your portable `modules/` folder—with zero external dependencies, zero personal/project paths, and 100% passthrough preservation for raw-math queues (`ORACLE_EXEC` without `rigor`/`keep`/`avoid`).

---

## 1. Core OOP Decompilation & Fleet Modules (`garlic_queue/builtin_modules/`)

| File | Module Name | Ask-Loop Word | MCP Tools | OOP Core Classes |
| :--- | :--- | :--- | :--- | :--- |
| `golden_corpus.py` | Golden Corpus | `CORPUS` | `corpus_query`, `corpus_diff` | `GoldenVector`, `CorpusDiffResult`, `GoldenCorpusStore` |
| `symbol_slicer.py` | Symbol Slicer | `SYMSLICE` | `symbol_slice`, `symbol_export_rexglue` | `SymbolEntry`, `ContextSlice`, `SymbolSlicerEngine` |
| `shader_auditor.py` | Shader Auditor | `SHADERAUDIT` | `shader_audit` | `BaseShaderAuditor` (ABC), `XenosR500Auditor`, `RsxNv40Auditor`, `Nv2aCombinerAuditor`, `Ps2Vu1Auditor`, `ShaderAuditEngine` |
| `diff_harness.py` | Diff Harness | `DIFFGUARD` | `diff_vectors`, `diff_cpp_guard` | `DifferentialCase`, `CornerCaseGenerator`, `InputMinimizer`, `LiftedCppDiffGuard` |
| `console_expand.py` | Console Expand | `CONEXPAND` | `console_micro_seq`, `console_spu_precheck`, `console_tex_layout` | `PpcMicroSequenceModel`, `CellSpuFloatModel`, `TextureLayoutModel` |
| `asset_inspector.py` | Asset Inspector | `ASSETINFO` | `inspect_console_asset` | `BaseAssetParser` (ABC), `XwbWaveBankParser`, `VagAudioParser`, `ConsoleExeHeaderParser`, `ZlibStreamParser`, `ConsoleAssetInspector` |
| `device_fleet_setup.py` | Device Fleet Setup | `FLEETSETUP` | `fleet_device_preset`, `generate_recomp_json` | `DeviceFleetCatalog` (updated with PS4 FW 12.00 Vue-After-Free, `GRLCCST01` Custom Fork, host-mediated `.zim`, `xboxrecomp`, `PS4Recomp`, `room` capping, dual killswitch) |
| `console_app_builder.py` | Console App Builder | `APPBUILD` | `console_app_recipe`, `console_deploy_plan` | `SafeConsoleDeployer` (10-console safe builder/FTP planner updated with `GRLCCST01`, `ShadPs4Plus-PkgExtractor` v1.1+, `PS4Recomp`, `xboxrecomp`, `nxdk`, `extract-xiso`) |

---

## 2. Portable Single-File Drop-In Pack (`garlic_queue/builtin_modules/` or `modules/`)

Every module below is a **100% standalone, pure-stdlib single `.py` file** (no external imports required, runnable directly with `python3 -I <module>.py --self-test`):

| File | Module Name | Ask-Loop Word | MCP Tools | OOP Core Classes & Capabilities |
| :--- | :--- | :--- | :--- | :--- |
| `bitfield_struct_mod.py` | Bitfield & Struct Auditor | `BITSTRUCT` | `bitfield_decode`, `struct_layout_audit` | `BitfieldCodec`, `StructLayoutAuditor` — LSB & IBM/PowerPC MSB-first bit slices, CPU/FPU registers (`x87_cw`, `mxcsr`, `ppc_cr`, `ppc_xer`, `ppc_fpscr`, `f32`), 32-bit guest vs. 64-bit host C struct drift |
| `fixed_point_qmath_mod.py` | Fixed-Point & Q-Math | `QFIXED` | `fixed_point_convert`, `fixed_point_math` | `QFormat`, `FixedPointEngine` — Exact `Q16.16`/`Q8.8`/`Q15`/`UQ` conversion, saturating/wrapping math, and `DEC3N` packed normal decoding |
| `ps3_elf_nid_mod.py` | PS3 NID & LV2 Syscalls | `PS3NID` | `ps3_compute_nid`, `ps3_syscall_info` | `Ps3NidCalculator`, `Lv2SyscallCatalog` — Exact 32-bit PS3 PRX SHA-1 NID calculation (`cellFsOpen` = `0x718BF5F8`) & Cell LV2 syscall lookup |
| `ps2_vif_gif_mod.py` | PS2 VIF & GIF Decoder | `PS2PKT` | `ps2_decode_vif_cmd`, `ps2_decode_gif_tag` | `VifCommandDecoder`, `GifTagDecoder` — PS2 Emotion Engine 32-bit VIFcode (`UNPACK`, `STCYCL`, `DIRECT`) & 128-bit GS GIFtag header decoder |
| `x360_ppc_idiom_mod.py` | PPC Idioms & 32/64 Carry | `PPCIDIOM` | `ppc_branchless_decode`, `ppc_carry_check` | `PpcBranchlessCatalog`, `Ppc32vs64CarryAuditor` — MSVC/GCC PowerPC branchless idioms & 32-bit Xbox 360 vs. 64-bit PS3 `CR0`/`XER[CA]` drift audit (`Not assessed` until verified on `--on x360`) |
| `tsv_batch_planner_mod.py` | TSV Batch Planner | `TSVPLAN` | `tsv_validate_batch`, `tsv_dedup_and_split` | `BatchRow`, `TsvBatchPlanner` — Line-numbered `.tsv` validation, SHA-256 deduplication, strict console-target splitting, `Not assessed` replay filter & 100% raw-math passthrough guard |
| `universal_zim_router_mod.py` | Universal ZIM Router | `ZIMROUTE` | `zim_route_policy`, `zim_rank_archives` | `ZimTargetPolicy`, `UniversalZimRouter` — Cross-tier `.zim` routing across Local LLMs, Stock PS4 Garlic-LLM v1.22 (append-only KV-cache safe), and Custom Fork `GRLCCST01` (`/garlic/memory`-aware), plus split `.zimaa` & 3s SMB timeout |
| `recomp_pipeline_mod.py` | Recomp Pipeline Auditor | `RECOMPPIPE` | `recomp_pipeline_guide`, `audit_shadps4_patch_xml` | `RecompToolchainSpec`, `ShadPs4PatchXmlAuditor`, `RecompPipelineAdvisor` — Multi-console static recompilation pipelines (`xboxrecomp`, `nxdk`, `extract-xiso`, `ShadPs4Plus-PkgExtractor` v1.1+, `PS4Recomp`, `shadPS4`, `AnyPS5`, `ReXGlue`, `RPCS3`, `PS2Recomp`, `N64Recomp`) & offline shadPS4 patch XML validation |

---

## 3. Portability, Context & Safety Guarantees

* **Zero external dependencies:** Pure Python 3.10+/3.11+ standard library only—copy any single `.py` file into `garlic_queue/builtin_modules/`, `<portable-folder>/modules/`, or `~/.config/garlic-queue/modules/` (`%APPDATA%\garlic-queue\modules\` on Windows).
* **Zero clashes:** Verified against all built-in tools and helper words (`WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`, `x87_eval`, `vmx128_eval`, `mem32_to_64`, etc.).
* **4K–8K Local LLM & PS4 Garlic-LLM Safe:** Every `helper().describe()` is `< 400` chars, `prompt()` is `< 800` chars, and every MCP `TOOLS` JSON schema is `< 1,500` chars. `askloop.py` (`AskLoopBudgetGuard`) now progressively fits high-priority helpers (`WIKI_LOOKUP`, `ORACLE_EXEC`, `CALC`, `LOGIC`, then remaining helpers) instead of silently dropping all helpers on tight 4K–8K windows.
* **Honest Silicon Isolation & Master Killswitch:** Software pre-checks always stamp `"Not assessed"` until confirmed on target hardware (`--on x360`, `--on ps3`, `ps2`, `--on pc`); `GARLIC_MASTER_OFF=1`, `GARLIC_SUITE_OFF=1`, `MASTER_OFF`, and `SUITE_OFF.flag` halt `check()`, `helper()`, and `call()` fail-closed.
* **Standalone Repository Isolation:** `garlic-queue-release` remains completely independent of any specific game recompilation repository (if you run an instance of `garlic-queue` inside a game recomp workspace, keep personal paths and game-specific `.tsv`/overlay files outside `garlic-queue-release`).
* **Non-Destructive Release Updates:** Superseded files in `garlic-queue-release` are always moved into `to_delete/` for manual review rather than silently overwritten.

---

## 4. Local Verification Commands

```bash
python3 -W error -m py_compile garlic_queue/*.py garlic_queue/builtin_modules/*.py tests/*.py
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_askloop_client_and_recomp_modules.py" -v
python3 -W error::ResourceWarning -m unittest discover -s tests -v
bash garlic-queue.sh modules
```
