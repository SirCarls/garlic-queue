@echo off
rem local-llm-suite: double-click to turn the AI on with the fast Qwen3.5 4B model (laptop/iGPU friendly).
title local AI (Fast 4B)
cd /d "%~dp0"
echo Starting the Fast 4B model from "%~dp0"
if not exist "%~dp0start-llm.ps1" goto missing
if not exist "%~dp0common.ps1" goto missing
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-llm.ps1" -Profile Std4B -Lan -IdleSleepSeconds 0 -Mode instruct -Fast -AutoRelaunch
echo.
echo The AI is off (exit code %errorlevel%). Log saved in logs\last-start.log
pause
exit /b
:missing
echo [x] The suite's files are not next to this .bat file.
pause
exit /b 1
