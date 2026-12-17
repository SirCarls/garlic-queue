@echo off
rem local-llm-suite: double-click to remove everything and put the PC back how it was.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -FilePath $env:ComSpec -ArgumentList ('/c ' + [char]34 + '%~f0' + [char]34) -Verb RunAs" & exit /b)
cd /d "%USERPROFILE%" & powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" & pause & exit /b
