@echo off
setlocal EnableExtensions
:: ==============================================================================
:: tools\run_workflow_checks.bat — One-command setup & verification for
:: garlic-queue's opt-in workflow layer (Windows).
::
:: Usage:
::   tools\run_workflow_checks.bat          Wire hooks + run all checks
::   tools\run_workflow_checks.bat --check  Read-only checks only (no edits)
:: ==============================================================================

for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%" || exit /b 1

where py >nul 2>&1 && (set "PY=py -3") || (set "PY=python")

echo === 1. Opt-in workflow hooks ===
if /I "%~1"=="--check" (
    %PY% tools\wire_workflow_hooks.py --dry-run || exit /b 1
) else (
    %PY% tools\wire_workflow_hooks.py || exit /b 1
)

echo.
echo === 2. Workflow unit tests ===
%PY% -m unittest discover -s tests -p "test_workflow*.py" -v || exit /b 1
%PY% -m unittest -v tests\test_wire_workflow_hooks.py || exit /b 1

echo.
echo === 3. Seeded workflow regression suite ===
%PY% tools\workflow_regression.py || exit /b 1

echo.
echo === 4. Read-only /next-step advisor ===
%PY% -m garlic_queue.next_step --app-dir "%ROOT%" || exit /b 1

echo.
echo [OK] All garlic-queue workflow checks passed.
exit /b 0
