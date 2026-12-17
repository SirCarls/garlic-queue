#!/usr/bin/env bash
# ==============================================================================
# status.sh — Read-only status check (LLM, RAM, VRAM/iGPU, Thermal, LAN IP)
# ==============================================================================

set -u
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PID_FILE="$HERE/logs/server.pid"
CONF="$HERE/config.env"
THERMAL_JSON="$HERE/logs/thermal.json"
BRIEF=0
[ "${1:-}" = "--brief" ] && BRIEF=1

BOLD="\033[1m"; GREEN="\033[32m"; YELLOW="\033[33m"; CYAN="\033[36m"; RED="\033[31m"; RESET="\033[0m"
[ -t 1 ] || { BOLD=""; GREEN=""; YELLOW=""; CYAN=""; RED=""; RESET=""; }

RUNNING=0
PID=""
if [ -f "$PID_FILE" ]; then
    PID="$(tr -d '\r\n' < "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        RUNNING=1
    fi
fi

if [ "$RUNNING" -eq 1 ]; then
    echo -e "  Status  : ${BOLD}${GREEN}● [ON] LLM Running${RESET} (PID $PID)"
else
    echo -e "  Status  : ${BOLD}${YELLOW}○ [OFF] LLM Stopped${RESET}"
fi

[ "$BRIEF" -eq 1 ] && exit 0

if [ -f "$CONF" ]; then
    # shellcheck disable=SC1090
    source "$CONF"
    LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || echo '127.0.0.1')"
    echo "  Profile : ${MACHINE_TYPE:-desktop_gpu} (GPU: ${GPU_TYPE:-cpu})"
    echo "  Model   : ${MODEL_SPEC:-not set}"
    echo "  Folder  : ${MODEL_DIR:-$HERE/models}"
    echo "  Address : http://${LAN_IP}:${PORT:-8080}  (bind: ${BIND_HOST:-127.0.0.1})"
    echo "  Context : ${CTX_SIZE:-8192} tokens | RAM Guard min free: ${MIN_FREE_RAM_MB:-2048} MB"
else
    echo "  Config  : Not set up yet (run ./setup.sh)"
fi

RAM_FREE="$(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
RAM_TOT="$(awk '/^MemTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
echo "  RAM     : ${RAM_FREE} MB free of ${RAM_TOT} MB total"

if command -v nvidia-smi >/dev/null 2>&1; then
    TEMP="$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>/dev/null | head -n 1 | xargs || true)"
    [ -n "$TEMP" ] && echo "  GPU Temp: ${TEMP}C"
fi
[ -f "$THERMAL_JSON" ] && echo "  Thermal : $(cat "$THERMAL_JSON" 2>/dev/null)"
