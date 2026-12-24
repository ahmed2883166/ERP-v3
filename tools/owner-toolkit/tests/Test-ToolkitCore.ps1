#requires -Version 5.1
# ============================================================================
# اختبارات الأداة: الأجزاء التي لا تحتاج ويندوز (قراءة/كتابة .env، الأسرار،
# تحليل DATABASE_URL، تشغيل الأوامر، المنافذ).
# التشغيل:  powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitCore.ps1
# (تعمل أيضًا على PowerShell 7 على لينكس — لا تلمس خدمات ويندوز)
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        $result = & $Condition
        if ($result -eq $true) {
            Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green
        } else {
            $script:Failures++
            Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red
        }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("toolkit-test-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

try {
    Write-Host "1) قراءة وكتابة ملف .env"
    $envPath = Join-Path $tempRoot ".env"
    @(
        "# تعليق يجب أن يبقى",
        "DEBUG=true",
        "SECRET_KEY=old-value",
        "POSTGRES_DB=erp_v3"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8

    $parsed = Read-EnvFile -Path $envPath
    Check "يقرأ DEBUG" { $parsed['DEBUG'] -eq "true" }
    Check "يقرأ POSTGRES_DB" { $parsed['POSTGRES_DB'] -eq "erp_v3" }

    Set-EnvValues -Path $envPath -Values ([ordered]@{ SECRET_KEY = "new-value"; BACKUP_ENCRYPTION_KEY = "k1" })
    $after = Read-EnvFile -Path $envPath
    $raw = Get-Content -LiteralPath $envPath -Raw
    Check "يحدّث قيمة موجودة" { $after['SECRET_KEY'] -eq "new-value" }
    Check "يضيف مفتاحًا جديدًا" { $after['BACKUP_ENCRYPTION_KEY'] -eq "k1" }
    Check "يحافظ على التعليقات" { $raw -match "# تعليق يجب أن يبقى" }
    Check "لا يكرر المفتاح" { ([regex]::Matches($raw, "SECRET_KEY=")).Count -eq 1 }
    Check "يبقي المفاتيح الأخرى" { $after['POSTGRES_DB'] -eq "erp_v3" }

    Write-Host "2) الأسرار"
    $fernet = New-FernetKey
    $decoded = [Convert]::FromBase64String($fernet.Replace('-', '+').Replace('_', '/'))
    Check "مفتاح Fernet = 32 بايت" { $decoded.Length -eq 32 }
    Check "مفتاح Fernet بحشو صحيح" { $fernet.Length % 4 -eq 0 }
    $secret = New-UrlSafeSecret
    Check "SECRET_KEY طويل" { $secret.Length -ge 60 }
    Check "مفتاحان مختلفان" { (New-FernetKey) -ne (New-FernetKey) }
    $dbPassword = New-StrongPassword -Length 24
    Check "كلمة سر الدور بلا رموز تُربك الرابط" { $dbPassword -match '^[A-Za-z0-9]{24}$' }

    Write-Host "3) DATABASE_URL"
    $url = New-DatabaseUrl -User "erp" -Password "p@ss/w+rd" -Database "erp_v3"
    $parts = Get-DatabaseUrlParts -Url $url
    Check "استخراج المستخدم" { $parts.User -eq "erp" }
    Check "استخراج كلمة السر بترميز" { $parts.Password -eq "p@ss/w+rd" }
    Check "المنفذ الافتراضي 5432" { $parts.Port -eq 5432 }
    Check "استخراج اسم القاعدة" { $parts.Database -eq "erp_v3" }

    Write-Host "4) تشغيل الأوامر"
    $python = Get-PythonExe
    if ($python) {
        $result = Invoke-Process -FilePath $python -Arguments @("-c", "print('hello-toolkit')")
        Check "ينفّذ أمرًا ويعيد خرجه" { $result.ExitCode -eq 0 -and $result.Output -match "hello-toolkit" }
        $bad = Invoke-Process -FilePath $python -Arguments @("-c", "raise SystemExit(3)")
        Check "يعيد كود الخروج" { $bad.ExitCode -eq 3 }
        $stdinResult = Invoke-Process -FilePath $python -Arguments @("-c", "import sys; print(sys.stdin.read().strip())") -StandardInput "من-الإدخال"
        Check "يمرّر الإدخال القياسي" { $stdinResult.Output -match "من-الإدخال" }
        $lines = New-Object 'System.Collections.Generic.List[string]'
        $live = Invoke-ProcessLive -FilePath $python -Arguments @("-c", "print('a'); print('b')") -OnLine { param($l) $lines.Add($l) }
        Check "يبثّ سطور العملية مباشرة" { $live.ExitCode -eq 0 -and ($lines -join ",") -match "a" -and ($lines -join ",") -match "b" }
        # البثّ وحده مش كفاية: خطوة تفشل لازم تسيب نصها الكامل في اللوج.
        $liveFull = Invoke-ProcessLive -FilePath $python -Arguments @("-c", "print('one'); print('two')")
        Check "الخرج الكامل يرجع كمان (stdout)" {
            ([string]$liveFull.Output) -match "one" -and ([string]$liveFull.Output) -match "two"
        }
        $liveErr = Invoke-ProcessLive -FilePath $python -Arguments @("-c", "import sys; sys.stderr.write('boom-err'); raise SystemExit(7)")
        Check "stderr وكود الخروج يرجعوا كمان" {
            $liveErr.ExitCode -eq 7 -and ([string]$liveErr.Error) -match "boom-err"
        }
        $liveTail = Invoke-ProcessLive -FilePath $python -Arguments @("-c", "import sys; sys.stdout.write('tail-no-newline')")
        Check "آخر سطر بلا newline مايتوهش" { ([string]$liveTail.Output) -match "tail-no-newline" }
    } else {
        Write-Host "  (تخطي: لا يوجد بايثون في PATH)" -ForegroundColor Yellow
    }

    Write-Host "5) المنافذ والمسارات"
    Check "منفذ حر يُكتشف" { (Test-PortFree -Port 55991 -BindAddress "127.0.0.1") -eq $true }
    $blocker = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Parse("127.0.0.1"), 55992)
    $blocker.Start()
    try {
        Check "منفذ مشغول يُكتشف" { (Test-PortFree -Port 55992 -BindAddress "127.0.0.1") -eq $false }
    } finally { $blocker.Stop() }
    Check "يجد جذر البرنامج من مجلد الأداة" { (Get-AppRoot) -eq (Resolve-Path (Join-Path $ToolkitRoot "..\..")).Path }
    Check "سطر الأوامر يغلّف المسافات" { (ConvertTo-CommandLine -Arguments @("a b", "c")) -eq '"a b" c' }

    Write-Host "6) الإعدادات"
    $config = Get-ToolkitConfig
    Check "منفذ الخلفية الافتراضي 8000" { $config.BackendPort -eq 8000 }
    $config.BackupDir = $tempRoot
    Save-ToolkitConfig -Config $config
    $script:ToolkitConfigCache = $null
    Check "حفظ الإعدادات يقرأها مرة أخرى" { (Get-ToolkitConfig).BackupDir -eq $tempRoot }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل الفحوص: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
