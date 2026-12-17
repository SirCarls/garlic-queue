#!/usr/bin/env bash
# ==============================================================================
# setup.sh — Guided, hardware-aware setup for Linux Local LLM Server
# ==============================================================================
# Supports: NVIDIA CUDA GPUs, AMD ROCm GPUs, AMD/Intel Vulkan iGPUs, and CPU.
# Enforces laptop/desktop RAM, VRAM/iGPU unified memory, and thermal ceilings.
# Usage:
#   ./setup.sh                Interactive guided setup
#   ./setup.sh --dry-run      Show hardware/RAM/dependency checks without changing files
#   ./setup.sh --dir PATH     Store downloaded models in a custom folder (space-safe)
# ==============================================================================

set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
DRY_RUN=0
CUSTOM_MODEL_DIR=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --dir)
            shift
            [ "$#" -gt 0 ] || { echo "Error: --dir requires a folder path" >&2; exit 2; }
            CUSTOM_MODEL_DIR="$1" ;;
        --dir=*) CUSTOM_MODEL_DIR="${1#*=}" ;;
        -h|--help)
            echo "Usage: ./setup.sh [--dry-run] [--dir MODEL_FOLDER]"
            exit 0 ;;
        *)
            echo "Unknown option: $1 (try --help)" >&2
            exit 2 ;;
    esac
    shift
done

BOLD="\033[1m"; GREEN="\033[32m"; YELLOW="\033[33m"; CYAN="\033[36m"; RED="\033[31m"; RESET="\033[0m"
[ -t 1 ] || { BOLD=""; GREEN=""; YELLOW=""; CYAN=""; RED=""; RESET=""; }

echo -e "${BOLD}${CYAN}============================================================${RESET}"
echo -e "${BOLD}${CYAN}   Linux Local LLM Server — Hardware & Dependency Setup     ${RESET}"
echo -e "${BOLD}${CYAN}============================================================${RESET}"
[ "$DRY_RUN" -eq 1 ] && echo -e "${YELLOW}[DRY RUN] Read-only check: no files or packages will be modified.${RESET}"
echo "Install folder : $HERE"
echo ""

# ---- Step 0: Check Core Dependencies ----
echo -e "${BOLD}0. Checking system dependencies:${RESET}"
MISSING_DEPS=()
for dep in curl python3; do
    if command -v "$dep" >/dev/null 2>&1; then
        echo -e "   ${GREEN}[OK]${RESET} $dep ($(command -v "$dep"))"
    else
        echo -e "   ${RED}[MISSING]${RESET} $dep"
        MISSING_DEPS+=("$dep")
    fi
done
for opt in zstd vulkaninfo sensors; do
    if command -v "$opt" >/dev/null 2>&1; then
        echo -e "   ${GREEN}[OK]${RESET} optional tool: $opt"
    else
        echo -e "   ${YELLOW}[NOTE]${RESET} optional tool not installed: $opt"
    fi
done
if [ "${#MISSING_DEPS[@]}" -gt 0 ]; then
    echo -e "${RED}Missing required tools: ${MISSING_DEPS[*]}${RESET}"
    echo "   Debian/Ubuntu : sudo apt update && sudo apt install -y curl python3 zstd lm-sensors"
    echo "   Fedora/RHEL   : sudo dnf install -y curl python3 zstd lm_sensors"
    echo "   Arch Linux    : sudo pacman -S --needed curl python zstd lm_sensors"
    [ "$DRY_RUN" -eq 0 ] && exit 1
fi
echo ""

# ---- Step 1: Detect System RAM, Machine Form Factor & GPU/iGPU ----
RAM_TOTAL_MB="$(awk '/^MemTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
RAM_AVAIL_MB="$(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
CPU_CORES="$(nproc 2>/dev/null || echo 4)"
IS_LAPTOP=0
if [ -d /sys/class/power_supply/BAT0 ] || [ -d /sys/class/power_supply/BAT1 ]; then
    IS_LAPTOP=1
fi

GPU_TYPE="cpu"
GPU_NAME="CPU only"
VRAM_MB=0
MACHINE_TYPE="cpu"

if command -v nvidia-smi >/dev/null 2>&1 && \
   nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits >/dev/null 2>&1; then
    GPU_TYPE="nvidia"
    GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1 | xargs)"
    VRAM_MB="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n 1 | xargs)"
    MACHINE_TYPE=$([ "$IS_LAPTOP" -eq 1 ] && echo "laptop_gpu" || echo "desktop_gpu")
