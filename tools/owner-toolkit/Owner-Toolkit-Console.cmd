@echo off
rem Owner Toolkit - console fallback (no WinForms). Arabic numbered menu.
setlocal
chcp 65001 >nul
title Admrail ERP v3 - Owner Toolkit (console)
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Admrail-Console.ps1"
if errorlevel 1 (
  echo.
  echo The console toolkit stopped. See the message above.
  pause
)
