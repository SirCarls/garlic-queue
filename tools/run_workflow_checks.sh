#!/usr/bin/env bash
# ==============================================================================
# tools/run_workflow_checks.sh — One-command setup & verification for
# garlic-queue's opt-in workflow layer (Linux / macOS / WSL).
#
# Runs:
#   1. Idempotent local hook wirer (wires opt-in helpers into queue.py & cli.py)
#   2. All opt-in workflow unit tests (27 tests, including raw-math passthrough)
#   3. 6-case seeded regression suite (VMX128, carry, x87, PS3, raw-math)
#   4. Read-only /next-step workspace advisor
#
# Usage:
#   ./tools/run_workflow_checks.sh             # wire hooks + run all checks
#   ./tools/run_workflow_checks.sh --check     # read-only checks only (no edits)
# ==============================================================================
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
CHECK_ONLY=0
if [ "${1:-}" = "--check" ]; then
    CHECK_ONLY=1
fi

echo "=== 1. Opt-in workflow hooks ==="
if [ "$CHECK_ONLY" -eq 1 ]; then
    "$PYTHON" tools/wire_workflow_hooks.py --dry-run
else
    "$PYTHON" tools/wire_workflow_hooks.py
fi

echo ""
echo "=== 2. Workflow unit tests ==="
"$PYTHON" -m unittest discover -s tests -p "test_workflow*.py" -v
"$PYTHON" -m unittest -v tests/test_wire_workflow_hooks.py

echo ""
echo "=== 3. Seeded workflow regression suite ==="
"$PYTHON" tools/workflow_regression.py

echo ""
echo "=== 4. Read-only /next-step advisor ==="
"$PYTHON" -m garlic_queue.next_step --app-dir "$ROOT"

echo ""
echo "[OK] All garlic-queue workflow checks passed."
