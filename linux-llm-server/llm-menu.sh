#!/usr/bin/env bash
# ==============================================================================
# llm-menu.sh — Super user-friendly menu for your Linux Local LLM Server
# ==============================================================================
# Run this if you don't want to remember any commands:
#     ./llm-menu.sh
# ==============================================================================

set -u
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

# Colors (disabled cleanly if not a TTY)
if [ -t 1 ]; then
    BOLD="\033[1m"; GREEN="\033[32m"; YELLOW="\033[33m"; CYAN="\033[36m"; RED="\033[31m"; RESET="\033[0m"
else
    BOLD=""; GREEN=""; YELLOW=""; CYAN=""; RED=""; RESET=""
fi

while true; do
    echo ""
    echo -e "${BOLD}${CYAN}======================================================${RESET}"
    echo -e "${BOLD}${CYAN}         Linux Local LLM Server — Easy Menu           ${RESET}"
    echo -e "${BOLD}${CYAN}======================================================${RESET}"
    bash "$HERE/status.sh" --brief 2>/dev/null || true
    if [ -f "$HERE/SUITE_OFF.flag" ] || [ -f "$HERE/../SUITE_OFF.flag" ] || [ -f "$HERE/../GARLIC_MASTER_OFF" ]; then
        echo -e "${RED}  [KILL] Master Killswitch flag is ACTIVE — start is blocked until cleared.${RESET}"
    fi
    echo ""
    echo "  1) First-time Setup (RAM/GPU/iGPU/CPU detect, model folder, API key)"
    echo "  2) Start LLM Server (RAM ceiling + GPU/CPU thermal governor)"
    echo "  3) Check Server Status (ON/COOL/RAM/KILL, URL, GPU temp, free RAM)"
    echo "  4) Run 10-Question Benchmark (saves CSV in logs/)"
    echo "  5) Rotate API Key (makes a brand-new secrets/api.key)"
    echo "  6) Toggle Master Killswitch (engage / clear SUITE_OFF.flag)"
    echo "  7) Uninstall / Clean Up (reversible, asks for confirmation)"
    echo "  0) Quit"
    echo ""
    read -r -p "Choose an option [0-7]: " choice
    case "$choice" in
        1) bash "$HERE/setup.sh" ;;
        2) bash "$HERE/start.sh" ;;
        3) bash "$HERE/status.sh" ;;
        4) bash "$HERE/bench.sh" ;;
        5) bash "$HERE/rotate-key.sh" ;;
        6)
            if [ -f "$HERE/SUITE_OFF.flag" ]; then
                rm -f "$HERE/SUITE_OFF.flag"
                echo -e "${GREEN}[ON] Cleared $HERE/SUITE_OFF.flag${RESET}"
            else
                printf '{"status":"OFF","reason":"Engaged via llm-menu.sh"}\n' > "$HERE/SUITE_OFF.flag"
                echo -e "${RED}[KILL] Created $HERE/SUITE_OFF.flag (server startup blocked & running server stops)${RESET}"
            fi
            ;;
        7) bash "$HERE/uninstall.sh" ;;
        0|q|Q) echo "Bye!"; exit 0 ;;
        *) echo -e "${YELLOW}Please enter a number from 0 to 7.${RESET}" ;;
    esac
done
