#!/usr/bin/env bash
# The builder as a web page on this PC only (http://127.0.0.1:8787/). Run it as:  bash launch_webui.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
. "$DIR/launch_common.sh"
preflight
setup_runtime 0
exec "$ENV_DIR/bin/python" "$DIR/ps3_builder_web.py" "$@"
