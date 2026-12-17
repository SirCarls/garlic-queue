# Opt-In Workflow Rigor, Targets, Handover Cards & Next-Step Advisor

`garlic-queue` supports an **opt-in workflow layer** designed for console decompilation, recompilation, and structured batch reviews—without changing a single byte of your existing raw-math queues, direct `ORACLE_EXEC` loops, or legacy MCP helper calls.

---

## 1. Zero-Impact Guarantee (Raw-Math & Legacy Passthrough)

Any job JSON, CLI `ask`, or MCP call that does **not** include `rigor`, `keep`, or `avoid`:

* Runs through the exact same code path as before (`workflow.is_passthrough_job(job) == True`).
* Keeps prompts **byte-for-byte identical** (zero extra tokens).
* Keeps reports **byte-for-byte identical** (no Handover Card appended).
* Never auto-escalates, even if the prompt mentions `vmx128`, `fmadd`, or `0x027F`.

---

## 2. One-Knob Rigor (`minimal` / `standard` / `full`)

Add `"rigor"` to a queued job JSON (for example `examples/workflow-job.json`) to choose how much verification runs:

| Rigor Level | Helpers & `match_check` | Multi-Server `cross_check` | Hardware Console Oracle (`x360` / `ps3`) | Best For |
| --- | --- | --- | --- | --- |
| `minimal` | Off | Off | Off | Fast boilerplate, renaming, UI/menu glue |
| `standard` | On | Off | Off | Routine function cleanups & structure checks |
| `full` | On | On | On (when target has a hardware oracle) | Math-, SIMD-, rounding-, and carry-critical routines |

### Automatic Math & Carry Escalation
When `rigor` is enabled (`minimal` or `standard`), `garlic_queue/workflow.py` automatically escalates the job to `full` whenever the job text touches:

* **VMX128 & packed vertex ops:** `vmx128`, `vpkd3d`, `vupkd3d`
* **Fused multiply-add:** `fmadd`, `fmsub`, `fnmadd`, `fnmsub` (single/double)
* **Record-form rotates & PPC carry chains:** `rlwinm.`, `rlwnm.`, `rlwimi.`, `addc`, `adde`, `addme`, `addze`, `subfc`, `subfe`, `subfme`, `subfze`
* **Original Xbox x87 & IEEE edge cases:** `x87`, `fsin`, `fcos`, `fpatan`, `fptan`, `fyl2x`, `f2xm1`, control words `0x027F` / `0x007F` / `0x0E7F`, `sNaN`, `qNaN`, `denormal` / `subnormal`

Set `"auto_escalate": false` on a job if you ever want to keep it locked at `minimal` or `standard`.

---

## 3. Single-Table Console Registry (`garlic_queue/data/targets.tsv`)

Set `"target"` on a job (`xbox`, `x360`, or `ps3`, or aliases like `og_xbox`, `xbox360`, `cell`) to pull all console defaults from one flat table:

| Target | Arch / Endian | `tool_profile` | Binary Format | Default Oracle Flag | CR0 / Carry Width |
| --- | --- | --- | --- | --- | --- |
| `xbox` | `x86_32_p3` (little) | `xbox` | `xbe` | `none` | 32-bit (`x86_eflags`) |
| `x360` | `ppc32_xenon` (big) | `x360` | `xex` | `--on x360` | 32-bit (`ppc32_ca`) |
| `ps3` | `ppc64_cell_ppu` (big) | `ps3` | `elf_self_prx` | `--on ps3` | 64-bit (`ppc64_ca`) |

Adding a new target later is a single-row edit in `garlic_queue/data/targets.tsv`.

---

## 4. Compact Guardrails (`keep` / `avoid`)

Small local LLMs (4K–8K context) sometimes undo a verified fix on a follow-up pass. Add optional `"keep"` and `"avoid"` lists to a job:

```json
{
  "target": "x360",
  "rigor": "standard",
  "prompt": "Review the lifted C++ for sample_game sub_82001000.",
  "keep": ["original function signature", "big-endian guest memory loads"],
  "avoid": ["host std::sin or fast-math approximations", "changing struct field offsets"]
}
```

`workflow.format_guardrails()` caps the block to 4 short items per list (under 550 characters total) so small models stay well inside their context budget.

---

## 5. Handover Cards & Graceful `"Not Assessed"` Degradation

When a queued job uses `rigor`, `workflow_hooks.finalize_report()` appends a 4–5 line **Handover Card** to the saved Markdown report in `data/reports/` (never injected back into LLM context):

```markdown
---
**Handover Card** (`rigor: full | target: x360 | auto-escalated: vmx128`)
- **Verified:** match_check, cross_check
- **Broken / Missing:** none
- **Not assessed:** x360 oracle (offline)
- **Human check needed:** yes — PS3 runs 64-bit CR0/carry; verify 32-bit CR0 and carry ops on real Xbox 360 (--on x360).
```

* **Offline consoles never abort an overnight batch:** If your Xbox 360 or PS3 is `offline`, `app-closed`, or `busy`, the LLM pass still completes and stamps `Not assessed: x360 oracle (offline)` so you can re-verify only the hardware step later.
* **PS3-for-Xbox-360 substitution warning:** If an `x360` job runs on `ps3` instead, the card marks `ps3 oracle (substitute)` and flags the 32-bit vs. 64-bit CR0/carry difference automatically.

---

## 6. One-Action `/next-step` Advisor & Seeded Regression Runner

```bash
# 1. Inspect your workspace read-only and print the single best next step
python3 -m garlic_queue.next_step
python3 -m garlic_queue.next_step --json

# 2. Replay the 6 fixed seeded workflow cases (raw-math passthrough, VMX128, carry, x87, PS3)
python3 tools/workflow_regression.py
python3 tools/workflow_regression.py --save-baseline workflow_baseline.json
python3 tools/workflow_regression.py --diff workflow_baseline.json

# 3. Run all workflow unit tests
python3 -m unittest discover -s tests -p "test_workflow*.py" -v
```

### Optional: Wire the Hooks Into `queue.py` and `cli.py` Locally
After syncing `garlic-queue-release` to your PC, run the idempotent helper script to wire the opt-in hooks into `garlic_queue/queue.py` and `garlic_queue/cli.py` (it creates `.bak` backups and compiles every edited file):

```bash
python3 tools/wire_workflow_hooks.py --dry-run
python3 tools/wire_workflow_hooks.py
```
