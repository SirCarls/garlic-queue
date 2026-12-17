#!/usr/bin/env bash
# ==============================================================================
# start.sh — Linux Local LLM Server with RAM, iGPU/GPU & Thermal Protection
# ==============================================================================
# Press Ctrl+C anytime to stop cleanly. Respects GARLIC_MASTER_OFF / SUITE_OFF.
# ==============================================================================

set -u
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
CONF="$HERE/config.env"
KEY_FILE="$HERE/secrets/api.key"
PID_FILE="$HERE/logs/server.pid"
SERVE_DIR="$HERE/logs/serve"
THERMAL_JSON="$HERE/logs/thermal.json"
SERVE_THERMAL="$SERVE_DIR/thermal.json"

BOLD="\033[1m"; GREEN="\033[32m"; YELLOW="\033[33m"; CYAN="\033[36m"; RED="\033[31m"; RESET="\033[0m"
[ -t 1 ] || { BOLD=""; GREEN=""; YELLOW=""; CYAN=""; RED=""; RESET=""; }

if [ "${GARLIC_MASTER_OFF:-0}" = "1" ] || [ "${GARLIC_SUITE_OFF:-0}" = "1" ] || \
   [ -f "$HERE/MASTER_OFF" ] || [ -f "$HERE/../SUITE_OFF.flag" ] || [ -f "$HERE/../data/MASTER_OFF" ]; then
    echo -e "${RED}[KILLSWITCH ON] Master Emergency OFF is active — refusing to start LLM server.${RESET}" >&2
    exit 3
fi

if [ ! -f "$CONF" ] && [ -f "$HERE/local_llm_manager.py" ] && command -v python3 >/dev/null 2>&1; then
    echo -e "${CYAN}Auto-selecting best local model for your hardware...${RESET}"
    python3 "$HERE/local_llm_manager.py" auto-select || true
fi

if [ ! -f "$CONF" ]; then
    echo -e "${YELLOW}[!] No config.env found yet. Launching guided setup...${RESET}"
    bash "$HERE/setup.sh" || exit 1
fi

# shellcheck disable=SC1090
source "$CONF"

export PATH="$HOME/.local/bin:$PATH"
LLAMA_CMD="${LLAMA_BIN:-llama-server}"
if ! command -v "$LLAMA_CMD" >/dev/null 2>&1 && [ ! -x "$LLAMA_CMD" ]; then
    echo -e "${RED}[FAIL] Couldn't find llama-server ($LLAMA_CMD). Run ./setup.sh first.${RESET}" >&2
    exit 1
fi

if [ ! -f "$KEY_FILE" ]; then
    echo -e "${RED}[FAIL] Missing $KEY_FILE. Run ./setup.sh or ./rotate-key.sh first.${RESET}" >&2
    exit 1
fi
API_KEY="$(tr -d '\r\n' < "$KEY_FILE")"

[ -n "${MODEL_DIR:-}" ] && mkdir -p -- "$MODEL_DIR" && export LLAMA_CACHE="$MODEL_DIR"
mkdir -p -- "$HERE/logs" "$SERVE_DIR"

# Pre-flight physical RAM check before starting
RAM_TOTAL_MB="$(awk '/^MemTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
RAM_AVAIL_MB="$(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
MIN_FREE="${MIN_FREE_RAM_MB:-1536}"
if [ "${RAM_AVAIL_MB:-0}" -gt 0 ] && [ "$RAM_AVAIL_MB" -lt "$MIN_FREE" ]; then
    echo -e "${YELLOW}[RAM WARN] Only ${RAM_AVAIL_MB} MB free RAM (recommended >= ${MIN_FREE} MB); clamping context <= 4096.${RESET}"
    [ "${CTX_SIZE:-4096}" -gt 4096 ] && CTX_SIZE=4096
fi

USE_GLK1="${USE_GLK1_BRIDGE:-1}"
GLK1_PORT="${GLK1_PORT:-8083}"
SERVER_PID=""
BRIDGE_PID=""
CLEANED=0

