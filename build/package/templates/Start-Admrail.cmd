@echo off
rem ============================================================
rem  Admrail ERP v3 - ملف التشغيل الوحيد للعميل
rem  دوسة واحدة (أو دبل كليك): يفحص الترخيص، يحدّث قاعدة البيانات،
rem  يشغّل البرنامج، ويفتح المتصفح على 127.0.0.1.
rem  لا تغلق هذه النافذة أثناء العمل - إغلاقها يوقف البرنامج.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-admrail.ps1" %*
set "ERP_EXIT=%ERRORLEVEL%"
if not "%ERP_EXIT%"=="0" (
    echo.
    echo توقف التشغيل. راجع الرسالة أعلاه، وسجل التشغيل في مجلد logs.
    pause
    exit /b %ERP_EXIT%
)
exit /b 0
