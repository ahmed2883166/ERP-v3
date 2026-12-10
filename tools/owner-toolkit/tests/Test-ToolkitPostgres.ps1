#requires -Version 5.1
# ============================================================================
# اختبار تكاملي حقيقي لوحدة PostgreSQL والنسخ الاحتياطي.
# يحتاج خادم PostgreSQL يعمل (يفضّل قاعدة اختبار وليس قاعدة البرنامج).
#
#   powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitPostgres.ps1 `
#       -HostName 127.0.0.1 -Port 5432 -AdminUser postgres -AdminPassword "****"
#
# ينشئ دورًا وقاعدة باسم يبدأ بـ toolkit_test_ ثم ينظّف كل شيء في النهاية.
# ============================================================================
param(
    [string]$HostName = "127.0.0.1",
    [int]$Port = 5432,
    [string]$AdminUser = "postgres",
    [string]$AdminPassword = "",
    [switch]$SkipBackupTest
)

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Backup.ps1")

$script:Failures = 0
$script:Checks = 0
function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        $result = & $Condition
        if ($result -eq $true) { Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green }
        else { $script:Failures++; Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

$suffix = Get-Date -Format "HHmmss"
$roleName = "toolkit_test_role_$suffix"
$dbName = "toolkit_test_db_$suffix"
$dbCopy = "toolkit_test_copy_$suffix"
$restoredDb = "toolkit_test_restored_$suffix"
$rolePassword = New-StrongPassword -Length 24
$backupFile = $null

Set-PgEndpoint -HostName $HostName -Port $Port
Set-PgAdminCredential -User $AdminUser -Password $AdminPassword

try {
    Write-Host "0) الاتصال بخادم الاختبار"
    Check "بيانات مدير PostgreSQL صالحة" { Test-PgAdminCredential }
    $serverVersion = Get-PgServerVersion
    Write-Host ("     إصدار الخادم: " + $serverVersion)
    Check "قراءة إصدار الخادم" { -not [string]::IsNullOrWhiteSpace($serverVersion) }

    Write-Host "1) الأدوار"
    $null = New-PgRole -Name $roleName -Password $rolePassword -CanCreateDatabase
    $roles = Get-PgRoleList
    Check "أُنشئ الدور" { (@($roles | Where-Object { $_.Name -eq $roleName }).Count) -eq 1 }
    Check "الدور يملك CREATEDB" { ($roles | Where-Object { $_.Name -eq $roleName }).CreateDb -eq $true }
    Check "الدور يسمح بالدخول" { ($roles | Where-Object { $_.Name -eq $roleName }).Login -eq $true }

    Write-Host "2) قواعد البيانات"
    $null = New-PgDatabase -Name $dbName -Owner $roleName
    $databases = Get-PgDatabaseList -ActiveDatabase $dbName
    Check "أُنشئت القاعدة" { (@($databases | Where-Object { $_.Name -eq $dbName }).Count) -eq 1 }
    Check "المالك صحيح" { ($databases | Where-Object { $_.Name -eq $dbName }).Owner -eq $roleName }
    Check "تُعلَّم كقاعدة البرنامج الحالية" { ($databases | Where-Object { $_.Name -eq $dbName }).Active -eq $true }
    Check "لا تحتوي جداول البرنامج بعد" { ($databases | Where-Object { $_.Name -eq $dbName }).IsErp -eq $false }

    $connection = Test-PgAppConnection -Database $dbName -User $roleName -Password $rolePassword
    Check "اتصال التطبيق بالدور والقاعدة الجديدة" { $connection.Ok -eq $true }
    Check "لا يوجد سجل ترحيلات بعد" { $connection.HasMigrations -eq $false }

    Write-Host "3) الصلاحيات وكلمة السر"
    Set-PgRoleLogin -Name $roleName -Enabled $false
    $roles = Get-PgRoleList
    Check "تعطيل الدخول" { ($roles | Where-Object { $_.Name -eq $roleName }).Login -eq $false }
    Set-PgRoleLogin -Name $roleName -Enabled $true
    $roles = Get-PgRoleList
    Check "إعادة تشغيل الدخول" { ($roles | Where-Object { $_.Name -eq $roleName }).Login -eq $true }
    $newPassword = New-StrongPassword -Length 24
    Set-PgRolePassword -Name $roleName -Password $newPassword
    Check "كلمة السر الجديدة تعمل" { (Test-PgAppConnection -Database $dbName -User $roleName -Password $newPassword).Ok -eq $true }
    # (لا نتحقق من رفض كلمة السر القديمة هنا: خادم الاختبار قد يعمل بـtrust فلا يفحص كلمات السر أصلًا)

    Write-Host "4) جدول بيانات للاختبار"
    # django_migrations يحاكي مخطط البرنامج حتى يمر فحص الاستعادة الحقيقي
    $null = Invoke-Psql -Sql ("CREATE TABLE django_migrations (id serial primary key, app varchar(255), name varchar(255), applied timestamptz);" +
        " INSERT INTO django_migrations (app, name, applied) VALUES ('core', '0001_initial', now());" +
        " CREATE TABLE toolkit_demo (id serial primary key, note text);" +
        " INSERT INTO toolkit_demo (note) VALUES ('مرحبا'), ('backup test');") -Database $dbName
    $count = Invoke-Psql -Sql "SELECT count(*) FROM toolkit_demo;" -Database $dbName
    Check "أُدخلت صفوف الاختبار" { [int]$count.Trim() -eq 2 }

    if (-not $SkipBackupTest) {
        Write-Host "5) نسخة احتياطية مشفرة واستعادة"
        $envPath = Join-Path ([System.IO.Path]::GetTempPath()) ("toolkit-env-" + $suffix + ".env")
        $key = New-FernetKey
        Set-EnvValues -Path $envPath -Values ([ordered]@{ BACKUP_ENCRYPTION_KEY = $key; SECRET_KEY = (New-UrlSafeSecret) })
        # نجعل مساعد التشفير يقرأ هذا الملف عبر متغيرات البيئة
        $env:BACKUP_ENCRYPTION_KEY = $key
        $script:PgAppRole = $roleName
        $destination = Join-Path ([System.IO.Path]::GetTempPath()) ("toolkit-backups-" + $suffix)
        New-Item -ItemType Directory -Force -Path $destination | Out-Null
        $backupFile = New-ErpBackup -Database $dbName -Destination $destination
        Check "أُخذت نسخة احتياطية" { Test-Path -LiteralPath $backupFile -PathType Leaf }
        Check "النسخة مشفرة (ليست pg_dump صريحًا)" {
            $head = [System.IO.File]::ReadAllBytes($backupFile)[0..7]
            ([System.Text.Encoding]::ASCII.GetString($head)) -eq "ERPBKENC"
        }
        $info = Invoke-ErpBackupHelper -Arguments @("verify", $backupFile)
        Check "النسخة تُتحقق بمفتاحها" { $info -match "OK" }
        $null = Restore-ErpBackup -File $backupFile -TargetDatabase $restoredDb -ActiveDatabase $dbName
        $restoredCount = Invoke-Psql -Sql "SELECT count(*) FROM toolkit_demo;" -Database $restoredDb
        Check "الاستعادة إلى قاعدة جديدة نقلت البيانات" { [int]$restoredCount.Trim() -eq 2 }
        Check "الاستعادة لا تلمس القاعدة الأصلية" { [int](Invoke-Psql -Sql "SELECT count(*) FROM toolkit_demo;" -Database $dbName).Trim() -eq 2 }
        Remove-Item Env:BACKUP_ENCRYPTION_KEY -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $envPath -Force -ErrorAction SilentlyContinue
    }

    Write-Host "6) إعادة التسمية والحذف"
    $null = Rename-PgDatabase -OldName $dbName -NewName $dbCopy
    $databases = Get-PgDatabaseList -ActiveDatabase $dbCopy
    Check "أُعيدت التسمية" { (@($databases | Where-Object { $_.Name -eq $dbCopy }).Count) -eq 1 }
    Remove-PgDatabase -Name $dbCopy
    $databases = Get-PgDatabaseList
    Check "حُذفت القاعدة" { (@($databases | Where-Object { $_.Name -eq $dbCopy }).Count) -eq 0 }
    if ($restoredDb) {
        try { Remove-PgDatabase -Name $restoredDb } catch { }
    }
    Remove-PgRole -Name $roleName
    $roles = Get-PgRoleList
    Check "حُذف الدور" { (@($roles | Where-Object { $_.Name -eq $roleName }).Count) -eq 0 }
} finally {
    # تنظيف ما تبقى عند أي فشل
    try { if ($backupFile -and (Test-Path -LiteralPath $backupFile)) { Remove-Item -LiteralPath $backupFile -Force } } catch { }
    foreach ($name in @($dbCopy, $restoredDb, $dbName)) {
        try {
            $exists = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $name) + ";") -Quiet
            if (-not [string]::IsNullOrWhiteSpace($exists)) { Remove-PgDatabase -Name $name }
        } catch { }
    }
    try { Remove-PgRole -Name $roleName -KeepRole "" } catch { }
    Clear-PgAdminCredential
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل فحوص PostgreSQL: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