write_thermal_json() {
    local state="$1" gpu_t="$2" cpu_t="$3" pause_pct="$4" ram_used="$5" ram_tot="$6" ram_free="$7" vram_u="$8" vram_t="$9"
    local ts
    ts="$(date -Iseconds)"
    local json
    json="$(python3 -c '
import json, sys
s, gt, ct, pp, ru, rt, rf, vu, vt, gtype, mtype, ts = sys.argv[1:13]
def num(x):
    try:
        v = int(x); return None if v < 0 else v
    except Exception: return None
print(json.dumps({
    "state": s, "temp_c": num(gt), "cpu_temp_c": num(ct), "pause_pct": int(pp),
    "ram_used_mb": num(ru), "ram_total_mb": num(rt), "ram_free_mb": num(rf),
    "vram_used_mb": num(vu), "vram_total_mb": num(vt),
    "gpu_type": gtype, "machine_type": mtype, "updated": ts
}))
' "$state" "$gpu_t" "$cpu_t" "$pause_pct" "$ram_used" "$ram_tot" "$ram_free" "$vram_u" "$vram_t" "${GPU_TYPE:-cpu}" "${MACHINE_TYPE:-desktop_gpu}" "$ts" 2>/dev/null || true)"
    [ -n "$json" ] || return 0
    printf '%s\n' "$json" > "$THERMAL_JSON.tmp" && mv -f "$THERMAL_JSON.tmp" "$THERMAL_JSON"
    printf '%s\n' "$json" > "$SERVE_THERMAL.tmp" && mv -f "$SERVE_THERMAL.tmp" "$SERVE_THERMAL"
}

cleanup() {
    [ "$CLEANED" -eq 1 ] && return
    CLEANED=1
    echo ""
    if [ -n "$BRIDGE_PID" ] && kill -0 "$BRIDGE_PID" 2>/dev/null; then
        kill "$BRIDGE_PID" 2>/dev/null || true
    fi
    if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill -CONT "$SERVER_PID" 2>/dev/null || true
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
    write_thermal_json "stopped" -1 -1 100 0 "$RAM_TOTAL_MB" "$RAM_AVAIL_MB" -1 -1
    echo -e "${BOLD}${YELLOW}============================================================${RESET}"
    echo -e "${BOLD}${YELLOW}   [OFF] LLM SERVER IS STOPPED                              ${RESET}"
    echo -e "${BOLD}${YELLOW}============================================================${RESET}"
    exit 0
}
trap cleanup INT TERM EXIT

# Model arguments (space-safe paths!)
MODEL_ARGS=()
if [ -f "$MODEL_SPEC" ]; then
    MODEL_ARGS=(-m "$MODEL_SPEC")
else
    MODEL_ARGS=(-hf "$MODEL_SPEC")
fi

# Backend/GPU/RAM safety flags checked against llama-server --help
HELP_TXT="$("$LLAMA_CMD" --help 2>&1 || true)"
EXTRA_ARGS=()
if [ "${GPU_TYPE:-cpu}" != "cpu" ]; then
    EXTRA_ARGS+=(-ngl 99)
else
    EXTRA_ARGS+=(-ngl 0)
fi
[ -n "${THREADS:-}" ] && EXTRA_ARGS+=(-t "$THREADS")
[ "$USE_GLK1" = "1" ] && BIND_HOST="127.0.0.1"
MODEL_ALIAS="${MODEL_ALIAS:-local-llm}"
if echo "$HELP_TXT" | grep -q -- "--alias"; then
    EXTRA_ARGS+=(--alias "$MODEL_ALIAS")
fi
AUTH_ARGS=(--api-key "$API_KEY")
if echo "$HELP_TXT" | grep -q -- "--api-key-file"; then
    AUTH_ARGS=(--api-key-file "$KEY_FILE")
fi
if echo "$HELP_TXT" | grep -q -- "--cache-ram"; then
    EXTRA_ARGS+=(--cache-ram "${CACHE_RAM_MB:-0}")
fi
if [ "${KV_Q8:-0}" = "1" ] && echo "$HELP_TXT" | grep -q -- "-ctk"; then
    EXTRA_ARGS+=(-ctk q8_0 -ctv q8_0)