elif command -v rocm-smi >/dev/null 2>&1; then
    GPU_TYPE="amd"
    GPU_NAME="AMD ROCm GPU"
    VRAM_MB="$(cat /sys/class/drm/card*/device/mem_info_vram_total 2>/dev/null | head -n 1 | awk '{printf "%d", $1/1048576}' || echo 0)"
    if [ "${VRAM_MB:-0}" -le 2048 ] && [ "$IS_LAPTOP" -eq 1 ]; then
        GPU_TYPE="igpu_rocm"
        MACHINE_TYPE="laptop_igpu"
    else
        MACHINE_TYPE=$([ "$IS_LAPTOP" -eq 1 ] && echo "laptop_gpu" || echo "desktop_gpu")
    fi
elif command -v vulkaninfo >/dev/null 2>&1 && vulkaninfo --summary >/dev/null 2>&1; then
    GPU_TYPE="igpu_vulkan"
    GPU_NAME="$(vulkaninfo --summary 2>/dev/null | awk -F= '/deviceName/ {print $2; exit}' | xargs || echo 'Vulkan GPU / iGPU')"
    MACHINE_TYPE="laptop_igpu"
elif [ -e /dev/dri/renderD128 ]; then
    GPU_TYPE="igpu_vulkan"
    GPU_NAME="Integrated/DRM GPU (install vulkan-tools for detailed probe)"
    MACHINE_TYPE="laptop_igpu"
fi

echo -e "${BOLD}1. Hardware & Memory Profile Detected:${RESET}"
echo "   System RAM : ${RAM_TOTAL_MB} MB total (${RAM_AVAIL_MB} MB free now), ${CPU_CORES} CPU cores"
if [ "$GPU_TYPE" = "nvidia" ]; then
    echo -e "   ${GREEN}GPU (CUDA) :${RESET} $GPU_NAME (${VRAM_MB} MB dedicated VRAM)"
elif [ "$GPU_TYPE" = "amd" ] || [ "$GPU_TYPE" = "igpu_rocm" ] || [ "$GPU_TYPE" = "igpu_vulkan" ]; then
    echo -e "   ${GREEN}GPU / iGPU :${RESET} $GPU_NAME (backend: $GPU_TYPE, VRAM reported: ${VRAM_MB} MB)"
else
    echo -e "   ${YELLOW}GPU        :${RESET} None detected (running safely on CPU)"
fi
echo "   Profile    : $MACHINE_TYPE"

# Safe defaults sized to both VRAM AND physical system RAM (prevents iGPU/laptop OOM)
REC_MODEL="Qwen/Qwen3.5-4B-GGUF:Q4_K_M"
REC_CTX=4096
KV_Q8=1
CACHE_RAM_MB=0
THREADS="$CPU_CORES"
if [ "$IS_LAPTOP" -eq 1 ] || [ "$MACHINE_TYPE" = "laptop_igpu" ] || [ "$MACHINE_TYPE" = "cpu" ]; then
    THREADS=$(( CPU_CORES / 2 ))
    [ "$THREADS" -lt 2 ] && THREADS=2
fi

if [ "$GPU_TYPE" = "nvidia" ] && [ "${VRAM_MB:-0}" -ge 11000 ] && [ "${RAM_TOTAL_MB:-0}" -ge 14000 ]; then
    REC_MODEL="Qwen/Qwen3.5-9B-GGUF:Q4_K_M"
    REC_CTX=16384
    KV_Q8=0
    REC_NOTE="11+ GB VRAM and adequate RAM — 9B fits with generous context."
elif { [ "$GPU_TYPE" = "nvidia" ] || [ "$GPU_TYPE" = "amd" ]; } && [ "${VRAM_MB:-0}" -ge 5500 ] && [ "${RAM_TOTAL_MB:-0}" -ge 10000 ]; then
    REC_MODEL="Qwen/Qwen3.5-4B-GGUF:Q4_K_M"
    REC_CTX=8192
    KV_Q8=1
    REC_NOTE="6-8 GB discrete VRAM — 4B + q8 KV cache is fast and avoids spill into RAM."
elif [ "$GPU_TYPE" = "igpu_vulkan" ] || [ "$GPU_TYPE" = "igpu_rocm" ]; then
    REC_MODEL="Qwen/Qwen3.5-4B-GGUF:Q4_K_M"
    if [ "${RAM_TOTAL_MB:-0}" -ge 20000 ]; then
        REC_CTX=8192
    else
        REC_CTX=4096
    fi
    KV_Q8=1
    REC_NOTE="Unified iGPU memory — shared RAM cap + q8 KV cache protects OS & graphics."
else
    REC_MODEL="Qwen/Qwen3.5-4B-GGUF:Q4_K_M"
    REC_CTX=4096
    KV_Q8=1
    REC_NOTE="Compact memory / CPU mode — 4B Q4_K_M + 4096 context minimizes swap/heat."
