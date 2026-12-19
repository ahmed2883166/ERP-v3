@echo off
rem The single entry point: double-click this file only.
rem Arabic UI and messages come from Admrail-Owner-Toolkit.ps1 (WinForms).
rem This .cmd stays ASCII: cmd.exe reads batch files in the console code page.
setlocal
chcp 65001 >nul
pushd "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -STA -File "%~dp0Admrail-Owner-Toolkit.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    pause
)
popd
exit /b %RC%
