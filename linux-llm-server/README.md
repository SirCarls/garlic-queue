<!-- local-llm-suite (Linux) -->
# Run Your Own Local LLM Server on Linux (Zero-Knowledge Edition)

Super user-friendly scripts that turn any Linux PC or laptop (NVIDIA, AMD/Vulkan, or CPU) into an OpenAI-compatible AI server for **garlic-queue**, **Cline**, or any local agent—on this PC or across your home network.

Everything stays inside this folder, nothing runs in the background when you close it, and everything is 100% reversible (`./uninstall.sh`).

---

## Easiest Way (3 Steps)

1. Open a terminal in this folder and make the scripts executable once:
   ```bash
   chmod +x *.sh
   ```
2. Run the interactive menu (no commands to memorize):
   ```bash
   ./llm-menu.sh
   ```
   Or run the two commands directly:
   ```bash
   ./setup.sh    # Detects your GPU, installs llama-server, picks a fitting model & makes a private API key
   ./start.sh    # Turns the server ON (press Ctrl+C to turn it OFF)
   ```
3. Copy `secrets/api.key` into `garlic-queue` on any PC that connects to this server.

---

## What Each Script Does

| Script | What it does |
| --- | --- |
| `./llm-menu.sh` | Friendly numbered menu for everything below. |
| `./setup.sh` | Auto-detects NVIDIA / AMD / Intel Vulkan / CPU, checks system RAM limits, lets you choose a safe model folder (`model-dir.txt`, spaces supported), installs `llama-server`, and makes `secrets/api.key` (`chmod 600`). Supports `--dry-run`. |
| `./start.sh` | Respects Master Killswitch (`SUITE_OFF.flag`), enforces dynamic RAM ceiling + `--cache-ram 0` + KV q8 on constrained/iGPU machines, monitors GPU/CPU temps & free RAM, writes rich `logs/thermal.json`, and pauses safely before overheating or OOM. |
| `./status.sh` | Read-only check showing `[ON]` / `[COOL]` / `[RAM]` / `[KILL]` / `[OFF]`, port, model, free RAM, and GPU/CPU temperature. |
| `./bench.sh` | Runs the 10-question math/logic/code benchmark (`bench-questions.json`) against your running server and saves a CSV in `logs/`. |
| `./rotate-key.sh` | Generates a brand-new `secrets/api.key` so any old leaked copy stops working once `./start.sh` is restarted. |
| `./uninstall.sh` | Stops the server and removes all generated files (`config.env`, `secrets/`, `logs/`, `models/`, and the optional desktop shortcut) after you type `DELETE`. |
