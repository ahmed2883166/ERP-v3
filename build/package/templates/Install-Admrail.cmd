@echo off
chcp 65001 >nul
rem تثبيت Admrail ERP v3 — دوسة واحدة، بلا أسئلة.
pushd "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-admrail.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo التثبيت توقف بكود %RC%. اقرأ الرسالة فوق.
    pause
) else (
    echo.
    echo تم التثبيت. شغّل البرنامج من Start-Admrail.cmd
    timeout /t 8 >nul
)
popd
