@echo off
rem local-llm-suite: double-click to test which model is best on this PC (hands-off, about 1-2 hours).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bench.ps1"
pause