fi
if echo "$HELP_TXT" | grep -q -- "--path"; then
    EXTRA_ARGS+=(--path "$SERVE_DIR")
fi

LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || echo '127.0.0.1')"
DISPLAY_URL="http://${BIND_HOST}:${PORT}"
[ "$BIND_HOST" = "0.0.0.0" ] && DISPLAY_URL="http://${LAN_IP}:${PORT}  (local: http://127.0.0.1:${PORT})"

echo -e "${BOLD}${GREEN}============================================================${RESET}"
echo -e "${BOLD}${GREEN}   [ON] LINUX LOCAL LLM SERVER STARTING                     ${RESET}"
echo -e "${BOLD}${GREEN}============================================================${RESET}"
echo "  Address   : $DISPLAY_URL"
if [ "$USE_GLK1" = "1" ]; then
    echo "  GLK1 LAN  : glk1://${LAN_IP}:${GLK1_PORT} (Mutual-Auth AEAD Encrypted)"
fi
echo "  Profile   : ${MACHINE_TYPE:-desktop_gpu} (GPU: ${GPU_TYPE:-cpu})"
echo "  Model     : $MODEL_SPEC"
echo "  Model Dir : ${MODEL_DIR:-default cache}"
echo "  Context   : $CTX_SIZE tokens | Threads: ${THREADS:-auto}"
echo "  RAM Guard : warn < ${MIN_FREE} MB free (of ${RAM_TOTAL_MB} MB)"
echo "  API Key   : secrets/api.key (hidden)"
echo "  Stop      : Press Ctrl+C in this window (or engage Master Killswitch)"
echo ""

LOG_FILE="$HERE/logs/server-$(date +%Y%m%d-%H%M%S).log"
echo "  Log File  : $LOG_FILE"
echo ""

"$LLAMA_CMD" \
    "${MODEL_ARGS[@]}" \
    "${EXTRA_ARGS[@]}" \
    --host "$BIND_HOST" \
    --port "$PORT" \
    -c "$CTX_SIZE" \
    "${AUTH_ARGS[@]}" \
    >>"$LOG_FILE" 2>&1 &
SERVER_PID=$!
echo "$SERVER_PID" > "$PID_FILE"

if [ "$USE_GLK1" = "1" ] && [ -f "$HERE/local_llm_manager.py" ] && command -v python3 >/dev/null 2>&1; then
    python3 "$HERE/local_llm_manager.py" glk1-bridge --upstream "http://127.0.0.1:${PORT}" --port "$GLK1_PORT" >>"$LOG_FILE" 2>&1 &
    BRIDGE_PID=$!
fi

SLOW_C="${THERMAL_SLOW_C:-76}"
PAUSE_C="${THERMAL_PAUSE_C:-82}"
RESUME_C="${THERMAL_RESUME_C:-74}"
PAUSED=0

read_cpu_temp() {
    local best=-1 raw t
    for z in /sys/class/thermal/thermal_zone*/temp /sys/class/hwmon/hwmon*/temp*_input; do
        [ -r "$z" ] || continue
        raw="$(cat "$z" 2>/dev/null || true)"
        [[ "$raw" =~ ^[0-9]+$ ]] || continue
        [ "$raw" -gt 1000 ] && t=$(( raw / 1000 )) || t="$raw"
        if [ "$t" -ge 15 ] && [ "$t" -le 120 ] && [ "$t" -gt "$best" ]; then
            best="$t"
        fi
    done
    printf '%s' "$best"
}

