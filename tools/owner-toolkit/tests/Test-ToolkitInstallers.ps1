#requires -Version 5.1
# ============================================================================
# اختبارات التثبيت التلقائي: القرارات والرسائل والتحقق — بلا إنترنت وبلا
# تثبيت أي شيء على الجهاز. وضع المعاينة (-WhatIf) هو ما يُختبر هنا.
# تعمل على PowerShell 5.1 (ويندوز) وPowerShell 7 (لينكس/ماك).
#   powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitInstallers.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Setup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")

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

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("toolkit-install-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

try {
    Write-Host "1) قراءة أرقام الإصدارات ومقارنتها"
    Check "يقرأ 3.12.10" { (ConvertTo-ToolkitVersion "3.12.10").ToString() -eq "3.12.10" }
    Check "يقرأ v26.15.0" { (ConvertTo-ToolkitVersion "v26.15.0").ToString() -eq "26.15.0" }
    Check "يقرأ 19.0" { (ConvertTo-ToolkitVersion "19.0").ToString() -eq "19.0.0" }
    Check "نص بلا أرقام = لا شيء" { $null -eq (ConvertTo-ToolkitVersion "غير معروف") }
    Check "3.12.10 أحدث من 3.12" { Test-VersionAtLeast "3.12.10" "3.12" }
    Check "3.10.11 أقدم من 3.12" { -not (Test-VersionAtLeast "3.10.11" "3.12") }
    Check "v26.15.0 أحدث من 20" { Test-VersionAtLeast "v26.15.0" "20.0" }
    Check "v20.19.0 يطابق الحد الأدنى" { Test-VersionAtLeast "v20.19.0" $script:MinimumNodeVersion }
    Check "v18.20.4 أقدم من الحد الأدنى (vite 8)" { -not (Test-VersionAtLeast "v18.20.4" $script:MinimumNodeVersion) }
    Check "نص فارغ ليس إصدارًا" { -not (Test-VersionAtLeast "" "3.12") }

    Write-Host "2) قرار تثبيت Python"
    Check "غير مثبت -> تثبيت" { (Get-PythonInstallDecision -DetectedVersion "").Action -eq "Install" }
    Check "3.10.11 -> تثبيت إلى جانبه" { (Get-PythonInstallDecision -DetectedVersion "3.10.11").Action -eq "Install" }
    Check "رسالة القديم تذكر النسخة الجديدة" { (Get-PythonInstallDecision -DetectedVersion "3.10.11").Reason -match [regex]::Escape($script:PythonInstallerVersion) }
    Check "3.12.4 + pip -> تخطٍّ" { (Get-PythonInstallDecision -DetectedVersion "3.12.4").Action -eq "Skip" }
    Check "3.12.4 بلا pip -> إصلاح pip" { (Get-PythonInstallDecision -DetectedVersion "3.12.4" -PipOk $false).Action -eq "RepairPip" }
    Check "طلب صريح -> إعادة تثبيت" { (Get-PythonInstallDecision -DetectedVersion "3.12.4" -Force).Action -eq "Install" }

    Write-Host "3) قرار تثبيت Node.js"
    Check "غير مثبت -> تثبيت" { (Get-NodeInstallDecision -DetectedVersion "").Action -eq "Install" }
    Check "v17.9.0 (أقدم من الحد الأدنى) -> تثبيت" { (Get-NodeInstallDecision -DetectedVersion "v17.9.0").Action -eq "Install" }
    Check "v18.20.0 (أقدم من 20.19) -> تثبيت نسخة أحدث" { (Get-NodeInstallDecision -DetectedVersion "v18.20.0").Action -eq "Install" }
    Check "v20.19.0 (يطابق الحد الأدنى) -> تخطٍّ" { (Get-NodeInstallDecision -DetectedVersion "v20.19.0").Action -eq "Skip" }
    Check "v26.15.0 -> تخطٍّ" { (Get-NodeInstallDecision -DetectedVersion "v26.15.0").Action -eq "Skip" }
    Check "قرار Node يذكر عدم الحاجة لصلاحيات مسؤول" { (Get-NodeInstallDecision -DetectedVersion "").Reason -match "مسؤول" }

    Write-Host "4) قرار PostgreSQL: لا تثبيت تلقائي"
    Check "غير موجود -> يدوي" { (Get-PostgresInstallDecision -MajorVersion 0).Action -eq "Manual" }
    Check "17 -> يدوي بلا تثبيت" { (Get-PostgresInstallDecision -MajorVersion 17).Action -eq "Manual" }
    Check "رسالة 17 تذكر 19" { (Get-PostgresInstallDecision -MajorVersion 17).Reason -match "19" }
    Check "19 -> استخدم الموجود" { (Get-PostgresInstallDecision -MajorVersion 19).Action -eq "Use" }
    Check "20 -> استخدم الموجود" { (Get-PostgresInstallDecision -MajorVersion 20).Action -eq "Use" }
    Check "خادم آخر -> بلا تثبيت" { (Get-PostgresInstallDecision -MajorVersion 0 -RemoteConfigured $true -RemoteHost "db.lan:5432").Action -eq "Remote" }

    Write-Host "5) ترجمة أكواد خروج المثبّت"
    Check "0 = نجاح" { (Get-InstallerExitResult -Kind "Python" -ExitCode 0).Ok }
    Check "3010 = نجاح مع إعادة تشغيل" { $r = Get-InstallerExitResult -Kind "Python" -ExitCode 3010; $r.Ok -and $r.NeedsReboot }
    Check "رسالة 3010 تطلب إعادة التشغيل" { (Get-InstallerExitResult -ExitCode 3010).Message -match "إعادة تشغيل" }
    Check "1603 = فشل برسالة عربية" { $r = Get-InstallerExitResult -Kind "Node" -ExitCode 1603; (-not $r.Ok) -and ($r.Message -match "1603") }
    Check "1618 = تثبيت آخر يعمل" { (Get-InstallerExitResult -ExitCode 1618).Message -match "1618" }
    Check "5 = يحتاج صلاحيات مسؤول" { (Get-InstallerExitResult -ExitCode 5).Message -match "مسؤول" }
    Check "-2 = مهلة" { (Get-InstallerExitResult -ExitCode -2).Message -match "المهلة" }
    Check "كود غير معروف يُذكر كما هو" { (Get-InstallerExitResult -ExitCode 4242).Message -match "4242" }

    Write-Host "6) رسائل فشل التنزيل"
    Check "لا إنترنت تشرح الخطوة التالية" { (Get-DownloadFailureMessage -Reason "NoInternet" -Url "https://x/y.exe") -match "اتصال" }
    Check "رسالة الفشل تحمل رابط التنزيل" { (Get-DownloadFailureMessage -Reason "NoInternet" -Url "https://x/y.exe") -match "https://x/y.exe" }
    Check "انقطاع التنزيل يذكر الاستكمال" { (Get-DownloadFailureMessage -Reason "Truncated") -match "من حيث توقفت" }
    Check "التوقيع السيئ يمنع التشغيل" { (Get-DownloadFailureMessage -Reason "Signature") -match "لا يُشغَّل" }
    Check "خطأ القرص يذكر المساحة" { (Get-DownloadFailureMessage -Reason "Disk") -match "المساحة" }
    Check "تعذّر الوصول له رسالة مستقلة" { (Get-DownloadFailureMessage -Reason "Unreachable" -Url "https://x/y.exe") -match "تعذّر الوصول" }

    Write-Host "7) روابط التنزيل"
    Check "رابط Python 3.12.10 amd64" { (New-PythonInstallerUrl) -eq "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" }
    Check "رابط Python arm64" { (New-PythonInstallerUrl -Architecture "arm64") -match "arm64\.exe$" }
    Check "رابط Node x64" { (New-NodeArchiveUrl -Version "v26.15.0" -Architecture "x64") -eq "https://nodejs.org/dist/v26.15.0/node-v26.15.0-win-x64.zip" }
    Check "رابط Node arm64" { (New-NodeArchiveUrl -Version "v26.15.0" -Architecture "arm64") -match "win-arm64\.zip$" }
    $ltsIndex = @(
        [pscustomobject]@{ version = "v27.0.0"; lts = $false },
        [pscustomobject]@{ version = "v26.15.0"; lts = "Lithium" },
        [pscustomobject]@{ version = "v24.24.0"; lts = "Krypton" }
    )
    Check "يختار أول إصدار LTS" { (Get-NodeLtsVersion -Index $ltsIndex) -eq "v26.15.0" }
    Check "بلا قائمة -> النسخة الاحتياطية" { (Get-NodeLtsVersion -Index $null) -eq $script:NodeFallbackVersion }
    $pgInfo = Get-PostgresDownloadInfo
    Check "PostgreSQL المطلوب 19" { $pgInfo.MinimumMajor -eq 19 }
    Check "رابط مباشر لـPostgreSQL 19" { $pgInfo.DirectUrl -match "postgresql-19\.0-.*windows-x64\.exe$" }
    Check "رابط بصمة PostgreSQL" { $pgInfo.ChecksumUrl -match "sha256$" }

    Write-Host "8) وضع المعاينة لا يغيّر شيئًا"
    $downloadsBefore = @()
    $downloadsDir = Join-Path (Get-ToolkitStateRoot) "downloads"
    if (Test-Path -LiteralPath $downloadsDir) { $downloadsBefore = @(Get-ChildItem -LiteralPath $downloadsDir -ErrorAction SilentlyContinue) }
    $pythonPreview = Install-PythonRuntime -WhatIf
    Check "معاينة Python تعيد نتيجة" { $null -ne $pythonPreview }
    Check "معاينة Python: تخطٍّ أو محاكاة فقط" { ($pythonPreview.Action -eq "Skip") -or $pythonPreview.Simulated }
    Check "معاينة Python لا تنزّل ملفًا" {
        $now = @()
        if (Test-Path -LiteralPath $downloadsDir) { $now = @(Get-ChildItem -LiteralPath $downloadsDir -ErrorAction SilentlyContinue) }
        $now.Count -eq $downloadsBefore.Count
    }
    $nodePreview = Install-NodeRuntime -WhatIf
    Check "معاينة Node لا تتصل بالشبكة وتعيد رسالة" { ($nodePreview.Action -eq "Skip") -or ($nodePreview.Simulated -and $nodePreview.Message -match "المعاينة") }
    Check "معاينة Node تذكر المسار داخل الأداة" { ($nodePreview.Action -eq "Skip") -or ($nodePreview.Message -match "runtime") }

    Write-Host "9) قاعدة البيانات: خادم آخر واختبار الاتصال"
    $envPath = Join-Path $tempRoot ".env"
    @(
        "# تعليق",
        "DEBUG=true",
        "SECRET_KEY=keep-me",
        "DATABASE_URL=postgres://erp:secret@127.0.0.1:5432/erp_v3",
        "POSTGRES_PORT=5432"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8

    $localTarget = Get-DatabaseTargetFromEnv -AppRoot $tempRoot
    Check "يكتشف القاعدة المحلية" { $localTarget.Configured -and -not $localTarget.IsRemote }
    Check "يفك اسم القاعدة" { $localTarget.Database -eq "erp_v3" }

    Set-EnvValues -Path $envPath -Values ([ordered]@{ DATABASE_URL = "postgres://erp:secret@db.lan:6543/erp_prod" })
    $remoteTarget = Get-DatabaseTargetFromEnv -AppRoot $tempRoot
    Check "يكتشف الخادم الآخر" { $remoteTarget.Configured -and $remoteTarget.IsRemote }
    Check "يقرأ منفذ الخادم" { $remoteTarget.Port -eq 6543 }
    Check "يقرأ اسم القاعدة البعيدة" { $remoteTarget.Database -eq "erp_prod" }

    $beforeText = Get-Content -LiteralPath $envPath -Raw
    $preview = Set-ErpDatabaseTarget -HostName "db.lan" -Port 6543 -User "erp" -Password "p@ss word" -Database "erp_prod" -AppRoot $tempRoot -WhatIf
    $afterText = Get-Content -LiteralPath $envPath -Raw
    Check "معاينة الحفظ لا تكتب في .env" { $preview.Simulated -and ($beforeText -eq $afterText) }

    $saved = Set-ErpDatabaseTarget -HostName "10.0.0.7" -Port 5433 -User "erp" -Password "p@ss word" -Database "erp_prod" -AppRoot $tempRoot
    $savedValues = Read-EnvFile -Path $envPath
    Check "يحفظ الخادم في .env" { $savedValues["POSTGRES_HOST"] -eq "10.0.0.7" }
    Check "يحفظ المنفذ" { $savedValues["POSTGRES_PORT"] -eq "5433" }
    Check "يبني DATABASE_URL بالخادم الجديد" { $savedValues["DATABASE_URL"] -match "^postgres://erp:.*@10\.0\.0\.7:5433/erp_prod$" }
    Check "كلمة السر بترميز في الرابط" { $savedValues["DATABASE_URL"] -match "p%40ss%20word" }
    Check "لا يمسح مفاتيح أخرى" { $savedValues["SECRET_KEY"] -eq "keep-me" -and $savedValues["DEBUG"] -eq "true" }
    Check "يحافظ على التعليقات" { (Get-Content -LiteralPath $envPath -Raw) -match "# تعليق" }
    Check "رسالة الحفظ تطلب إعادة التشغيل" { $saved.Message -match "أعد تشغيل" }

    Check "يرفض منفذًا خارج المدى" { try { Set-ErpDatabaseTarget -HostName "h" -Port 70000 -User "erp" -Password "x" -Database "erp_v3" -AppRoot $tempRoot; $false } catch { $true } }
    Check "يرفض خادمًا فيه مسافة" { try { Set-ErpDatabaseTarget -HostName "db lan" -Port 5432 -User "erp" -Password "x" -Database "erp_v3" -AppRoot $tempRoot; $false } catch { $true } }
    Check "يرفض اسم قاعدة غير صالح" { try { Set-ErpDatabaseTarget -HostName "h" -Port 5432 -User "erp" -Password "x" -Database "1bad" -AppRoot $tempRoot; $false } catch { $true } }
    Check "يرفض كلمة سر فارغة" { try { Set-ErpDatabaseTarget -HostName "h" -Port 5432 -User "erp" -Password "" -Database "erp_v3" -AppRoot $tempRoot; $false } catch { $true } }

    $closed = Test-ErpDatabaseConnection -HostName "127.0.0.1" -Port 1 -User "erp" -Password "x" -Database "erp_v3" -TimeoutSec 3
    Check "منفذ مغلق = فشل واضح" { (-not $closed.Ok) -and (-not $closed.TcpOk) }
    Check "رسالة المنفذ المغلق تذكر العنوان والمنفذ" { $closed.Detail -match "127\.0\.0\.1:1" }

    Write-Host "10) حالة PostgreSQL والإرشاد"
    $pgStatus = Get-PostgresLocalStatus -AppRoot $tempRoot
    Check "خادم آخر مضبوط -> Remote" { $pgStatus.Decision.Action -eq "Remote" }
    Check "إرشاد الخادم الآخر يذكر العنوان" { (Get-PostgresGuidanceText -Status $pgStatus) -match "10\.0\.0\.7:5433" }

    @(
        "DEBUG=true",
        "DATABASE_URL=postgres://erp:secret@127.0.0.1:5432/erp_v3"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8
    $localStatus = Get-PostgresLocalStatus -AppRoot $tempRoot
    Check "بلا تثبيت محلي -> يدوي" { ($localStatus.Decision.Action -eq "Use") -or ($localStatus.Decision.Action -eq "Manual") }
    if ($localStatus.Decision.Action -eq "Manual") {
        Check "إرشاد اليدوي يحمل رابط تنزيل مباشر" { (Get-PostgresGuidanceText -Status $localStatus) -match "get\.enterprisedb\.com" }
        Check "إرشاد اليدوي يذكر صفحة التنزيل" { (Get-PostgresGuidanceText -Status $localStatus) -match "enterprisedb\.com/downloads" }
    }

    Write-Host "11) التثبيت المجمّع (معاينة)"
    $summary = Install-ErpPrerequisites -WhatIf -SkipNode
    Check "يعيد نتيجة Python" { $summary.Items.Count -ge 1 -and $summary.Items[0].Name -eq "Python" }
    Check "يعيد حالة PostgreSQL" { $null -ne $summary.Postgres }
    Check "لا يثبّت Node عند الطلب" { -not (@($summary.Items | Where-Object { $_.Name -eq "Node.js" }).Count) }

    Write-Host "12) حراسات ويندوز لا تتعطل على غير ويندوز"
    Check "فحص التوقيع يُتخطّى خارج ويندوز" {
        $sig = Test-InstallerSignature -Path $envPath
        $sig.Ok -and ($sig.Status -eq "Skipped" -or $env:OS -eq "Windows_NT")
    }
    Check "تحديث PATH لا يرمي خارج ويندوز" { try { Update-ProcessPathFromRegistry; $true } catch { $false } }
    Check "إضافة PATH لا ترمي خارج ويندوز" { try { Add-PersistentUserPath -Directory $tempRoot; $true } catch { $false } }
    Check "بصمة غير مطابقة تُرفض" { -not (Test-FileChecksum -Path $envPath -ExpectedHash ("0" * 64)) }
    Check "بصمة فارغة تُرفض" { -not (Test-FileChecksum -Path $envPath -ExpectedHash "") }
    Check "سطر النتيجة يحمل علامة الفشل" { (Format-InstallResultLine "Python" ([pscustomobject]@{ Ok = $false; Message = "فشل"; Simulated = $false })) -match "^\[×\]" }
    Check "سطر النتيجة يحمل علامة النجاح" { (Format-InstallResultLine "Python" ([pscustomobject]@{ Ok = $true; Message = "تم"; Simulated = $false })) -match "^\[✔\]" }
    Write-Host "13) تشغيل مثبّت وهمي (مسار التشغيل وترجمة كود الخروج)"
    if ($env:OS -ne "Windows_NT" -and (Test-Path -LiteralPath "/bin/false" -PathType Leaf)) {
        $fake = Install-PythonRuntime -InstallerPath "/bin/false" -TimeoutSec 30
        Check "كود خروج 1 = فشل برسالة عربية" { (-not $fake.Ok) -and ($fake.Message -match "فشل تثبيت") }
        Check "الفشل لا يوقف الأداة" { $null -ne $fake }
    } else {
        Write-Host "  [تخطٍّ] يحتاج /bin/false — يُختبر على لينكس فقط" -ForegroundColor Yellow
    }

    Write-Host "14) تنزيل حقيقي من خادم محلي (اتصال مقطوع/استكمال)"
    $pythonForServer = $null
    foreach ($name in @("python3", "python")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command -and $command.Source) { $pythonForServer = $command.Source; break }
    }
    if ($pythonForServer) {
        $serverDir = Join-Path $tempRoot "srv"
        New-Item -ItemType Directory -Force -Path $serverDir | Out-Null
        $payload = New-Object byte[] 300000
        (New-Object System.Random(42)).NextBytes($payload)
        [System.IO.File]::WriteAllBytes((Join-Path $serverDir "payload.bin"), $payload)
        $probe = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
        $probe.Start()
        $port = ([System.Net.IPEndPoint]$probe.LocalEndpoint).Port
        $probe.Stop()
        $server = Start-Process -FilePath $pythonForServer -ArgumentList @("-m", "http.server", [string]$port, "--directory", $serverDir) -PassThru -RedirectStandardOutput (Join-Path $tempRoot "srv.log") -RedirectStandardError (Join-Path $tempRoot "srv.err")
        try {
            Start-Sleep -Seconds 2
            $dest = Join-Path $tempRoot "downloaded.bin"
            $download = Invoke-DownloadFile -Url ("http://127.0.0.1:" + $port + "/payload.bin") -Destination $dest -MinBytes 1000 -Attempts 2 -TimeoutSec 60
            Check "ينزّل ملفًا كاملًا" { $download.Ok -and ((Get-Item -LiteralPath $dest).Length -eq 300000) }
            Check "ينقل الملف من .part بعد الاكتمال" { -not (Test-Path -LiteralPath ($dest + ".part")) }

            $dest2 = Join-Path $tempRoot "resumed.bin"
            $partial = $dest2 + ".part"
            $half = New-Object byte[] 100000
            [Array]::Copy($payload, $half, 100000)
            [System.IO.File]::WriteAllBytes($partial, $half)
            $resume = Invoke-DownloadFile -Url ("http://127.0.0.1:" + $port + "/payload.bin") -Destination $dest2 -MinBytes 1000 -Attempts 2 -TimeoutSec 60
            Check "يستكمل/يعيد التنزيل بعد انقطاع" { $resume.Ok -and ((Get-Item -LiteralPath $dest2).Length -eq 300000) }

            $missing = Invoke-DownloadFile -Url ("http://127.0.0.1:" + $port + "/nope.bin") -Destination (Join-Path $tempRoot "missing.bin") -MinBytes 10 -Attempts 1 -TimeoutSec 20
            Check "ملف غير موجود = فشل برسالة عربية" { (-not $missing.Ok) -and ($missing.Detail -match "رابط التنزيل المباشر") }
        } finally {
            if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue }
        }
    } else {
        Write-Host "  [تخطٍّ] لا يوجد بايثون لتشغيل خادم محلي" -ForegroundColor Yellow
    }

    Write-Host "15) تقرير المتطلبات المشترك بين الواجهة والطرفية"
    $report = Get-PrerequisiteReport
    Check "التقرير يعيد بنودًا" { @($report).Count -ge 4 }
    Check "كل بند له اسم وحالة" { @($report | Where-Object { -not $_.Name -or -not $_.Status }).Count -eq 0 }
    Check "الحالات من OK/WARN/FAIL فقط" { @($report | Where-Object { $_.Status -notin @("OK", "WARN", "FAIL") }).Count -eq 0 }
    Check "يوجد بند Python" { @($report | Where-Object { $_.Name -eq "Python" }).Count -eq 1 }
    Check "يوجد بند PostgreSQL" { @($report | Where-Object { $_.Name -eq "PostgreSQL" }).Count -eq 1 }
    Check "بند PostgreSQL بلا تثبيت محلي يذكر رابط تنزيل" {
        $item = @($report | Where-Object { $_.Name -eq "PostgreSQL" })[0]
        ($item.Status -ne "FAIL") -or ($item.Hint -match "enterprisedb\.com" -or $item.Link -match "enterprisedb\.com")
    }

} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل فحوص التثبيت: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
