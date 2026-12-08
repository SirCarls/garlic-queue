@echo off
rem local-llm-suite: double-click to install (run normally, NOT as administrator)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0easy-setup.ps1"
pause
