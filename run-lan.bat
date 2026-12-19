@echo off
REM Run ERP-v3 on the local network (Windows) - calls the PowerShell script.
REM Arabic messages are printed by run-lan.ps1 (UTF-8 with BOM).
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-lan.ps1"
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
