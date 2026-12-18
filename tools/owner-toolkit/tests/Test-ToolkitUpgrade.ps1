#requires -Version 5.1
# ============================================================================
# اختبارات تحديث التثبيت والرجوع: ما لا يحتاج ويندوز ولا قاعدة بيانات.
# التشغيل:  powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitUpgrade.ps1
#
# تُستبدل عمليات PostgreSQL والخدمة بدوال وهمية: المطلوب هنا إثبات أن
# بيانات العميل (.env، الترخيص، المرفقات، النسخ) لا تُمس، وأن الرجوع
# يعيد الكود ويطلب استعادة القاعدة من نسخة الترقية نفسها.
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Upgrade.ps1")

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

function New-TempRoot {
    $path = Join-Path ([System.IO.Path]::GetTempPath()) ("upgrade-test-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $path | Out-Null
    return $path
}

function New-FakeInstall {
    <# تثبيت بشكل المصدر: كود + .env + ترخيص + مرفقات + نسخ + سجل #>
    param([string]$Root, [string]$Mark = "old")
    foreach ($folder in @("backend", "license", "backend\media", "backend\backups", "logs")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Root $folder) | Out-Null
    }
    Set-Content -LiteralPath (Join-Path $Root "backend\manage.py") -Value "# manage" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "backend\settings.py") -Value ("# " + $Mark) -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "requirements.txt") -Value "Django" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root ".env") -Value "DATABASE_URL=postgres://erp:pass@127.0.0.1:5432/erp_v3`nSECRET_KEY=keep-me" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "license\license.json") -Value '{"id":1}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "backend\media\invoice.pdf") -Value "attachment" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "backend\backups\erp-v3-backup-1.dump") -Value "backup" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "logs\server.log") -Value "log" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "VERSION.txt") -Value ("run package " + $Mark) -Encoding UTF8
    return $Root
}

function New-FakePackage {
    <# حزمة جديدة: كود فقط، بلا أسرار ولا ترخيص ولا مرفقات #>
    param([string]$Root, [string]$Mark = "new")
    foreach ($folder in @("backend")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Root $folder) | Out-Null
    }
    Set-Content -LiteralPath (Join-Path $Root "backend\manage.py") -Value "# manage" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "backend\settings.py") -Value ("# " + $Mark) -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "requirements.txt") -Value "Django" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $Root "VERSION.txt") -Value ("run package " + $Mark) -Encoding UTF8
    return $Root
}

# ---------------- بدائل PostgreSQL والخدمة (بلا قاعدة بيانات) ----------------
$script:Events = New-Object System.Collections.ArrayList
$script:VersionRoot = New-TempRoot

function Get-ErpVersionRoot { param([string]$AppRoot = "") return $script:VersionRoot }
function Get-ErpVersionKeep { return 3 }
function Set-ErpEndpointStub { param($HostName, $Port) }
function Set-PgEndpoint { param($HostName, $Port) $null = $script:Events.Add("endpoint:" + $HostName + ":" + $Port) }
function Set-PgAdminCredential { param($Password, $User) $script:PgAdminPassword = $Password }
function Test-PgAdminCredential { return $true }
function Get-ErpProcessState { param($Name) return $null }
function Stop-ErpServer { param($OnLine) $null = $script:Events.Add("stop") }
function New-ErpBackup {
    param($Database, $Destination, $Company, $OnLine)
    $path = Join-Path $script:VersionRoot ("db-" + $Database + "-" + [guid]::NewGuid().ToString("N") + ".dump")
    Set-Content -LiteralPath $path -Value "PGDMP" -Encoding UTF8
    $null = $script:Events.Add("backup:" + $Database)
    return $path
}
function Restore-ErpBackup {
    param($File, $TargetDatabase, $ActiveDatabase, $BackupKey, $OnLine)
    $null = $script:Events.Add("restore:" + (Split-Path -Leaf $File) + "->" + $TargetDatabase)
    return $TargetDatabase
}
function Rename-PgDatabase {
    param($OldName, $NewName)
    $null = $script:Events.Add("rename:" + $OldName + "->" + $NewName)
    return $NewName
}
function Invoke-ErpTargetManage {
    param($Layout, $Arguments, $OnLine, $TimeoutSec)
    $null = $script:Events.Add("manage:" + ($Arguments -join " "))
    return [pscustomobject]@{ ExitCode = 0; Output = "ok"; Error = "" }
}

