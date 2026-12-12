@echo off
chcp 65001 >nul
setlocal
rem ERP-v3 — one-click client launcher. All logic lives in launcher.ps1.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
