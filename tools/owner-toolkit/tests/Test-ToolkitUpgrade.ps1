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

# مفتاح Fernet صالح لملفات الاختبار فقط (بيانات وهمية، مش سر حقيقي):
# التشفير في اللقطة بيرفض مفتاحًا غير صالح، فالاختبار لازم يحمل مفتاحًا سليمًا.
$script:TestBackupKey = "ZmDfcTF7_60GrrY167zsiPd67pEvs0ouS9aoYx7pGd0="
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Server.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")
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
$script:migrateExitCode = 0
function Invoke-ErpTargetManage {
    param($Layout, $Arguments, $OnLine, $TimeoutSec)
    $null = $script:Events.Add("manage:" + ($Arguments -join " "))
    return [pscustomobject]@{ ExitCode = $script:migrateExitCode; Output = "ok"; Error = "" }
}

# غلاف للتحقق: يسمح بمحاكاة فشل الفحص مع ترك بقية الأوامر تعمل طبيعيًا.
$script:forceVerifyFail = $false
$script:RealUpgradeHelper = ${function:Invoke-ErpUpgradeHelper}
function Invoke-ErpUpgradeHelper {
    param([string[]]$Arguments, [int]$TimeoutSec = 900)
    if ($script:forceVerifyFail -and $Arguments[0] -eq "verify") {
        return [pscustomobject]@{ ok = $false; problems = @("فشل محاكى في الفحص"); warnings = @(); version = ""; env_sha256 = "" }
    }
    return (& $script:RealUpgradeHelper -Arguments $Arguments -TimeoutSec $TimeoutSec)
}

