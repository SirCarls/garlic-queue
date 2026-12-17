@echo off
rem garlic-queue without installing anything. Double-click this file to open the setup window.
rem From PowerShell in this folder:  .\garlic.bat doctor    .\garlic.bat ask "..."
rem (any garlic-queue command works the same way). Needs Python 3.11 or newer.
setlocal
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY (
    echo garlic-queue needs Python 3.11 or newer, and none was found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" on the first screen.
    pause
    exit /b 1
)
rem PYTHONPATH (not cd) so file names you give stay relative to the folder you are in.
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
if "%~1"=="" (
    %PY% -m garlic_queue setup
    if errorlevel 1 pause
    exit /b
)
%PY% -m garlic_queue %*