$tempRoot = New-TempRoot
try {
    Write-Host "1) التحديث يحفظ بيانات العميل ويغيّر الكود"
    $install = New-FakeInstall -Root (Join-Path $tempRoot "install") -Mark "old"
    $package = New-FakePackage -Root (Join-Path $tempRoot "package") -Mark "new"
    $envBefore = Get-Content -LiteralPath (Join-Path $install ".env") -Raw
    $result = Update-ErpInstall -Target $install -Source $package -PgAdminPassword "test" -OnLine { param($line) }
    Check "الكود الجديد حل مكان القديم" {
        (Get-Content -LiteralPath (Join-Path $install "backend\settings.py") -Raw) -match "new"
    }
    Check ".env لم يتغيّر حرفًا" {
        (Get-Content -LiteralPath (Join-Path $install ".env") -Raw) -eq $envBefore
    }
    Check "الترخيص باقٍ" { Test-Path -LiteralPath (Join-Path $install "license\license.json") }
    Check "المرفقات باقية" { Test-Path -LiteralPath (Join-Path $install "backend\media\invoice.pdf") }
    Check "النسخ الاحتياطية القديمة باقية" { Test-Path -LiteralPath (Join-Path $install "backend\backups\erp-v3-backup-1.dump") }
    Check "السجلات باقية" { Test-Path -LiteralPath (Join-Path $install "logs\server.log") }
    Check "أُخذت نسخة قاعدة قبل التحديث" { @($script:Events | Where-Object { $_ -like "backup:erp_v3" }).Count -eq 1 }
    Check "الترحيل نُفِّذ بعد النسخ والنسخ" {
        $order = @($script:Events | Where-Object { $_ -like "backup:*" -or $_ -like "manage:*" })
        ($order.Count -ge 2) -and ($order[0] -like "backup:*") -and ($order[-1] -like "manage:migrate --noinput")
    }
    Check "اللقطة تحمل مسار نسخة القاعدة" {
        $meta = Get-Content -LiteralPath (Join-Path $result.Snapshot "upgrade.json") -Raw | ConvertFrom-Json
        ($meta.db_backup -eq $result.Backup) -and ($meta.db_name -eq "erp_v3")
    }
    Check "اللقطة بلا مرفقات ولا نسخ" {
        (-not (Test-Path -LiteralPath (Join-Path $result.Snapshot "install\backend\media"))) -and
        (-not (Test-Path -LiteralPath (Join-Path $result.Snapshot "install\backend\backups")))
    }
    Check "اللقطة فيها .env والترخيص" {
        (Test-Path -LiteralPath (Join-Path $result.Snapshot "install\.env")) -and
        (Test-Path -LiteralPath (Join-Path $result.Snapshot "install\license\license.json"))
    }

    Write-Host "2) الرجوع يعيد الكود والقاعدة معًا"
    $script:Events.Clear()
    $undo = Undo-ErpInstall -Target $install -Version $result.Snapshot -PgAdminPassword "test" -OnLine { param($line) }
    Check "الكود رجع للقديم" {
        (Get-Content -LiteralPath (Join-Path $install "backend\settings.py") -Raw) -match "old"
    }
    Check "الإصدار في VERSION.txt رجع" {
        (Get-Content -LiteralPath (Join-Path $install "VERSION.txt") -Raw) -match "old"
    }
    Check "القاعدة استُعيدت من نسخة الترقية نفسها" {
        @($script:Events | Where-Object { $_ -like ("restore:" + (Split-Path -Leaf $result.Backup) + "->erp_v3_rollback_*") }).Count -eq 1
    }
    Check "القاعدة الحالية أُزيحت لا حُذفت" {
        @($script:Events | Where-Object { $_ -like "rename:erp_v3->erp_v3_before_*" }).Count -eq 1
    }
    Check "تم تبديل قاعدة الرجوع مكان الحالية" {
        @($script:Events | Where-Object { $_ -like "rename:erp_v3_rollback_*->erp_v3" }).Count -eq 1
    }
    Check "لقطة للحالة قبل الرجوع (الرجوع نفسه قابل للعكس)" {
        @(Get-ChildItem -LiteralPath $script:VersionRoot -Directory | Where-Object {
                $meta = Join-Path $_.FullName "upgrade.json"
                (Test-Path -LiteralPath $meta) -and ((Get-Content -LiteralPath $meta -Raw | ConvertFrom-Json).label -eq "قبل الرجوع")
            }).Count -eq 1
    }

    Write-Host "3) الحمايات"
    $clientRoot = Join-Path $tempRoot "client"
    New-Item -ItemType Directory -Force -Path (Join-Path $clientRoot "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $clientRoot "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Check "يرفض تحديث مصدر بحزمة مترجمة" {
        $threw = $false
        try { $null = Update-ErpInstall -Target $install -Source $clientRoot -PgAdminPassword "test" } catch { $threw = $true }
        $threw
    }
    Check "يرفض مجلدًا ليس تثبيتًا" {
        $threw = $false
        try { $null = Get-ErpTargetLayout -Target (Join-Path $tempRoot "not-an-install") } catch { $threw = $true }
        $threw
    }
    Check "يرفض مجلد إصدارات داخل البرنامج" {
        $threw = $false
        try {
            $null = Invoke-ErpUpgradeHelper -Arguments @("snapshot", "--install", $install, "--versions", (Join-Path $install "versions"))
        } catch { $threw = $true }
        $threw
    }
    Check "عدد الإصدارات الافتراضي 3" { (Get-ErpVersionKeep) -eq 3 }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $script:VersionRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
