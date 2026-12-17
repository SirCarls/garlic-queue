# Workflow Logic-Loop & Ill-Performing Module Audit (`garlic-queue-release`)

This document records verified logic-loop bugs, dead workflow hooks, and mathematically broken or ill-performing modules found and corrected directly inside `garlic-queue-release` (with all superseded files moved cleanly into `to_delete/` for manual review).

---

## 1. Automatic Workflow Logic-Loop Fixes

| File | Logic Loop / Bug Found | Verified Fix Applied |
| :--- | :--- | :--- |
| `garlic_queue/queue.py` | **Ignored `Hold` state:** `JobStore.open_jobs()` did not skip `hold=True` or `status == "held"`, so `Runner` immediately dispatched manually held jobs. | `open_jobs()` now skips held jobs cleanly; added `JobStore.set_hold()` and `JobStore.replay_not_assessed()`. |
| `garlic_queue/queue.py` | **Dead workflow hooks:** Previous hook scripts appended unused helper wrappers without invoking them in `Runner` or `JobStore.write_report()`. | Wired opt-in `workflow_hooks.prepare_job()` in `Runner.run_one_step()` and `workflow_hooks.finalize_report()` in `JobStore.write_report()` while keeping raw-math jobs (omitting `rigor`, `keep`, `avoid`) **100% passthrough**. |
| `garlic_queue/queue.py` | **Stuck `"working"` status & parallel counter race:** Non-fatal failing jobs stayed `"working"` instead of `"queued"`, and parallel workers mutated `self.unavailable` / `self.retry_after` unlocked. | Reset retrying jobs to `"queued"` and guarded shared retry state with `self._state_lock`. |
| `garlic_queue/pool.py` | **Infinite `Unchecked` inference burn loop:** When `cross_check=True` and only 1 server was online, `_first_answer()` ran full inference on PS4/PC before `_cross_checked()` raised `Unchecked` (a `ServerUnavailable` subclass), causing `Runner` to re-run and discard the same prompt every 60 seconds. | Added `_has_online_checker_for()` pre-flight before inference so solo `cross_check` servers fail fast with zero wasted GPU/PS4 cycles; included `crosscheck.with_final_hint()` inside `Member.fits()` to prevent borderline `PromptTooLarge` crashes. |
| `garlic_queue/workflow.py` & `data/targets.tsv` | **Missing carry ops, regex bug & missing console targets:** `_MATH_CRITICAL_SPECS` missed `addic`, `addic.`, `subfic`, `srawi.`, `cntlzw.`, `cell-spu`, `ps2-vu`, and used `\.\b` (which fails before whitespace); `targets.tsv` omitted `ps2`, `ps4`, and `pc_x86`. | Added all missing carry/record/SPU/VU markers with `(?<![A-Za-z0-9_])` boundaries, added `WorkflowRigorEngine`, and expanded `targets.tsv` to all 6 targets (`xbox`, `x360`, `ps3`, `ps2`, `ps4`, `pc_x86`). |
| `garlic_queue/next_step.py` | **Planned servers, hardcoded `data/` & Python 3.10 portability:** Treated `enabled = false` planned servers as active, ignored custom `data_dir`, missed `held`/`working` jobs, and required Python 3.11 `tomllib`. | Added OOP `WorkspaceAdvisor`, `tomllib` + pure-Python TOML fallback, `enabled = false` filtering, custom `data_dir` resolution, and explicit Held-job advisories. |

---

## 2. Non-Functional / Ill-Performing Module Fixes

| File | Defect Found | Verified Fix Applied |
| :--- | :--- | :--- |
| `garlic_queue/ps4_separate_helper.py` | Wrote a fake plain-text `param.sfo` (`CATEGORY=ac`), missed all 6 stock Garlic-LLM `PSAI00001/02/03/09/27/29` blocks, and used `shutil.copy2` (fails on FAT32/WSL2). | Delegates Title ID validation and real binary `\x00PSF` `PARAM.SFO` generation (`CATEGORY=gd`, `FORMAT=obs`) to `ps4_pkg_builder` and uses `shutil.copyfile`. |
| `garlic_queue/ps3_spu_oracle.py` | Used IEEE round-to-nearest-even (`struct.pack(">f")`) and flushed overflows/NaNs to `0.0` instead of Cell SPU's extended finite exponent `0xFF`, `±Smax` (`0x7FFFFFFF`/`0xFFFFFFFF`) saturation, and round-toward-zero (RTZ). | Implemented exact OOP `CellSpuFloat32Engine` using `fractions.Fraction` RTZ, FTZ subnormals, and `±Smax` saturation, stamped `hardware_status="Not assessed"` until confirmed on `--on ps3`. |
| `garlic_queue/tex_vertex.py` | `_morton2d_bits()` interleaved all 16 bits even on rectangular textures (`width != height`), producing out-of-bounds byte offsets. | Interleaves only up to `min(w_bits, h_bits)` and packs remaining high bits linearly along the larger axis (verified bijection across all `width * height` texels). |
| `garlic_queue/rexglue_helper.py` | Contained a personal workspace path string and outdated SDK v0.10.0 compiler check. | Scrubbed all personal/project names, updated to ReXGlue SDK v0.14.0+ (Clang 22+ Windows / Clang 18+ Linux / AppleClang 16+ macOS), and added retired v0.13+ flat key list. |

---

## 3. Local Verification Commands

```bash
python3 -W error -m py_compile garlic_queue/*.py tests/test_workflow_loop_fixes.py
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_workflow_loop_fixes.py" -v
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```
