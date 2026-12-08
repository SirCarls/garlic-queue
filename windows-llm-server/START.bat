@echo off
rem local-llm-suite: double-click to turn the AI on (uses the model BENCH.bat picked). Close this window (or Ctrl+C) to turn it off.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-llm.ps1" -UseBest -Lan -IdleSleepSeconds 0 -Mode instruct -Fast -AutoRelaunch
pause
