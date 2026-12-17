@echo off
rem local-llm-suite: double-click to turn the AI on (uses the model BENCH.bat picked). Close this window (or Ctrl+C) to turn it off.
title local AI
cd /d "%~dp0"
echo Starting the local AI from "%~dp0"
echo This window stays open while the AI is on. Close it (or press Ctrl+C) to turn it off.
echo.
if not exist "%~dp0start-llm.ps1" goto missing
if not exist "%~dp0common.ps1" goto missing
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-llm.ps1" -UseBest -Lan -IdleSleepSeconds 0 -Mode instruct -Fast -AutoRelaunch
echo.
echo The AI is off (exit code %errorlevel%). Log saved in logs\last-start.log
pause
exit /b
:missing
echo [x] The suite's files are not next to this .bat file.
echo     Keep all files from windows-llm-server together and run START.bat from that folder.
pause
exit /b 1
