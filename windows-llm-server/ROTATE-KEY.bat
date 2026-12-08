@echo off
rem local-llm-suite: double-click to replace the API key with a new one (the old key stops working). Run normally, not as admin.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0rotate-key.ps1"
pause
