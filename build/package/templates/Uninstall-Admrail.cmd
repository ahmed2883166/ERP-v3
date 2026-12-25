@echo off
rem Uninstall Admrail ERP v3 - program only by default, database untouched.
rem -DropDatabase also removes the database (you must type its name).
setlocal
chcp 65001 >nul
title Admrail ERP v3 - Uninstall
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall-admrail.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