while kill -0 "$SERVER_PID" 2>/dev/null; do
    # Honor live emergency killswitch immediately
    if [ "${GARLIC_MASTER_OFF:-0}" = "1" ] || [ "${GARLIC_SUITE_OFF:-0}" = "1" ] || \
       [ -f "$HERE/MASTER_OFF" ] || [ -f "$HERE/../SUITE_OFF.flag" ] || [ -f "$HERE/../data/MASTER_OFF" ]; then
        echo -e "\n${RED}[KILLSWITCH ON] Stopping LLM server immediately...${RESET}"
        exit 0
    fi

    GPU_T=-1; UTIL="n/a"; VU=-1; VT=-1
    CPU_T="$(read_cpu_temp)"
    RAM_FREE="$(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
    RAM_USED=$(( RAM_TOTAL_MB > RAM_FREE ? RAM_TOTAL_MB - RAM_FREE : 0 ))

    if command -v nvidia-smi >/dev/null 2>&1; then
        LINE="$(nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -n 1 || true)"
        if [ -n "$LINE" ]; then
            IFS=',' read -r t u mu mt <<< "$LINE"
            GPU_T="$(echo "$t" | xargs)"
            [[ "$GPU_T" =~ ^[0-9]+$ ]] || GPU_T=-1
            UTIL="$(echo "$u" | xargs)%"
            VU="$(echo "$mu" | xargs)"; VT="$(echo "$mt" | xargs)"
            [[ "$VU" =~ ^[0-9]+$ ]] || VU=-1
            [[ "$VT" =~ ^[0-9]+$ ]] || VT=-1
        fi
    fi

    EFF_T="$GPU_T"
    [ "$EFF_T" -lt 0 ] && [ "$CPU_T" -ge 0 ] && EFF_T="$CPU_T"

    STATE="full-speed"
    PAUSE_PCT=0

    # Pause if critically hot OR system RAM is critically low (< 600 MB free)
    if [ "$RAM_FREE" -gt 0 ] && [ "$RAM_FREE" -lt 600 ]; then
        if [ "$PAUSED" -eq 0 ]; then
            kill -STOP "$SERVER_PID" 2>/dev/null || true
            PAUSED=1
            echo -e "\n${RED}[RAM GUARD] Free RAM hit ${RAM_FREE} MB (< 600 MB). Pausing inference cleanly...${RESET}"
        fi
        STATE="stopped"
        PAUSE_PCT=100
    elif [ "$EFF_T" -ge 0 ]; then
        if [ "$PAUSED" -eq 0 ] && [ "$EFF_T" -ge "$PAUSE_C" ]; then
            kill -STOP "$SERVER_PID" 2>/dev/null || true
            PAUSED=1
            echo -e "\n${RED}[THERMAL GUARD] Temp hit ${EFF_T}C (>= ${PAUSE_C}C). Cooling down until <= ${RESUME_C}C...${RESET}"
        elif [ "$PAUSED" -eq 1 ] && [ "$EFF_T" -le "$RESUME_C" ] && { [ "$RAM_FREE" -eq 0 ] || [ "$RAM_FREE" -ge 1024 ]; }; then
            kill -CONT "$SERVER_PID" 2>/dev/null || true
            PAUSED=0
            echo -e "\n${GREEN}[THERMAL GUARD] Cooled to ${EFF_T}C (RAM free ${RAM_FREE} MB). Resuming server.${RESET}"
        fi
        if [ "$PAUSED" -eq 1 ]; then
            STATE="stopped"; PAUSE_PCT=100
        elif [ "$EFF_T" -ge "$SLOW_C" ]; then
            STATE="slowing"; PAUSE_PCT=35
        fi
    fi

    write_thermal_json "$STATE" "$GPU_T" "$CPU_T" "$PAUSE_PCT" "$RAM_USED" "$RAM_TOTAL_MB" "$RAM_FREE" "$VU" "$VT"

    T_TXT=$([ "$GPU_T" -ge 0 ] && echo "GPU:${GPU_T}C" || ([ "$CPU_T" -ge 0 ] && echo "CPU:${CPU_T}C" || echo "Temp:n/a"))
    V_TXT=$([ "$VT" -gt 0 ] && echo "VRAM:${VU}/${VT}MB" || echo "VRAM:shared")
    printf "\r  [LIVE] %-10s | %-9s | %-15s | RAM free:%5s MB | Load:%-4s" \
        "$STATE" "$T_TXT" "$V_TXT" "$RAM_FREE" "$UTIL"
    sleep 3
done

echo ""
echo -e "${RED}[FAIL] llama-server exited unexpectedly. Last log lines ($LOG_FILE):${RESET}"
tail -n 15 "$LOG_FILE" 2>/dev/null || true
