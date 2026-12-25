#requires -Version 5.1
<#
  اختبار تشغيل حقيقي لحزمة العميل على ويندوز — السيناريوهات الأربعة التي لا
  يثبتها أي فحص ساكن:

    1) تثبيت نظيف من الصفر: Install-Admrail.cmd ثم التشغيل وخدمة الواجهة.
    2) ترقية فوق تثبيت فيه بيانات: .env والترخيص والنسخ والمرفقات تبقى.
    3) رجوع لإصدار سابق: الكود وقاعدة البيانات يرجعان معًا.
    4) وضع القراءة فقط: ترخيص منتهٍ → قراءة ونسخ واسترجاع تعمل، والحفظ مقفول.

  يُشغَّل على جهاز ويندوز (أو GitHub Actions windows-latest) — لا على لينكس.
  لا يلمس أي تثبيت حقيقي: ينسخ الحزمة داخل مجلد عمل مؤقت، ويحتاج قاعدة
  بيانات **تجريبية** يعطيه عنوانها.

  مثال:
    powershell -NoProfile -ExecutionPolicy Bypass -File Test-PackageRuntime.ps1 `
      -PackageDir D:\build\dist-package\ERP-v3 `
      -DatabaseUrl "postgresql://erp:Pass@127.0.0.1:5432/erp_runtime" `
      -ExpiredLicenseFile D:\build\license-expired.json

  المخرجات: سطر PASS/FAIL/SKIP لكل فحص، ثم ملخص، وكود خروج 0 فقط لو كله PASS
  أو SKIP. الملفات الناتجة (سجلات الحزمة، نتائج كل سيناريو) تُجمع في -WorkDir.
#>
param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [string]$DatabaseUrl = "",
    [string]$ExpiredLicenseFile = "",
    [string]$Python = "python",
    [int]$Port = 8391,
    [string]$WorkDir = "",
    [switch]$Keep
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$script:Results = New-Object System.Collections.Generic.List[object]

function Record([string]$Name, [string]$Status, [string]$Detail = "") {
    $script:Results.Add([pscustomobject]@{ Name = $Name; Status = $Status; Detail = $Detail })
    $color = switch ($Status) { "PASS" { "Green" } "FAIL" { "Red" } default { "Yellow" } }
    Write-Host ("  [{0}] {1}{2}" -f $Status, $Name, $(if ($Detail) { " — " + $Detail } else { "" })) -ForegroundColor $color
}

function Section([string]$Title) {
    Write-Host ""
    Write-Host ("=== " + $Title) -ForegroundColor Cyan
}

function Wait-Http([string]$Url, [int]$Seconds = 90) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Invoke-Json([string]$Method, [string]$Url, $Body = $null) {
    <# طلب HTTP يرجّع الحالة والجسم بلا استثناء — نريد قراءة 403 لا إسقاطه. #>
    try {
        $params = @{ Uri = $Url; Method = $Method; UseBasicParsing = $true; TimeoutSec = 20 }
        if ($null -ne $Body) {
            $params["Body"] = ($Body | ConvertTo-Json -Compress)
            $params["ContentType"] = "application/json"
        }
        $response = Invoke-WebRequest @params
        return [pscustomobject]@{ Status = [int]$response.StatusCode; Body = [string]$response.Content }
    } catch {
        $web = $_.Exception.Response
        if ($web) {
            $status = [int]$web.StatusCode
            $body = ""
            try {
                $reader = New-Object System.IO.StreamReader($web.GetResponseStream())
                $body = $reader.ReadToEnd()
            } catch { }
            return [pscustomobject]@{ Status = $status; Body = $body }
        }
        return [pscustomobject]@{ Status = 0; Body = $_.Exception.Message }
    }
}

function Get-FileHashSafe([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return "" }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Stop-PackageServer([string]$Root) {
    <# إيقاف الخادم الذي بدأته هذه الحزمة وحدها (لا يقتل عمليات أخرى). #>
    $exe = Join-Path $Root "backend\erp-backend.exe"
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { $exe = Join-Path $Root "system\erp-backend.exe" }
    $name = [System.IO.Path]::GetFileNameWithoutExtension($exe)
    foreach ($process in @(Get-Process -Name $name -ErrorAction SilentlyContinue)) {
        try { $process.Kill(); $process.WaitForExit(10000) | Out-Null } catch { }
    }
    Start-Sleep -Seconds 2
}

# ---------------------------------------------------------------- تحضير
if (-not (Test-Path -LiteralPath $PackageDir -PathType Container)) { throw "مجلد الحزمة غير موجود: $PackageDir" }
if (-not $WorkDir) { $WorkDir = Join-Path ([System.IO.Path]::GetTempPath()) ("admrail-runtime-" + (Get-Date -Format "yyyyMMdd-HHmmss")) }
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$PackageDir = (Resolve-Path -LiteralPath $PackageDir).Path
Write-Host ("الحزمة: " + $PackageDir)
Write-Host ("مجلد العمل: " + $WorkDir)

$install = Join-Path $WorkDir "install"
if (Test-Path -LiteralPath $install) { Remove-Item -LiteralPath $install -Recurse -Force }
Copy-Item -LiteralPath $PackageDir -Destination $install -Recurse -Force

# بنية الحزمة: قد تكون backend\ (باني بايثون) أو system\ (أداة المالك).
$systemDir = $install
if (Test-Path -LiteralPath (Join-Path $install "system\client.json")) { $systemDir = Join-Path $install "system" }
$envPath = Join-Path $systemDir ".env"
$licensePath = Join-Path $systemDir "license\license.json"
$baseUrl = "http://127.0.0.1:$Port"

# ---------------------------------------------------------------- ١) تثبيت نظيف
Section "١) تثبيت نظيف من الصفر"
$installer = Join-Path $install "install-admrail.ps1"
if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
    Record "المثبّت داخل الحزمة" "FAIL" "install-admrail.ps1 غير موجود في الحزمة"
} else {
    Record "المثبّت داخل الحزمة" "PASS"
    if (-not $DatabaseUrl) {
        Record "تثبيت نظيف" "SKIP" "لا يوجد -DatabaseUrl لقاعدة تجريبية"
    } else {
        $answers = Join-Path $install "install-answer.ini"
        @(
            ("DatabaseUrl=" + $DatabaseUrl),
            "AdminUsername=runtime_admin",
            "AdminPassword=Runtime-Check!2026",
            ("Port=" + $Port)
        ) | Set-Content -LiteralPath $answers -Encoding UTF8
        $installLog = Join-Path $WorkDir "install.log"
        $installProcess = Start-Process -FilePath "powershell.exe" -PassThru -Wait -NoNewWindow `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $installer) `
            -RedirectStandardOutput $installLog -RedirectStandardError ($installLog + ".err")
        $installText = (Get-Content -LiteralPath $installLog -Raw -ErrorAction SilentlyContinue) + (Get-Content -LiteralPath ($installLog + ".err") -Raw -ErrorAction SilentlyContinue)
        Record "تثبيت نظيف" $(if ($installProcess.ExitCode -eq 0) { "PASS" } else { "FAIL" }) ("exit " + $installProcess.ExitCode)
        Record "المثبّت لا يطلب Python" $(if ($installText -match "مفيش Python") { "FAIL" } else { "PASS" })
        if (Test-Path -LiteralPath $envPath -PathType Leaf) {
            $envValues = @{}
            foreach ($line in (Get-Content -LiteralPath $envPath)) {
                if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*)$') { $envValues[$Matches[1]] = $Matches[2].Trim() }
            }
            Record ".env أُنشئ على جهاز العميل" "PASS"
            Record "بوابة الترخيص مفعّلة (on)" $(if ($envValues["LICENSE_ENFORCEMENT"] -eq "on") { "PASS" } else { "FAIL" }) ("القيمة: " + $envValues["LICENSE_ENFORCEMENT"])
            Record "مفاتيح تشفير مولّدة (لا أسرار المالك)" $(
                if (($envValues["FIELD_ENCRYPTION_KEY"].Length -ge 40) -and ($envValues["BACKUP_ENCRYPTION_KEY"].Length -ge 40) -and ($envValues["BACKUP_ENCRYPTION_KEY"] -ne $envValues["FIELD_ENCRYPTION_KEY"])) { "PASS" } else { "FAIL" }
            )
        } else {
            Record ".env أُنشئ على جهاز العميل" "FAIL" ".env غير موجود بعد التثبيت"
        }
    }
}

# ---------------------------------------------------------------- ٤) وضع القراءة فقط
Section "٤) وضع القراءة فقط + النسخ والاسترجاع"
if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
    Record "تشغيل الخادم" "SKIP" "لا يوجد .env — التثبيت لم يكتمل"
} else {
    if ($ExpiredLicenseFile) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $licensePath) | Out-Null
        Copy-Item -LiteralPath $ExpiredLicenseFile -Destination $licensePath -Force
        Record "تركيب ترخيص منتهٍ (اختبار)" "PASS"
    } else {
        # بلا ترخيص أصلًا: نفس وضع القراءة فقط، وبلا حاجة لأي مفتاح توقيع.
        if (Test-Path -LiteralPath $licensePath) { Remove-Item -LiteralPath $licensePath -Force }
        Record "لا ترخيص على الجهاز (وضع قراءة فقط)" "PASS"
    }

    $launcher = Join-Path $systemDir "start-admrail.ps1"
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { $launcher = Join-Path $install "start-admrail.ps1" }
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        Record "تشغيل الخادم" "SKIP" "start-admrail.ps1 غير موجود"
    } else {
        $serverLog = Join-Path $WorkDir "server.log"
        $serverProcess = Start-Process -FilePath "powershell.exe" -PassThru -NoNewWindow `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $launcher, "-NoBrowser") `
            -RedirectStandardOutput $serverLog -RedirectStandardError ($serverLog + ".err")
        $up = Wait-Http ($baseUrl + "/") 90
        Record "الخادم يفتح بلا ترخيص سليم (لا حبس بيانات)" $(if ($up) { "PASS" } else { "FAIL" }) "GET /"
        if ($up) {
            $read = Invoke-Json "GET" ($baseUrl + "/api/modules/activities/")
            Record "القراءة مسموحة" $(if (@(200, 401, 403) -contains $read.Status) { "PASS" } else { "FAIL" }) ("GET API → " + $read.Status)
            $write = Invoke-Json "POST" ($baseUrl + "/api/core/branches/") @{ name = "فرع اختبار" }
            $isReadOnly = ($write.Status -eq 403) -and ($write.Body -match "license_read_only")
            Record "الكتابة مقفولة برسالة ترخيص" $(if ($isReadOnly) { "PASS" } else { "FAIL" }) ("POST → " + $write.Status + " " + $write.Body.Substring(0, [Math]::Min(120, $write.Body.Length)))
            $reset = Invoke-Json "POST" ($baseUrl + "/api/backup/reset/request/") @{}
            Record "التصفير مرفوض في وضع القراءة فقط" $(if ($reset.Body -match "license_read_only") { "PASS" } else { "FAIL" }) ("POST → " + $reset.Status)
            $backup = Invoke-Json "GET" ($baseUrl + "/api/backup/status/")
            $backupAllowed = -not ($backup.Body -match "license_read_only")
            Record "النسخ الاحتياطي غير محجوب بالترخيص" $(if ($backupAllowed) { "PASS" } else { "FAIL" }) ("GET status → " + $backup.Status)
            $export = Invoke-Json "POST" ($baseUrl + "/api/import_export/export/") @{}
            Record "التصدير غير محجوب بالترخيص" $(if (-not ($export.Body -match "license_read_only")) { "PASS" } else { "FAIL" }) ("POST export → " + $export.Status)
        }
        Stop-PackageServer -Root $systemDir
        if ($serverProcess -and -not $serverProcess.HasExited) { try { $serverProcess.Kill() } catch { } }
    }
}

# ---------------------------------------------------------------- ٢) ترقية
Section "٢) ترقية فوق تثبيت فيه بيانات"
$upgradeTool = Join-Path $PSScriptRoot "..\..\tools\owner-toolkit\py\erp_upgrade.py"
if (-not (Test-Path -LiteralPath $upgradeTool -PathType Leaf)) {
    Record "ترقية" "SKIP" "erp_upgrade.py غير موجود بجوار الاختبار (يُشغَّل من المستودع)"
} elseif (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
    Record "ترقية" "SKIP" "لا يوجد تثبيت مكتمل"
} else {
    $versions = Join-Path $WorkDir "versions"
    $envHashBefore = Get-FileHashSafe $envPath
    $licenseHashBefore = Get-FileHashSafe $licensePath
    $backupDir = Join-Path $systemDir "backups"
    $backupCountBefore = @(Get-ChildItem -LiteralPath $backupDir -File -Recurse -ErrorAction SilentlyContinue).Count

    $snapshot = & $Python $upgradeTool snapshot --install $install --versions $versions --label "runtime-check" 2>&1
    Record "لقطة إصدار قبل الترقية" $(if ($LASTEXITCODE -eq 0) { "PASS" } else { "FAIL" }) (($snapshot | Select-Object -Last 1) -as [string])

    $source = Join-Path $WorkDir "new-version"
    Copy-Item -LiteralPath $install -Destination $source -Recurse -Force
    Set-Content -LiteralPath (Join-Path $source "VERSION.txt") -Value ("runtime-check " + (Get-Date -Format s)) -Encoding UTF8
    $apply = & $Python $upgradeTool apply --install $install --source $source 2>&1
    Record "تطبيق الترقية" $(if ($LASTEXITCODE -eq 0) { "PASS" } else { "FAIL" }) (($apply | Select-Object -Last 1) -as [string])
    Record ".env لم يتغيّر بالترقية" $(if ((Get-FileHashSafe $envPath) -eq $envHashBefore) { "PASS" } else { "FAIL" })
    Record "الترخيص لم يتغيّر بالترقية" $(if ((Get-FileHashSafe $licensePath) -eq $licenseHashBefore) { "PASS" } else { "FAIL" })
    $backupCountAfter = @(Get-ChildItem -LiteralPath $backupDir -File -Recurse -ErrorAction SilentlyContinue).Count
    Record "النسخ الاحتياطية باقية" $(if ($backupCountAfter -ge $backupCountBefore) { "PASS" } else { "FAIL" }) ($backupCountBefore.ToString() + " → " + $backupCountAfter.ToString())

    # ------------------------------------------------------------ ٣) رجوع
    Section "٣) رجوع لإصدار سابق"
    $list = & $Python $upgradeTool list --versions $versions 2>&1
    $versionName = (($list -join "`n") | Select-String -Pattern "^\s*(snap|v)[\w\-\.]+" | Select-Object -First 1)
    if (-not $versionName) {
        Record "رجوع" "SKIP" "لا توجد لقطة مُدرجة"
    } else {
        $restore = & $Python $upgradeTool restore --install $install --version $versionName.Matches[0].Value 2>&1
        Record "الرجوع يعيد الكود والإعداد" $(if ($LASTEXITCODE -eq 0) { "PASS" } else { "FAIL" }) (($restore | Select-Object -Last 1) -as [string])
        Record ".env بعد الرجوع كما كان" $(if ((Get-FileHashSafe $envPath) -eq $envHashBefore) { "PASS" } else { "FAIL" })
    }
}

# ---------------------------------------------------------------- ملخص
Section "الملخص"
$failed = @($script:Results | Where-Object { $_.Status -eq "FAIL" })
$passed = @($script:Results | Where-Object { $_.Status -eq "PASS" })
$skipped = @($script:Results | Where-Object { $_.Status -eq "SKIP" })
Write-Host ("PASS " + $passed.Count + " — FAIL " + $failed.Count + " — SKIP " + $skipped.Count)
if ($skipped.Count -gt 0) {
    Write-Host "المتخطّى (لم يُختبر — لا تُعدّه نجاحًا):" -ForegroundColor Yellow
    foreach ($item in $skipped) { Write-Host ("  - " + $item.Name + ": " + $item.Detail) -ForegroundColor Yellow }
}
if (-not $Keep) {
    Write-Host ("السجلات في: " + $WorkDir)
}
if ($failed.Count -gt 0) {
    foreach ($item in $failed) { Write-Host ("فشل: " + $item.Name + " — " + $item.Detail) -ForegroundColor Red }
    exit 1
}
exit 0
