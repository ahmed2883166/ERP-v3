@echo off
rem Admrail ERP v3 - one-click installer.
rem Arabic messages are printed by install-admrail.ps1 (UTF-8 with BOM).
rem This .cmd stays ASCII: cmd.exe reads batch files in the console code page.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-admrail.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    pause
) else (
    timeout /t 8 >nul
)
exit /b %RC%