fi

# Strict system RAM ceilings
if [ "$MACHINE_TYPE" = "laptop_igpu" ]; then
    MAX_RAM_MB=$(( RAM_TOTAL_MB * 55 / 100 ))
    MIN_FREE_RAM_MB=3072
elif [ "$MACHINE_TYPE" = "laptop_gpu" ]; then
    MAX_RAM_MB=$(( RAM_TOTAL_MB * 70 / 100 ))
    MIN_FREE_RAM_MB=2048
elif [ "$MACHINE_TYPE" = "desktop_gpu" ]; then
    MAX_RAM_MB=$(( RAM_TOTAL_MB * 80 / 100 ))
    MIN_FREE_RAM_MB=2048
else
    MAX_RAM_MB=$(( RAM_TOTAL_MB * 60 / 100 ))
    MIN_FREE_RAM_MB=2560
fi
[ "${MAX_RAM_MB:-0}" -lt 2048 ] && [ "${RAM_TOTAL_MB:-0}" -gt 0 ] && MAX_RAM_MB=$(( RAM_TOTAL_MB * 60 / 100 ))

echo "   Recommend  : $REC_MODEL | ctx=$REC_CTX | threads=$THREADS | max RAM commit=${MAX_RAM_MB} MB"
echo "   ($REC_NOTE)"
echo ""

# ---- Step 2: Check / Install llama-server ----
echo -e "${BOLD}2. Checking llama-server...${RESET}"
LLAMA_BIN=""
if command -v llama-server >/dev/null 2>&1; then
    LLAMA_BIN="$(command -v llama-server)"
    echo -e "   ${GREEN}[OK]${RESET} Found llama-server at: $LLAMA_BIN"
elif [ -x "${HOME:-}/.local/bin/llama-server" ]; then
    LLAMA_BIN="${HOME:-}/.local/bin/llama-server"
    echo -e "   ${GREEN}[OK]${RESET} Found llama-server at: $LLAMA_BIN"
else
    echo -e "   ${YELLOW}llama-server is not installed yet.${RESET}"
    echo "   Official installer: curl -LsSf https://llama.app/install.sh | sh"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "   [DRY RUN] Would prompt to install llama-server."
    else
        read -r -p "   Install llama-server now? [Y/n]: " ans
        ans="${ans:-Y}"
        if [[ "$ans" =~ ^[Yy]$ ]]; then
            curl -LsSf https://llama.app/install.sh | sh
            export PATH="${HOME:-}/.local/bin:$PATH"
            LLAMA_BIN="$(command -v llama-server || true)"
            if [ -z "$LLAMA_BIN" ]; then
                echo -e "   ${YELLOW}Installed, but not on PATH yet. Check ~/.local/bin/llama-server.${RESET}"
            else
                echo -e "   ${GREEN}[OK]${RESET} Installed llama-server at: $LLAMA_BIN"
            fi
        else
            echo "   Skipped. Install llama-server and re-run ./setup.sh."
        fi
    fi
fi
echo ""

# ---- Step 3: Choose Model, Path, Context, Port & LAN Mode ----
MODEL_SPEC="$REC_MODEL"
MODEL_DIR="${CUSTOM_MODEL_DIR:-$HERE/models}"
PORT="8080"
BIND_HOST="0.0.0.0"
CTX_SIZE="$REC_CTX"

if [ "$DRY_RUN" -eq 0 ]; then
    echo -e "${BOLD}3. Server Settings (press Enter to keep safe defaults):${RESET}"
    read -r -p "   Model storage folder [$MODEL_DIR]: " in_mdir
    [ -n "$in_mdir" ] && MODEL_DIR="$in_mdir"

    read -r -p "   Model (HuggingFace repo:quant OR local .gguf path) [$REC_MODEL]: " in_model
    [ -n "$in_model" ] && MODEL_SPEC="$in_model"

    read -r -p "   Context tokens [$REC_CTX]: " in_ctx
    [ -n "$in_ctx" ] && CTX_SIZE="$in_ctx"

    read -r -p "   Port [8080]: " in_port
    [ -n "$in_port" ] && PORT="$in_port"

    echo "   Who can connect?"
    echo "     1) Only this PC (127.0.0.1)"
    echo "     2) Home LAN / garlic-queue on another PC (0.0.0.0) [Recommended]"
    read -r -p "   Choice [2]: " in_net
    [ "${in_net:-2}" = "1" ] && BIND_HOST="127.0.0.1"
fi

