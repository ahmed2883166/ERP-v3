@echo off
rem One click: start the ERP (backend + frontend) and open the browser.
setlocal
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%~dp0Admrail-Owner-Toolkit.ps1" -StartServer
if errorlevel 1 (
  echo Could not start Admrail ERP v3. Open Start-Owner-Toolkit.cmd and press the diagnostics button.
  pause
)
