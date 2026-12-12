@echo off
chcp 65001 >nul
setlocal
rem ERP-v3 — stops the running client program.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1" -Stop
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
