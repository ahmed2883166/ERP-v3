@echo off
rem One click: stop the ERP (backend + frontend). Data is kept.
setlocal
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%~dp0Admrail-Owner-Toolkit.ps1" -StopServer
echo Admrail ERP v3 stopped. Data is kept.
timeout /t 3 >nul