$tempRoot = New-TempRoot
try {
    Write-Host "1) التحديث يحفظ بيانات العميل ويغيّر الكود"
    $install = New-FakeInstall -Root (Join-Path $tempRoot "install") -Mark "old"
    $package = New-FakePackage -Root (Join-Path $tempRoot "package") -Mark "new"
    $envBefore = Get-Content -LiteralPath (Join-Path $install ".env") -Raw
    $result = Update-ErpInstall -Target $install -Source $package -PgAdminPassword "test" -NoRestart -OnLine { param($line) }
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
    Check "اللقطة فيها .env (أو نسخته المشفّرة) والترخيص" {
        ((Test-Path -LiteralPath (Join-Path $result.Snapshot "install\.env")) -or
         (Test-Path -LiteralPath (Join-Path $result.Snapshot "install\.env.enc"))) -and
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

    Write-Host "2ب) تثبيت بشكل الحزمة: .env في system\"
    $clientInstall = Join-Path $tempRoot "client-install"
    foreach ($folder in @("system", "system\license", "system\data\media")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $clientInstall $folder) | Out-Null
    }
    Set-Content -LiteralPath (Join-Path $clientInstall "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $clientInstall "system\erp-backend.exe") -Value "MZ-old" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $clientInstall "system\.env") -Value "SECRET_KEY=client`nBACKUP_ENCRYPTION_KEY=$script:TestBackupKey`nDATABASE_URL=postgres://erp:pass@127.0.0.1:5432/erp_v3" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $clientInstall "system\license\license.json") -Value "{}" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $clientInstall "system\data\media\a.pdf") -Value "%PDF" -Encoding UTF8
    $clientPackage = Join-Path $tempRoot "client-package"
    New-Item -ItemType Directory -Force -Path (Join-Path $clientPackage "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $clientPackage "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $clientPackage "system\erp-backend.exe") -Value "MZ-new" -Encoding UTF8
    $script:Events.Clear()
    $clientResult = Update-ErpInstall -Target $clientInstall -Source $clientPackage -PgAdminPassword "test" -NoRestart
    Check "تحديث الحزمة عدّى الفحص (.env في system)" { $null -ne $clientResult }
    Check "system\.env باقٍ كما هو" { (Get-Content -LiteralPath (Join-Path $clientInstall "system\.env") -Raw) -match "SECRET_KEY=client" }
    Check "اللقطة تحفظ system\.env (أو نسخته المشفّرة)" {
        (Test-Path -LiteralPath (Join-Path $clientResult.Snapshot "install\system\.env")) -or
        (Test-Path -LiteralPath (Join-Path $clientResult.Snapshot "install\system\.env.enc"))
    }
    Check "المرفقات لم تدخل اللقطة" { -not (Test-Path -LiteralPath (Join-Path $clientResult.Snapshot "install\system\data")) }
    Set-Content -LiteralPath (Join-Path $clientInstall "system\erp-backend.exe") -Value "MZ-broken" -Encoding UTF8
    $null = Undo-ErpInstall -Target $clientInstall -Version $clientResult.Snapshot -PgAdminPassword "test"
    Check "الرجوع يرجّع الكود وsystem\.env" { ((Get-Content -LiteralPath (Join-Path $clientInstall "system\erp-backend.exe") -Raw).Trim() -eq "MZ-old") -and (Test-Path -LiteralPath (Join-Path $clientInstall "system\.env")) }

    Write-Host "4) فشل الترحيل => رجوع تلقائي بلا حالة نصف محدَّثة"
    $failInstall = New-FakeInstall -Root (Join-Path $tempRoot "install-migrate-fail") -Mark "old"
    $failPackage = New-FakePackage -Root (Join-Path $tempRoot "package-migrate-fail") -Mark "new"
    $script:migrateExitCode = 1
    $script:Events.Clear()
    $migrateError = $null
    try { $null = Update-ErpInstall -Target $failInstall -Source $failPackage -PgAdminPassword "test" -NoRestart } catch { $migrateError = $_.Exception.Message }
    $script:migrateExitCode = 0
    Check "الرسالة تقول إن النسخة القديمة رجعت شغالة" { $migrateError -match "رجعت شغالة" }
    Check "الكود رجع للقديم تلقائيًا" { (Get-Content -LiteralPath (Join-Path $failInstall "backend\settings.py") -Raw) -match "old" }
    Check "القاعدة استُعيدت تلقائيًا من نسخة الترقية" { @($script:Events | Where-Object { $_ -like "restore:*" }).Count -eq 1 }
    Check "الرسالة فيها مسار اللقطة ونسخة القاعدة" { ($migrateError -match "لقطة الإصدار السابق") -and ($migrateError -match "نسخة القاعدة قبل التحديث") }

    Write-Host "5) فشل الفحص بعد النسخ => رجوع تلقائي"
    $verifyInstall = New-FakeInstall -Root (Join-Path $tempRoot "install-verify-fail") -Mark "old"
    $verifyPackage = New-FakePackage -Root (Join-Path $tempRoot "package-verify-fail") -Mark "new"
    $script:forceVerifyFail = $true
    $script:Events.Clear()
    $verifyError = $null
    try { $null = Update-ErpInstall -Target $verifyInstall -Source $verifyPackage -PgAdminPassword "test" -NoRestart } catch { $verifyError = $_.Exception.Message }
    $script:forceVerifyFail = $false
    Check "الكود رجع للقديم بعد فشل الفحص" { (Get-Content -LiteralPath (Join-Path $verifyInstall "backend\settings.py") -Raw) -match "old" }
    Check "الرسالة تشرح سبب فشل الفحص" { $verifyError -match "فحص ما بعد التحديث" }
    Check "الرسالة تقول إن النسخة القديمة رجعت" { $verifyError -match "رجعت شغالة" }
    Check "لم يُنفَّذ ترحيل بعد فشل الفحص" { @($script:Events | Where-Object { $_ -like "manage:*" }).Count -eq 0 }

    Write-Host "2ج) تثبيت حزمة + تحديث فاشل => رجوع تلقائي وsystem\.env سليم"
    $cfInstall = Join-Path $tempRoot "client-fail"
    foreach ($folder in @("system", "system\license", "system\data\media")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $cfInstall $folder) | Out-Null
    }
    Set-Content -LiteralPath (Join-Path $cfInstall "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cfInstall "system\erp-backend.exe") -Value "MZ-old" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cfInstall "system\.env") -Value "SECRET_KEY=client`nDATABASE_URL=postgres://erp:pass@127.0.0.1:5432/erp_v3" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cfInstall "system\license\license.json") -Value "{}" -Encoding UTF8
    $cfPackage = Join-Path $tempRoot "client-package-fail"
    New-Item -ItemType Directory -Force -Path (Join-Path $cfPackage "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $cfPackage "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cfPackage "system\erp-backend.exe") -Value "MZ-new" -Encoding UTF8
    $script:migrateExitCode = 1
    $script:Events.Clear()
    $cfError = $null
    try { $null = Update-ErpInstall -Target $cfInstall -Source $cfPackage -PgAdminPassword "test" -NoRestart } catch { $cfError = $_.Exception.Message }
    $script:migrateExitCode = 0
    Check "تحديث الحزمة الفاشل رجّع الكود القديم" { (Get-Content -LiteralPath (Join-Path $cfInstall "system\erp-backend.exe") -Raw).Trim() -eq "MZ-old" }
    Check "system\.env سليم بعد الرجوع التلقائي" { (Get-Content -LiteralPath (Join-Path $cfInstall "system\.env") -Raw) -match "SECRET_KEY=client" }
    Check "الرسالة تقول إن النسخة القديمة رجعت" { $cfError -match "رجعت شغالة" }
    Check "المرفقات ما اتلمستش" { Test-Path -LiteralPath (Join-Path $cfInstall "system\data\media") }

    Write-Host "6) حمايات الرجوع: لقطة تثبيت آخر + بقاء لقطة الرجوع في التدوير"
    $otherInstall = New-FakeInstall -Root (Join-Path $tempRoot "other-install") -Mark "other"
    $otherPackage = New-FakePackage -Root (Join-Path $tempRoot "other-package") -Mark "newer"
    $otherResult = Update-ErpInstall -Target $otherInstall -Source $otherPackage -PgAdminPassword "test" -NoRestart
    $threwOther = $false
    $otherError = ""
    try { $null = Undo-ErpInstall -Target $install -Version $otherResult.Snapshot -PgAdminPassword "test" } catch { $threwOther = $true; $otherError = $_.Exception.Message }
    Check "يرفض الرجوع بلقطة تثبيت آخر" { $threwOther -and ($otherError -match "تثبيت تاني") }

    $oldSnapshot = Join-Path $script:VersionRoot "20200101-000000"
    New-Item -ItemType Directory -Force -Path (Join-Path $oldSnapshot "install") | Out-Null
    $oldMeta = [ordered]@{ install = $install; label = "قديمة"; version = "v0"; db_backup = "" }
    ($oldMeta | ConvertTo-Json) | Set-Content -LiteralPath (Join-Path $oldSnapshot "upgrade.json") -Encoding UTF8
    $oldRestored = $null
    try { $oldRestored = Undo-ErpInstall -Target $install -Version $oldSnapshot -PgAdminPassword "test" } catch { $oldRestored = $null }
    Check "الرجوع للقطة أقدم من الحد يشتغل (لم تُمسح في التدوير)" { ($null -ne $oldRestored) -and (Test-Path -LiteralPath $oldSnapshot) }

    Write-Host "7) دورة Client كاملة: لقطة ← تحديث ← بصمة .env ← فشل ← رجوع"
    $cycleInstall = Join-Path $tempRoot "client-cycle"
    foreach ($folder in @("system", "system\license", "system\data\media")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $cycleInstall $folder) | Out-Null
    }
    Set-Content -LiteralPath (Join-Path $cycleInstall "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cycleInstall "system\erp-backend.exe") -Value "MZ-old" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cycleInstall "system\.env") -Value "SECRET_KEY=client`nBACKUP_ENCRYPTION_KEY=$script:TestBackupKey`nDATABASE_URL=postgres://erp:pass@127.0.0.1:5432/erp_v3" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cycleInstall "system\license\license.json") -Value '{"id":"client-1"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cycleInstall "system\data\media\a.pdf") -Value "%PDF" -Encoding UTF8
    $envShaBefore = (Get-FileHash -LiteralPath (Join-Path $cycleInstall "system\.env") -Algorithm SHA256).Hash
    $cyclePackage = Join-Path $tempRoot "client-cycle-package"
    New-Item -ItemType Directory -Force -Path (Join-Path $cyclePackage "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $cyclePackage "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cyclePackage "system\erp-backend.exe") -Value "MZ-new" -Encoding UTF8
    $cycleResult = Update-ErpInstall -Target $cycleInstall -Source $cyclePackage -PgAdminPassword "test" -NoRestart
    Check "تحديث Client نجح والكود اتغيّر" { ((Get-Content -LiteralPath (Join-Path $cycleInstall "system\erp-backend.exe") -Raw).Trim() -eq "MZ-new") }
    Check "بصمة system\.env ما اتغيّرتش بعد التحديث" { (Get-FileHash -LiteralPath (Join-Path $cycleInstall "system\.env") -Algorithm SHA256).Hash -eq $envShaBefore }
    Check "اللقطة فيها system\.env (أو نسخته المشفّرة)" {
        (Test-Path -LiteralPath (Join-Path $cycleResult.Snapshot "install\system\.env")) -or (Test-Path -LiteralPath (Join-Path $cycleResult.Snapshot "install\system\.env.enc"))
    }
    # الحالة قبل المحاولة الفاشلة: الكود "MZ-new" (من التحديث الناجح فوق)
    $exeBeforeFailure = (Get-Content -LiteralPath (Join-Path $cycleInstall "system\erp-backend.exe") -Raw).Trim()
    $script:migrateExitCode = 1
    $cycleError = $null
    try { $null = Update-ErpInstall -Target $cycleInstall -Source $cyclePackage -PgAdminPassword "test" -NoRestart } catch { $cycleError = $_.Exception.Message }
    $script:migrateExitCode = 0
    Check "التحديث الفاشل رجّع تلقائيًا في وضع Client" { ($cycleError -match "رجعت شغالة") -and ((Get-Content -LiteralPath (Join-Path $cycleInstall "system\erp-backend.exe") -Raw).Trim() -eq $exeBeforeFailure) }
    Check "الرجوع أعاد system\.env ببصمته" { (Test-Path -LiteralPath (Join-Path $cycleInstall "system\.env")) -and ((Get-FileHash -LiteralPath (Join-Path $cycleInstall "system\.env") -Algorithm SHA256).Hash -eq $envShaBefore) }
    Check "الرجوع أعاد الترخيص" { (Get-Content -LiteralPath (Join-Path $cycleInstall "system\license\license.json") -Raw) -match "client-1" }
    Check "المرفقات لم تُمس في الدورة" { Test-Path -LiteralPath (Join-Path $cycleInstall "system\data\media\a.pdf") }

    Write-Host "3) الحمايات"
    $clientRoot = Join-Path $tempRoot "client"
    New-Item -ItemType Directory -Force -Path (Join-Path $clientRoot "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $clientRoot "system\client.json") -Value '{"exe":"erp-backend.exe"}' -Encoding UTF8
    Check "يرفض تحديث مصدر بحزمة مترجمة" {
        $threw = $false
        try { $null = Update-ErpInstall -Target $install -Source $clientRoot -PgAdminPassword "test" -NoRestart } catch { $threw = $true }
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

    Write-Host "4) مسار الحزمة كما يُدخله المالك"
    # تثبيت مستقل: الخطوات اللي فوق بتستعيد لقطات قديمة على $install فتفضى كوده
    $pathInstall = New-FakeInstall -Root (Join-Path $tempRoot "path-install") -Mark "path"
    Check "يقبل جذر الحزمة كما هو" {
        $resolved = Resolve-ErpPackageSource -Source $pathInstall
        ($resolved.Kind -eq "folder") -and ($resolved.Root -eq $pathInstall)
    }
    Check "اختيار مجلد backend يصعد للجذر الصح" {
        $resolved = Resolve-ErpPackageSource -Source (Join-Path $pathInstall "backend")
        ($resolved.Root -eq $pathInstall) -and ($resolved.Note -ne "")
    }
    Check "ينظّف علامات التنصيص والمسافات" {
        $resolved = Resolve-ErpPackageSource -Source ('  "' + $pathInstall + '"  ')
        $resolved.Root -eq $pathInstall
    }
    Check "رسالة عربية واضحة للمسار الغلط (لا «حدث خطأ غير متوقع»)" {
        $threw = ""
        try { $null = Resolve-ErpPackageSource -Source (Join-Path $tempRoot "missing-package") } catch { $threw = $_.Exception.Message }
        ($threw -match "المسار غير موجود") -and ($threw -match "ZIP")
    }
    Check "فشل المسار يقع قبل إيقاف البرنامج وأي تغيير" {
        $state = [pscustomobject]@{ Step = ""; Snapshot = ""; Backup = ""; Ok = $false; Error = ""; Restarted = $false }
        try { $null = Update-ErpInstall -Target $pathInstall -Source (Join-Path $tempRoot "missing-package") -State ([ref]$state) -NoRestart } catch { }
        ($state.Step -eq "") -and ($state.Snapshot -eq "")
    }
    Write-Host "8) بوابة الواجهة: حزمة فيها dist = مفيش بناء ولا Node"
    # تثبيت مستقل عن اللي فوق: الفحص هنا عن بوابة الواجهة مش عن أثر خطوات سابقة
    $gateInstall = New-FakeInstall -Root (Join-Path $tempRoot "gate-install") -Mark "gate"
    $pkgBuilt = New-FakePackage -Root (Join-Path $tempRoot "package-built") -Mark "built"
    New-Item -ItemType Directory -Force -Path (Join-Path $pkgBuilt "frontend\dist") | Out-Null
    Set-Content -LiteralPath (Join-Path $pkgBuilt "frontend\package.json") -Value '{ "engines": { "node": "^20.19.0 || >=22.12.0" } }' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $pkgBuilt "frontend\dist\index.html") -Value "<html>built</html>" -Encoding UTF8
    $script:buildCalls = 0
    function Build-ErpFrontend {
        param([string]$AppRoot = "", [scriptblock]$OnLine, [int]$TimeoutSec = 3600, [switch]$Force)
        $script:buildCalls++
        throw "البناء مش مسموح في الفحص ده"
    }
    $builtResult = $null
    $builtError = ""
    try { $builtResult = Update-ErpInstall -Target $gateInstall -Source $pkgBuilt -PgAdminPassword "test" -NoRestart } catch { $builtError = $_.Exception.Message }
    Check "حزمة فيها dist: مفيش نداء للبناء خالص" { ($script:buildCalls -eq 0) -and ($builtError -eq "") }
    Check "حزمة فيها dist: الواجهة الجاهزة وصلت التثبيت" {
        (Test-Path -LiteralPath (Join-Path $gateInstall "frontend\dist\index.html")) -and
        ((Get-Content -LiteralPath (Join-Path $gateInstall "frontend\dist\index.html") -Raw) -match "built")
    }
    Check "التقرير يقول الواجهة من الحزمة (مش مبنية الآن)" { ($builtResult) -and ($builtResult.FrontendBuilt -eq $false) }

    Write-Host "9) فحص Node قبل أي تغيير (حزمة بلا dist)"
    $pkgSource = New-FakePackage -Root (Join-Path $tempRoot "package-source") -Mark "src"
    New-Item -ItemType Directory -Force -Path (Join-Path $pkgSource "frontend") | Out-Null
    Set-Content -LiteralPath (Join-Path $pkgSource "frontend\package.json") -Value '{ "engines": { "node": "^20.19.0 || >=22.12.0" } }' -Encoding UTF8
    # Node قديم على "الجهاز": الفحص المبكر لازم يوقّف قبل أي نسخة أو لقطة.
    function Get-NodeRuntimeStatus {
        param([string]$AppRoot)
        return [pscustomobject]@{ Found = $true; NpmPath = ""; NodePath = ""; Version = "v18.20.4"; Root = "" }
    }
    $nodeState = [pscustomobject]@{ Step = ""; Snapshot = ""; Backup = ""; Ok = $false; Error = ""; Restarted = $false }
    $nodeError = ""
    try { $null = Update-ErpInstall -Target $gateInstall -Source $pkgSource -PgAdminPassword "test" -State ([ref]$nodeState) -NoRestart } catch { $nodeError = $_.Exception.Message }
    Check "يتوقف في خطوة فحص Node برسالة فيها الرقم المطلوب" { ($nodeState.Step -eq "فحص Node قبل التحديث") -and ($nodeError -match "20\.19") }
    Check "ولا ياخد نسخة قاعدة ولا لقطة قبل التوقف" { ($nodeState.Backup -eq "") -and ($nodeState.Snapshot -eq "") }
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
