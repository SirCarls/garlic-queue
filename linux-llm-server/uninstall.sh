#!/usr/bin/env bash
# ==============================================================================
# uninstall.sh — Cleanly remove generated config, keys, logs, models & shortcuts
# ==============================================================================

set -u
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

echo "=== Uninstall Linux Local LLM Server ==="
echo "This will stop the server (if running) and remove:"
echo "  - $HERE/config.env"
echo "  - $HERE/secrets/"
echo "  - $HERE/logs/"
echo "  - $HERE/models/"
echo "  - ~/.local/share/applications/linux-local-llm.desktop (if installed)"
echo ""
read -r -p "Type DELETE to confirm (anything else cancels): " confirm
if [ "$confirm" != "DELETE" ]; then
    echo "Cancelled. Nothing was deleted."
    exit 0
fi

if [ -f "$HERE/logs/server.pid" ]; then
    PID="$(tr -d '\r\n' < "$HERE/logs/server.pid" 2>/dev/null || true)"
    [ -n "$PID" ] && kill "$PID" 2>/dev/null || true
fi

rm -rf "$HERE/config.env" "$HERE/secrets" "$HERE/logs" "$HERE/models"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/linux-local-llm.desktop"

echo "Done. All suite-generated files and shortcuts have been removed."
