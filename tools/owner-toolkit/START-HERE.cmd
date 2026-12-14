@echo off
chcp 65001 >nul
rem نقطة الدخول الوحيدة: دبل كليك على الملف ده وبس.
pushd "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Admrail-Owner-Toolkit.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo توقف البرنامج بكود %RC%. اقرأ الرسالة فوق واضغط أي زر للإغلاق.
    pause
)
popd
