# إيقاف ERP-v3 على الشبكة المحلية (Windows) — يوقف الحاويات ويبقي البيانات
# الاستخدام: .\stop-lan.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
docker compose down
Write-Host "تم إيقاف النظام. البيانات محفوظة (volume pgdata) وستعود عند التشغيل مجددًا."
