@echo off
rem local-llm-suite: double-click to turn the AI on with the faster Qwen3.5 4B model. Close this window to turn it off.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-llm.ps1" -Profile Std4B -Lan -IdleSleepSeconds 0 -Mode instruct -Fast -AutoRelaunch
pause
