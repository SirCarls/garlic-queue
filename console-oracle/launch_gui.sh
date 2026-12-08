#!/usr/bin/env bash
# The desktop builder. Run it as:  bash launch_gui.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
. "$DIR/launch_common.sh"
preflight
setup_runtime 1
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    fail "no desktop display found (are you on a remote terminal / SSH?)." \
         "Use the web version instead:  bash launch_webui.sh   then open http://127.0.0.1:8787/"
fi
exec "$ENV_DIR/bin/python" "$DIR/ps3_builder_gui.py" "$@"
