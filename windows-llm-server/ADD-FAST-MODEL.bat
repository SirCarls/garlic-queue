@echo off
rem local-llm-suite: double-click to download the faster Qwen3.5 4B model (about 2.7 GB). Run normally, not as admin.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" -Profile Std4B
pause
