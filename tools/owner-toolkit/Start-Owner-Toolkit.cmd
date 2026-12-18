@echo off
setlocal
title Admrail ERP v3 - Owner Toolkit
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -STA -File "%~dp0Admrail-Owner-Toolkit.ps1"
if errorlevel 1 (
  echo.
  echo The Owner Toolkit stopped. See the message above and the logs folder.
  pause
)
