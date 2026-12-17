# PS4 WebKitty & PS4/PS5 nanoDNS v0.4 Modules for `garlic-queue`

This drop-in pack adds two pure-Python-stdlib OOP modules (`ps4_webkitty_host_mod.py` and `ps4_nanodns_guard_mod.py`) built strictly to the `garlic-queue` module contract (`NAME`, `ABOUT`, `helper(settings)`, `TOOLS`, `call(name, args)`, `check(settings)`), with zero external dependencies, zero personal paths, and fail-closed safety guards.

---

## 1. Non-Interference & Anti-Brick Guarantees

| Risk Area | How These Modules Prevent Interference or Bricking |
| :--- | :--- |
| **Console Flash / NAND / NOR** | **Zero flash writes.** Both `ArabPixel/WebKitty` (`wobkot` + Lapse / Afterglow) and `drakmor/nanoDNS v0.4` run strictly in volatile RAM and reset cleanly on full power-off. |
| **Existing PS4 Exploits (VUE After Free, BD-JB Lapse 1.2, PPPwn)** | **Full coexistence.** WebKitty only uses the PS4 Internet Browser cache; clearing browser cookies/website data never touches installed `.pkg` apps, saves, GoldHEN config, BD-JB discs, or VUE After Free. **Rule:** trigger only *one* kernel exploit per cold boot. |
| **Installed Garlic LLM (`PSAI00001/02/03`, `GRLCCST01`, `GRLO00001`)** | **Zero overwrite or port collision.** Self-hosted WebKitty defaults to private-LAN port **`:8088`**, explicitly blocking `garlic-queue` / console ports (`:8080`, `:8082`, `:8083`, `:8084`, `:8091`, `:2121`, `:9020`, `:9021`, `:9090`). `/data/garlic/` and `/data/garlic_custom/` are never touched. |
| **PS4 / PS5 Binary Cross-Staging & Bad Builds** | `ps4_nanodns_guard_mod.py` checks 64-bit little-endian x86-64 ELF headers and pins official `drakmor/nanoDNS v0.4` SHA-256 hashes—blocking older `v0.2` (kernel panic risk) and refusing to stage a PS5 ELF onto a PS4 or vice versa. |
| **USB Drives & Other Consoles (PS3, Xbox 360, PS2)** | Never auto-formats or wipes drives; blocks system/home roots, EFI/OS installer sticks, and cross-console flash/update sticks containing `updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`, or `PS3UPDAT.PUP`. Writes atomically (`O_NOFOLLOW` + `os.fsync` + `.bak` backup + SHA-256 read-back). |
| **Update Blocking (`127.0.0.1` + `nanoDNS v0.4` + Disable Updates)** | Primary DNS `127.0.0.1` fails closed on cold boot while keeping raw private-LAN IP traffic (`garlic-queue` `:8080`/`:8082`/`:2121`/`:8088`/`:8091`) working. Avoid Debug Settings `sp-int` NP edits. Optional Disable Updates dummy files (`/update/PS4UPDATE.PUP` & `.net.temp`) are 0-byte, non-bricking, and reversible in PS4 Explorer 2.0. |
| **Killswitch & Raw-Math Passthrough** | Both modules fail closed on `MASTER_OFF`, `SUITE_OFF.flag`, `GARLIC_MASTER_OFF=1`, and `GARLIC_SUITE_OFF=1`, stamp software preflight as `"Not assessed"`, and leave raw-math `ORACLE_EXEC` jobs 100% untouched. |

---

## 2. Included Files & Module Interface

| File | Ask-Loop Word | MCP Tools | Upstream Reference |
| :--- | :--- | :--- | :--- |
| `garlic_queue/builtin_modules/ps4_webkitty_host_mod.py` | `WEBKITTY` | `ps4_webkitty_plan`, `ps4_webkitty_safety_audit` | `https://github.com/ArabPixel/WebKitty` (`webkitty.arabpixel.net`, `arabpixel.gitlab.io/WebKitty`) |
| `garlic_queue/builtin_modules/ps4_nanodns_guard_mod.py` | `NANODNS` | `nanodns_stage_plan`, `nanodns_verify_binary`, `nanodns_config_audit` | `https://github.com/drakmor/nanoDNS/releases` (`v0.4`) |
| `tests/test_ps4_webkitty_and_nanodns_mods.py` | — | — | Unit & safety-guard verification suite |

### Pinned `drakmor/nanoDNS v0.4` Checksums
* **PS4 (`1.00–14.02`) — `nanodns-ps4.elf`:** `3843adb55e6a29fc20eb36f3d89d47341d8f0daf0f5f3a28202307036ede7180`
* **PS5 (`1.00–13.60`) — `nanodns.elf`:** `fcfb7d47c3b295560ea1603dc015f7c4950353ef0faca16428bd425680ef1fc5`

---

## 3. Safe Installation Into `garlic-queue`

1. Extract `garlic-queue-ps4-webkitty-nanodns-modules-v1.zip` into your local `garlic-queue-github-release/` folder (or copy either `.py` file directly into your portable `modules/` folder).
2. Run local verification:
```bash
python3 -W error -m py_compile garlic_queue/builtin_modules/ps4_webkitty_host_mod.py garlic_queue/builtin_modules/ps4_nanodns_guard_mod.py tests/test_ps4_webkitty_and_nanodns_mods.py
python3 -I garlic_queue/builtin_modules/ps4_webkitty_host_mod.py --self-test
python3 -I garlic_queue/builtin_modules/ps4_nanodns_guard_mod.py --self-test
python3 -W error::ResourceWarning -m unittest discover -s tests -p "test_ps4_webkitty_and_nanodns_mods.py" -v
bash garlic-queue.sh modules
```

---

## 4. Safe PS4 Order of Operations (Zero-Interference Path)

1. **Keep your current supported firmware (`9.00–14.02`):** Do not update a `9.00` or `11.00` console to `14.02`.
2. **Cache WebKitty BEFORE switching DNS to `127.0.0.1`:** Either visit `http://webkitty.arabpixel.net/` once while on your current update-blocking DNS (`62.210.38.117`) and bookmark it, **or** clone `ArabPixel/WebKitty` and serve it locally via `WebKittyLocalServer` on private LAN port `:8088`.
3. **Stage `nanodns-ps4.elf` (`v0.4`):** Verify its SHA-256 with `nanodns_verify_binary`, stage onto an **exFAT** USB stick at `payloads/nanodns-ps4.elf`, and copy it to `/data/payloads/nanodns-ps4.elf` on the PS4 (via PS4 Explorer 2.0 or 1-stream GoldHEN FTP `:2121`). If upgrading from `v0.3`, delete `/data/nanodns/nanodns.ini` first.
4. **Enable GoldHEN Autorun & switch DNS to `127.0.0.1`:** In GoldHEN (`2.4b18.14` on `14.02`), add `/data/payloads/nanodns-ps4.elf` to **Utilities → Payloader → Launchpad → Square (Autorun Queue)**, then set **Network → Custom → Manual DNS → Primary `127.0.0.1`**, Secondary blank.
5. **Confirm `garlic-queue` LAN connectivity:** Launch Garlic LLM (`:8080`) or your Jaguar oracle (`:8082`) and confirm raw private-LAN IP requests from `garlic-queue` work immediately while Sony domains remain blocked.
