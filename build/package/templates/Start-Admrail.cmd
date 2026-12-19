@echo off
rem Admrail ERP v3 - the client single run file.
rem One click: licence check, database update, server, browser on 127.0.0.1.
rem Do not close this window while working - closing it stops the program.
rem Arabic messages are printed by start-admrail.ps1 (UTF-8 with BOM).
rem This .cmd stays ASCII: cmd.exe reads batch files in the console code page.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-admrail.ps1" %*
set "ERP_EXIT=%ERRORLEVEL%"
if not "%ERP_EXIT%"=="0" (
    echo.
    pause
    exit /b %ERP_EXIT%
)
exit /b 0