if [ "$DRY_RUN" -eq 1 ]; then
    echo "[DRY RUN] Summary: profile=$MACHINE_TYPE gpu=$GPU_TYPE model=$MODEL_SPEC ctx=$CTX_SIZE"
    echo "[DRY RUN] Model folder: $MODEL_DIR | RAM cap: ${MAX_RAM_MB} MB | min free RAM: ${MIN_FREE_RAM_MB} MB"
    exit 0
fi

mkdir -p -- "$MODEL_DIR" "$HERE/logs" "$HERE/logs/serve" "$HERE/secrets"
chmod 700 "$HERE/secrets"

KEY_FILE="$HERE/secrets/api.key"
if [ ! -f "$KEY_FILE" ]; then
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 32 > "$KEY_FILE"
    else
        python3 -c 'import secrets; print(secrets.token_hex(32))' > "$KEY_FILE"
    fi
    chmod 600 "$KEY_FILE"
    echo -e "   ${GREEN}[OK]${RESET} Created private API key: $KEY_FILE (chmod 600)"
else
    chmod 600 "$KEY_FILE"
    echo -e "   ${GREEN}[OK]${RESET} Keeping existing API key: $KEY_FILE"
fi

# Safe KEY=VALUE write (handles spaces/special chars in MODEL_DIR or MODEL_SPEC via single-quote escape)
python3 - "$HERE/config.env" "$LLAMA_BIN" "$MODEL_SPEC" "$MODEL_DIR" "$CTX_SIZE" "$PORT" "$BIND_HOST" "$GPU_TYPE" "$MACHINE_TYPE" "$THREADS" "$MAX_RAM_MB" "$MIN_FREE_RAM_MB" "$KV_Q8" "$CACHE_RAM_MB" <<'PY'
import sys
def sh_q(v):
    return "'" + str(v).replace("'", "'\"'\"'") + "'"
out, llama_bin, mspec, mdir, ctx, port, host, gtype, mtype, thr, maxram, minfree, kvq8, cram = sys.argv[1:15]
lines = [
    "# local-llm-suite (Linux) configuration — generated by setup.sh",
    f"LLAMA_BIN={sh_q(llama_bin or 'llama-server')}",
    f"MODEL_SPEC={sh_q(mspec)}",
    f"MODEL_DIR={sh_q(mdir)}",
    f"CTX_SIZE={sh_q(ctx)}",
    f"PORT={sh_q(port)}",
    f"BIND_HOST={sh_q(host)}",
    f"GPU_TYPE={sh_q(gtype)}",
    f"MACHINE_TYPE={sh_q(mtype)}",
    f"THREADS={sh_q(thr)}",
    f"MAX_RAM_MB={sh_q(maxram)}",
    f"MIN_FREE_RAM_MB={sh_q(minfree)}",
    f"KV_Q8={sh_q(kvq8)}",
    f"CACHE_RAM_MB={sh_q(cram)}",
    "THERMAL_SLOW_C=76",
    "THERMAL_PAUSE_C=82",
    "THERMAL_RESUME_C=74",
]
with open(out, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
PY

chmod +x "$HERE"/*.sh 2>/dev/null || true

echo ""
read -r -p "Create desktop app-menu shortcut ('Linux Local LLM Server')? [y/N]: " mk_desk
if [[ "${mk_desk:-N}" =~ ^[Yy]$ ]]; then
    APPS_DIR="${XDG_DATA_HOME:-${HOME:-}/.local/share}/applications"
    mkdir -p -- "$APPS_DIR"
    printf '[Desktop Entry]\nType=Application\nName=Linux Local LLM Server\nComment=Start or manage your local AI model server\nExec=bash "%s/llm-menu.sh"\nTerminal=true\nCategories=Development;Utility;\n' "$HERE" > "$APPS_DIR/linux-local-llm.desktop"
    echo -e "   ${GREEN}[OK]${RESET} Added shortcut: $APPS_DIR/linux-local-llm.desktop"
fi

echo ""
echo -e "${BOLD}${GREEN}============================================================${RESET}"
echo -e "${BOLD}${GREEN}   Setup Complete — Ready to Launch with ./start.sh         ${RESET}"
echo -e "${BOLD}${GREEN}============================================================${RESET}"
echo "  Profile        : $MACHINE_TYPE ($GPU_TYPE)"
echo "  RAM Safeguard  : max ${MAX_RAM_MB} MB commit, keep >= ${MIN_FREE_RAM_MB} MB free"
echo "  Model Storage  : $MODEL_DIR"
echo "  Private Key    : $KEY_FILE"
if [ "$BIND_HOST" = "0.0.0.0" ]; then
    LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || echo '127.0.0.1')"
    echo "  LAN Address    : http://${LAN_IP}:${PORT}"
    echo "  Firewall note  : sudo ufw allow ${PORT}/tcp   (if remote PCs can't reach it)"
fi
