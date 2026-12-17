# Browser & Drive Sync Handoff (`garlic-queue-github-release`)

Use this file to keep **Web-Browser AI sessions** and **Local / Antigravity sessions** synchronized cleanly through Google Drive without creating duplicate files, `.docx` exports, or temp clutter.

## 1. Canonical Drive Targets (`garlic-queue-github-release`)

- **Drive Folder ID:** `1Dy_EskFnJihsN357UAQj4uXXj4tyc0cx` (`garlic-queue-github-release`)
- **Full Clean Snapshot:** `garlic-queue-github-release.zip` (ID `1Bg34aTrKWp4tDcJ5JwKeHviY8_DL8sMn`)
- **Top-Level Docs:** `README.md` (`1_a8Xr5jVERMO3-SGUG2Vq_5oC6cQ1UyZ`), `CHANGELOG.md` (`1yL2VmeoLbSrfcDCX9pP_ux2-gwtuzx9b`), `START-HERE.md` (`1gr7s1eYKHCC_QTuoJYqmazqbX2e0UjWC`), `BROWSER-SYNC-HANDOFF.md`

Always treat `garlic-queue-github-release.zip` as the single authoritative baseline. Older drop-in zips in Drive are historical only—never re-apply them on top of newer releases.

## 2. Rules for Web-Browser Updates (Keep Repo Clean)

1. **No Duplicate Files or `.docx`:** Update existing files in place or deliver one clean patch/markdown file. Never export Google Docs as `.docx` or leave `file (1).py` duplicates.
2. **Zero Temp or Private Files:** Never include `.runtime/`, `.garlic_cache/`, `.local_state/`, `.ps3dev/`, `.xenondev/`, `__pycache__/`, `*.pyc`, `*.part*`, `*.tmp`, `settings.toml`, `.key` files, or personal LAN IPs/paths.
3. **Keep Projects Separate:**
   - Keep `garlic-queue-release` 100% generic, stdlib-only Python 3.11+, and free of game-specific `.tsv`/recomp files.
   - Keep `scam-suite` / `scam-check` completely separate from `garlic-queue-github-release`.
4. **Payload Auto-Downloads & Backups:**
   - All upstream GitHub console tools/exploits live in `tools/sync_deps_and_unify.py` (`UPSTREAM_MANIFEST`) with `github_repo` + `backup_urls`, downloading into portable `.runtime/deps` and purging `.part`/`.tmp` files automatically.

## 3. Low-Usage Routing & Console Separation

- Preview routing before spending cloud chat turns:
  - `garlic-queue route "<prompt>"` (`tier0_oracle` -> `tier1_local_fast` -> `tier2_local_deep` -> `tier3_cloud_escalate`)
  - `garlic-queue route --handover "<prompt>"` emits a `<= 1200`-char Handover Card to paste across chats instead of raw logs.
- Pause/resume target-specific queue jobs cleanly:
  - `garlic-queue hold <JOB_ID>` / `garlic-queue release <JOB_ID>`
  - Keep PS3 scalar FPU/VMX/SPU jobs (`--on ps3`) separate from held Xbox 360 32-bit `CR0`/`XER[CA]` (`addc`/`adde`/`subfc`/`subfe`), `VMX128`, and `.xex` jobs (`--on x360`).

## 4. Verification Before Pushing Back

After pulling or patching locally, verify before updating `garlic-queue-github-release.zip`:

```bash
python3 tools/sync_deps_and_unify.py audit .
python3 tools/check_build.py
python3 tools/make_release.py
```
