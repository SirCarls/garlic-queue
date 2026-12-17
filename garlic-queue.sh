#!/usr/bin/env bash
# ==============================================================================
# garlic-queue.sh — Portable, zero-personal-info launcher for Linux & macOS
# ==============================================================================
# Defaults to unified Dark Theme, low-memory UI overhaul, and full subcommand
# routing from ANY working directory (including space-containing paths & symlinks).
#
# Personal overrides live strictly in ~/.config/garlic-queue/launcher.conf
# (never hardcoded here, never sourced via eval).
# ==============================================================================
set -euo pipefail

resolve_script_dir() {
    local src="$1"
    while [ -L "$src" ]; do
        local dir
        dir="$(cd -P "$(dirname "$src")" >/dev/null 2>&1 && pwd)"
        src="$(readlink "$src")"
        [[ "$src" != /* ]] && src="$dir/$src"
    done
    cd -P "$(dirname "$src")" >/dev/null 2>&1 && pwd
}

START_DIR="$(pwd)"
HERE="$(resolve_script_dir "${BASH_SOURCE[0]}")"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/garlic-queue"
CONFIG_USER="$CONFIG_DIR/launcher.conf"
CONFIG_LOCAL="$HERE/.garlic-launcher.conf"
ACTIVE_CONFIG=""

GARLIC_APP_DIR="${GARLIC_APP_DIR:-}"
GARLIC_KEY_ENV="${GARLIC_KEY_ENV:-}"
GARLIC_DEFAULT_CMD="${GARLIC_DEFAULT_CMD:-}"
GARLIC_THEME="${GARLIC_THEME:-dark}"

load_conf_safely() {
    local file="$1"
    [ -f "$file" ] || return 0
    ACTIVE_CONFIG="$file"
    while IFS= read -r raw || [ -n "$raw" ]; do
        raw="${raw%$'\r'}"
        [[ -z "$raw" || "$raw" =~ ^[[:space:]]*# ]] && continue
        local key="${raw%%=*}"
        local val="${raw#*=}"
        key="$(printf '%s' "$key" | tr -d '[:space:]')"
        val="${val#\"}"
        val="${val%\"}"
        val="${val#\'}"
        val="${val%\'}"
        case "$key" in
            GARLIC_APP_DIR)     [ -z "$GARLIC_APP_DIR" ] && GARLIC_APP_DIR="$val" ;;
            GARLIC_KEY_ENV)     [ -z "$GARLIC_KEY_ENV" ] && GARLIC_KEY_ENV="$val" ;;
            GARLIC_DEFAULT_CMD) [ -z "$GARLIC_DEFAULT_CMD" ] && GARLIC_DEFAULT_CMD="$val" ;;
            GARLIC_THEME)       [ -n "$val" ] && GARLIC_THEME="$val" ;;
        esac
    done < "$file"
}

load_conf_safely "$CONFIG_USER"
load_conf_safely "$CONFIG_LOCAL"

[ -z "$GARLIC_APP_DIR" ] && GARLIC_APP_DIR="$HERE"
[ -z "$GARLIC_KEY_ENV" ] && GARLIC_KEY_ENV="GARLIC_QUEUE_API_KEY"
[ -z "$GARLIC_DEFAULT_CMD" ] && GARLIC_DEFAULT_CMD="app"

export GARLIC_QUEUE_HOME="${GARLIC_QUEUE_HOME:-$GARLIC_APP_DIR}"

find_python() {
    local cand
    for cand in python3 python; do
        if command -v "$cand" >/dev/null 2>&1; then
            printf '%s' "$cand"
            return 0
        fi
    done
    echo "garlic-queue.sh: Python 3.11+ not found on PATH." >&2
    return 1
}

run_garlic_py() {
    local py
    py="$(find_python)" || return 1
    if [ -f "$GARLIC_APP_DIR/garlic.sh" ]; then
        cd "$START_DIR"
        exec sh "$GARLIC_APP_DIR/garlic.sh" "$@"
    fi
    cd "$START_DIR"
    PYTHONPATH="$GARLIC_APP_DIR${PYTHONPATH:+:$PYTHONPATH}" exec "$py" -m garlic_queue "$@"
}

theme_flag() {
    if [ "${GARLIC_THEME:-dark}" = "light" ]; then
        printf '%s' "--light"
    else
        printf '%s' "--dark"
    fi
}

show_help() {
    cat <<'EOF'
garlic-queue.sh — Portable Dark-Mode Launcher for garlic-queue

Usage:
  ./garlic-queue.sh                     Open the Dark-Mode desktop window
  ./garlic-queue.sh app [args...]       Open the desktop window (forwards args, e.g. --light, --tab Queue)
  ./garlic-queue.sh dashboard           Open directly on Fleet Dashboard & Killswitch
  ./garlic-queue.sh ask [question...]   Open Ask tab (or ask a question from CLI if text given)
  ./garlic-queue.sh queue               Open the Queue (Jobs) tab
  ./garlic-queue.sh consoles            Open the unified Dark-Mode Consoles & Homebrew Studio
  ./garlic-queue.sh ps4-pkg             Open the 1-button PS4 Custom PKG & GoldHEN FTP Builder
  ./garlic-queue.sh ps4-switch          Open the PS4 Custom Fork (GRLCCST01) Model Switcher
  ./garlic-queue.sh modules             List all built-in & drop-in OOP modules and MCP tools
  ./garlic-queue.sh fleet [args...]     Show live fleet / thermal / oracle status
  ./garlic-queue.sh status              Read-only queue summary
  ./garlic-queue.sh where               Show exact resolved paths (settings, data, keys, modules)
  ./garlic-queue.sh setup               Interactive launcher config wizard (~/.config/garlic-queue/launcher.conf)
  ./garlic-queue.sh install             Install ~/.local/bin/garlic-queue symlink + app shortcut
  ./garlic-queue.sh uninstall           Remove installed symlink & app shortcut (keeps all user data)
  ./garlic-queue.sh <cmd> [args...]     Pass any other garlic-queue command (doctor, connect, run, oracle, mcp...)
EOF
}

cmd_where() {
    echo "=== garlic-queue: Where Everything Lives ==="
    echo "Launcher script : $HERE/$(basename "${BASH_SOURCE[0]}")"
    if [ -n "$ACTIVE_CONFIG" ]; then
        echo "Launcher config : $ACTIVE_CONFIG"
    else
        echo "Launcher config : (defaults — run './garlic-queue.sh setup' to customize)"
    fi
    echo "App folder      : $GARLIC_APP_DIR"
    echo "Theme default   : $GARLIC_THEME"
    echo "Settings file   : $GARLIC_APP_DIR/settings.toml"
    echo "Data & logs     : $GARLIC_APP_DIR/data/ (jobs/, reports/, logs/, slots/)"
    echo "Drop-in modules : $GARLIC_APP_DIR/modules/ and $GARLIC_APP_DIR/garlic_queue/builtin_modules/"
    echo "Private keys    : $CONFIG_DIR/keys/ (0600, outside app folder)"
    echo "Key env var     : $GARLIC_KEY_ENV"
}

cmd_setup() {
    echo "=== garlic-queue Launcher Setup ==="
    echo "Press Enter to accept the default shown in [brackets]."
    local in_app in_key in_theme
    read -r -p "App folder [$GARLIC_APP_DIR]: " in_app || true
    in_app="${in_app:-$GARLIC_APP_DIR}"
    read -r -p "API key env var NAME (never the key) [$GARLIC_KEY_ENV]: " in_key || true
    in_key="${in_key:-$GARLIC_KEY_ENV}"
    read -r -p "Default GUI theme (dark/light) [$GARLIC_THEME]: " in_theme || true
    in_theme="${in_theme:-$GARLIC_THEME}"
    mkdir -p "$CONFIG_DIR"
    chmod 700 "$CONFIG_DIR" 2>/dev/null || true
    cat > "$CONFIG_USER" <<EOF
# Personal garlic-queue launcher configuration (never committed)
GARLIC_APP_DIR="$in_app"
GARLIC_KEY_ENV="$in_key"
GARLIC_DEFAULT_CMD="app"
GARLIC_THEME="$in_theme"
EOF
    chmod 600 "$CONFIG_USER" 2>/dev/null || true
    echo "Saved launcher configuration to: $CONFIG_USER"
}

cmd_install() {
    local bin_dir="$HOME/.local/bin"
    mkdir -p "$bin_dir"
    ln -sf "$HERE/$(basename "${BASH_SOURCE[0]}")" "$bin_dir/garlic-queue"
    echo "Installed CLI symlink: $bin_dir/garlic-queue -> $HERE/$(basename "${BASH_SOURCE[0]}")"
    run_garlic_py shortcut || true
}

cmd_uninstall() {
    local link="$HOME/.local/bin/garlic-queue"
    [ -L "$link" ] && rm -f "$link" && echo "Removed $link"
    local desktop="${XDG_DATA_HOME:-$HOME/.local/share}/applications/garlic-queue.desktop"
    [ -f "$desktop" ] && rm -f "$desktop" && echo "Removed $desktop"
    echo "Uninstall complete (settings, jobs, reports, and keys were kept untouched)."
}

CMD="${1:-$GARLIC_DEFAULT_CMD}"
if [ $# -gt 0 ]; then
    shift
fi

case "$CMD" in
    -h|--help|help)
        show_help
        ;;
    where)
        cmd_where
        ;;
    setup|configure)
        cmd_setup
        ;;
    install)
        cmd_install
        ;;
    uninstall)
        cmd_uninstall
        ;;
    app)
        if [ $# -eq 0 ]; then
            run_garlic_py setup "$(theme_flag)"
        else
            run_garlic_py setup "$@"
        fi
        ;;
    dashboard)
        run_garlic_py setup "$(theme_flag)" --tab Dashboard "$@"
        ;;
    queue|jobs)
        run_garlic_py setup "$(theme_flag)" --tab Queue "$@"
        ;;
    consoles|console-studio|homebrew)
        run_garlic_py setup "$(theme_flag)" --tab Consoles "$@"
        ;;
    ask)
        if [ $# -eq 0 ]; then
            run_garlic_py setup "$(theme_flag)" --tab Ask
        else
            run_garlic_py ask "$@"
        fi
        ;;
    ps4-pkg)
        py="$(find_python)"
        cd "$START_DIR"
        PYTHONPATH="$GARLIC_APP_DIR${PYTHONPATH:+:$PYTHONPATH}" exec "$py" -m garlic_queue.ps4_pkg_creator_gui "$@"
        ;;
    ps4-switch)
        py="$(find_python)"
        cd "$START_DIR"
        if [ -f "$GARLIC_APP_DIR/garlic_suite/gui/ps4_model_switcher_gui.py" ]; then
            PYTHONPATH="$GARLIC_APP_DIR${PYTHONPATH:+:$PYTHONPATH}" exec "$py" "$GARLIC_APP_DIR/garlic_suite/gui/ps4_model_switcher_gui.py" "$@"
        else
            run_garlic_py setup "$(theme_flag)" --tab Models "$@"
        fi
        ;;
    status)
        run_garlic_py list "$@"
        ;;
    fleet)
        run_garlic_py fleet --offline "$@"
        ;;
    killswitch)
        run_garlic_py killswitch "$@"
        ;;
    *)
        run_garlic_py "$CMD" "$@"
        ;;
esac
