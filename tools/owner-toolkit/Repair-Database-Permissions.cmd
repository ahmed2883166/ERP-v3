@echo off
chcp 65001 >nul
setlocal
set "HERE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%Repair-Database-Permissions.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo Repair finished with errors. Code: %RC%
) else (
  echo Repair finished successfully.
)
echo.
pause
exit /b %RC%
