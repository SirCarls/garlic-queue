@echo off
setlocal EnableExtensions
:: ==============================================================================
:: garlic-queue.bat — Portable, user-configurable Windows launcher for garlic-queue
:: ==============================================================================
:: Double-click to open the window, or run from PowerShell / Command Prompt:
::   garlic-queue.bat              Open the garlic-queue window (or custom monitor)
::   garlic-queue.bat app          Open the full garlic-queue window
::   garlic-queue.bat status       Quick text check of your queue
::   garlic-queue.bat where        Show where every file, folder, and setting lives
::   garlic-queue.bat setup        Guided setup for custom paths / key variable
::   garlic-queue.bat install      Create a Desktop shortcut (no admin needed)
::   garlic-queue.bat <command>    Pass any other command (ask, doctor, run, oracle...)
:: ==============================================================================

set "HERE=%~dp0"
if "%HERE:~-1%"=="\" set "HERE=%HERE:~0,-1%"
set "START_DIR=%CD%"
set "CONFIG_USER=%APPDATA%\garlic-queue\launcher.conf"
set "CONFIG_LOCAL=%HERE%\.garlic-launcher.conf"
set "ACTIVE_CONFIG="

call :load_conf "%CONFIG_USER%"
call :load_conf "%CONFIG_LOCAL%"

if not defined GARLIC_APP_DIR set "GARLIC_APP_DIR=%HERE%"
if not defined GARLIC_KEY_ENV set "GARLIC_KEY_ENV=GARLIC_QUEUE_API_KEY"
if not defined GARLIC_DEFAULT_CMD set "GARLIC_DEFAULT_CMD=app"

set "APP_SCRIPT=%GARLIC_APP_DIR%\garlic.bat"
set "CMD=%~1"
if "%CMD%"=="" set "CMD=%GARLIC_DEFAULT_CMD%"

if /I "%CMD%"=="app" (
    call :require_app || exit /b 1
    call "%APP_SCRIPT%"
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="monitor" (
    if defined GARLIC_MONITOR_CMD if exist "%GARLIC_MONITOR_CMD%" (
        call "%GARLIC_MONITOR_CMD%" monitor
        exit /b %ERRORLEVEL%
    )
    call :require_app || exit /b 1
    call "%APP_SCRIPT%" setup --tab Jobs
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="status" (
    call :require_app || exit /b 1
    call "%APP_SCRIPT%" list
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="where" (
    echo === garlic-queue: Where Everything Lives ===
    echo Launcher script : %~f0
    if defined ACTIVE_CONFIG (echo Launcher config : %ACTIVE_CONFIG%) else (echo Launcher config : ^(using defaults — run "garlic-queue.bat setup" to customize^))
    echo App folder      : %GARLIC_APP_DIR%
    echo App entrypoint  : %APP_SCRIPT%
    echo Settings file   : %GARLIC_APP_DIR%\settings.toml
    echo Data ^& logs     : %GARLIC_APP_DIR%\data\ ^(jobs\, reports\, logs\, slots\^)
    echo Key env var     : %GARLIC_KEY_ENV%
    exit /b 0
)
if /I "%CMD%"=="setup" goto :do_setup
if /I "%CMD%"=="configure" goto :do_setup
if /I "%CMD%"=="install" (
    call :require_app || exit /b 1
    call "%APP_SCRIPT%" shortcut
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="-h" goto :show_help
if /I "%CMD%"=="--help" goto :show_help
if /I "%CMD%"=="help" goto :show_help

call :require_app || exit /b 1
call "%APP_SCRIPT%" %*
exit /b %ERRORLEVEL%

:show_help
echo garlic-queue.bat — Portable launcher for garlic-queue
echo   garlic-queue.bat            Open the window
echo   garlic-queue.bat app        Open the full window (all tabs)
echo   garlic-queue.bat status     Quick text status of queued jobs
echo   garlic-queue.bat where      Show where every file and folder lives
echo   garlic-queue.bat setup      Configure custom folder or key variable
echo   garlic-queue.bat install    Create a Desktop shortcut
echo   garlic-queue.bat ask "..."  Pass any command through to garlic-queue
exit /b 0

:do_setup
echo === garlic-queue Launcher Setup (Windows) ===
echo Press Enter to accept any default shown in [brackets].
set "IN_APP="
set /p "IN_APP=Folder containing garlic.bat [%GARLIC_APP_DIR%]: "
if "%IN_APP%"=="" set "IN_APP=%GARLIC_APP_DIR%"
set "IN_KEY="
set /p "IN_KEY=API key environment variable name (NAME only, never the key) [%GARLIC_KEY_ENV%]: "
if "%IN_KEY%"=="" set "IN_KEY=%GARLIC_KEY_ENV%"
if not exist "%APPDATA%\garlic-queue" mkdir "%APPDATA%\garlic-queue"
(
    echo # Personal garlic-queue launcher configuration
    echo GARLIC_APP_DIR=%IN_APP%
    echo GARLIC_KEY_ENV=%IN_KEY%
    echo GARLIC_DEFAULT_CMD=app
) > "%CONFIG_USER%"
echo Saved launcher configuration to: %CONFIG_USER%
exit /b 0

:require_app
if exist "%APP_SCRIPT%" exit /b 0
echo garlic-queue.bat: couldn't find garlic.bat at "%APP_SCRIPT%" >&2
echo Run "garlic-queue.bat setup" to point this launcher at your garlic-queue folder. >&2
exit /b 1

:load_conf
if not exist "%~1" exit /b 0
set "ACTIVE_CONFIG=%~1"
for /f "usebackq tokens=1,* delims==" %%A in ("%~1") do (
    if /I "%%A"=="GARLIC_APP_DIR"      if not defined GARLIC_APP_DIR      set "GARLIC_APP_DIR=%%~B"
    if /I "%%A"=="GARLIC_MONITOR_CMD"  if not defined GARLIC_MONITOR_CMD  set "GARLIC_MONITOR_CMD=%%~B"
    if /I "%%A"=="GARLIC_KEY_ENV"      if not defined GARLIC_KEY_ENV      set "GARLIC_KEY_ENV=%%~B"
    if /I "%%A"=="GARLIC_DEFAULT_CMD"  if not defined GARLIC_DEFAULT_CMD  set "GARLIC_DEFAULT_CMD=%%~B"
)
exit /b 0
