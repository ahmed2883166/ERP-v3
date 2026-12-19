@echo off
rem Check package fingerprint - no Python needed. Result shows in this window.
setlocal
chcp 65001 >nul
title Admrail ERP v3 - Check package fingerprint
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Check-Package.ps1"
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
