# تشغيل ERP-v3 على الشبكة المحلية (Windows) — Docker Compose
# الاستخدام: كليك يمين ← Run with PowerShell، أو: .\run-lan.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "Docker غير مثبّت على هذا الجهاز. ثبّت Docker Desktop أولًا: https://www.docker.com/products/docker-desktop/"
    exit 1
}
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }

# عناوين IP المحلية للسيرفر (كلها صالحة للاتصال من الشبكة)
$ips = Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -ExpandProperty IPAddress -Unique

Write-Host "بدء تشغيل ERP-v3 على الشبكة المحلية... (أول مرة تبني الصور وقد تستغرق دقائق)"
docker compose up -d --build

# انتظار جاهزية الواجهة (حتى 120 ثانية)
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "http://localhost/api/modules/activities/" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch { Start-Sleep -Seconds 2 }
}
Write-Host ""
if ($ready) {
    Write-Host "النظام يعمل على الشبكة المحلية:"
    Write-Host "  من هذا الجهاز: http://localhost/"
    foreach ($ip in $ips) { Write-Host "  من أي جهاز على نفس الشبكة: http://$ip/" }
    Write-Host "افتح الرابط في المتصفح من أي جهاز على نفس الشبكة — لا حاجة للإنترنت."
    Start-Process "http://localhost/"
} else {
    Write-Host "التشغيل بدأ لكن الواجهة لم ترد بعد — جرّب http://localhost/ بعد دقيقة،"
    Write-Host "أو راجع السجلات: docker compose logs -f"
}
