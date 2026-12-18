# تشغيل ERP-v3 على الشبكة المحلية (Windows) — Docker Compose
# الاستخدام: كليك يمين ← Run with PowerShell، أو: .\run-lan.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "Docker غير مثبّت على هذا الجهاز. ثبّت Docker Desktop أولًا: https://www.docker.com/products/docker-desktop/"
    exit 1
}
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "اتعمل ملف .env. اضبط كلمة سر PostgreSQL والمفاتيح وإعدادات LAN فيه، ثم شغّل السكربت تاني."
    exit 1
}

Write-Host "بدء تشغيل ERP-v3 على الشبكة المحلية... (أول مرة تبني الصور وقد تستغرق دقائق)"
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# انتظار جاهزية الواجهة (حتى 120 ثانية)
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    docker compose exec -T web wget -q --spider http://127.0.0.1/api/modules/activities/
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
    Start-Sleep -Seconds 2
}
Write-Host ""
if ($ready) {
    Write-Host "النظام يعمل على الشبكة المحلية:"
    Write-Host "  العنوان الافتراضي عند الربط المحلي: http://localhost/"
    Write-Host "  لأجهزة الشبكة: استخدم العنوان المسموح به في LAN_ALLOWED_HOSTS بعد ضبط LAN_WEB_BIND في .env."
} else {
    Write-Host "التشغيل بدأ لكن الواجهة لم ترد بعد — جرّب http://localhost/ بعد دقيقة،"
    Write-Host "أو راجع السجلات: docker compose logs -f"
}
