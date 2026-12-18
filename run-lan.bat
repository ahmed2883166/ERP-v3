@echo off
REM تشغيل ERP-v3 على الشبكة المحلية (Windows) — يستدعي سكربت PowerShell
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-lan.ps1"
pause
