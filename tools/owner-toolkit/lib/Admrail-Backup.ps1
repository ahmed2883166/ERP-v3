#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : النسخ الاحتياطي والاستعادة
# pg_dump -Fc ثم تشفير بمفتاح البرنامج نفسه (BACKUP_ENCRYPTION_KEY) عبر
# py/erp_backup.py — أي نسخة تأخذها الأداة تُستعاد من داخل البرنامج أيضًا.
# لا تُكتب أي نسخة غير مشفرة على القرص.
# ============================================================================

function Get-BackupDirectory {
    $config = Get-ToolkitConfig
    if (-not [string]::IsNullOrWhiteSpace($config.BackupDir)) { return $config.BackupDir }
    $appRoot = Get-AppRoot
    return (Join-Path $appRoot "backups")
}

function Get-ErpBackupScript {
    return (Join-Path $script:ToolkitRoot "py\erp_backup.py")
}

function Get-ErpPythonEnvironment {
    <# متغيرات البيئة التي يحتاجها مساعد التشفير (من .env) #>
    $envPath = Get-EnvFilePath
    $values = Read-EnvFile -Path $envPath
    $env = @{ PYTHONIOENCODING = "utf-8"; PYTHONUTF8 = "1" }
    foreach ($key in @("BACKUP_ENCRYPTION_KEY", "BACKUP_ENCRYPTION_KEY_PREVIOUS", "BACKUP_ENCRYPTION_KEY_FILE", "SECRET_KEY", "FIELD_ENCRYPTION_KEY")) {
        if ($values.Contains($key) -and -not [string]::IsNullOrWhiteSpace($values[$key])) { $env[$key] = $values[$key] }
    }
    return $env
}

function Invoke-ErpBackupHelper {
    <# تشغيل مساعد التشفير وإرجاع خرجه #>
    param([string[]]$Arguments, [int]$TimeoutSec = 600)
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير موجود — شغّل «فحص المتطلبات» لمعرفة ما ينقص." }
    $script = Get-ErpBackupScript
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "ملف مساعد التشفير مفقود: $script" }
    $result = Invoke-Process -FilePath $python -Arguments (@($script) + $Arguments) -Environment (Get-ErpPythonEnvironment) -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) {
        throw (($result.Error + " " + $result.Output).Trim())
    }
    return $result.Output
}

function Test-BackupEncryptionKey {
    <# فحص أن المفتاح موجود وصالح وأن التشفير/الفك يعملان فعليًا #>
    try {
        $output = Invoke-ErpBackupHelper -Arguments @("selftest") -TimeoutSec 120
        return [pscustomobject]@{ Ok = $true; Detail = $output.Trim() }
    } catch {
        return [pscustomobject]@{ Ok = $false; Detail = $_.Exception.Message }
    }
}

function New-ErpBackup {
    <#
      نسخة مشفرة لقاعدة بيانات. تُعيد مسار الملف المشفر.
      لا تُحذف أي بيانات: النسخة تُؤخذ قبل العمليات الخطرة فقط كشبكة أمان.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [string]$Destination,
        [scriptblock]$OnLine
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.pg_dump) { throw "أداة pg_dump غير موجودة — ثبّت PostgreSQL 19 كاملًا." }
    if ([string]::IsNullOrEmpty($script:PgAdminPassword)) { throw "كلمة سر مدير PostgreSQL مطلوبة لأخذ نسخة احتياطية." }
    if (-not $Destination) { $Destination = Get-BackupDirectory }
    if (-not (Test-Path -LiteralPath $Destination -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $plain = Join-Path ([System.IO.Path]::GetTempPath()) ("erp-v3-$Database-$stamp.dump")
    $encrypted = Join-Path $Destination ("erp-v3-$Database-$stamp.dump")
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        if ($OnLine) { & $OnLine "أخذ نسخة من القاعدة $Database ..." }
        $dump = Invoke-Process -FilePath $tools.pg_dump -Arguments @(
            "-Fc", "--no-owner", "--no-privileges",
            "-h", $script:PgHost, "-p", [string]$script:PgPort,
            "-U", $script:PgAdminUser, "-d", $Database,
            "-f", $plain
        ) -Environment $env -TimeoutSec 3600
        if ($dump.ExitCode -ne 0) { throw ("فشل pg_dump: " + ($dump.Error + " " + $dump.Output).Trim()) }
        if (-not (Test-Path -LiteralPath $plain -PathType Leaf)) { throw "لم يُنتج pg_dump ملفًا." }

        $check = Invoke-Process -FilePath $tools.pg_restore -Arguments @("-l", $plain) -Environment $env -TimeoutSec 600
        if ($check.ExitCode -ne 0) { throw "ملف النسخة غير سليم (فشل فحص الفهرس)." }

        if ($OnLine) { & $OnLine "تشفير النسخة ..." }
        $null = Invoke-ErpBackupHelper -Arguments @("encrypt", $plain, $encrypted) -TimeoutSec 1800
        $null = Invoke-ErpBackupHelper -Arguments @("verify", $encrypted) -TimeoutSec 1800
        $size = (Get-Item -LiteralPath $encrypted).Length
        if ($size -lt 1024) { throw "النسخة المشفرة أصغر من المتوقع — لم تُعتمد." }
        Write-ToolkitLog ("نسخة احتياطية مشفرة: {0} ({1} بايت)" -f $encrypted, $size)
        if ($OnLine) { & $OnLine ("تم: " + $encrypted + "  (" + (Format-FileSize $size) + ")") }
        return $encrypted
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
    }
}

function Restore-ErpBackup {
    <#
      استعادة نسخة إلى قاعدة بيانات جديدة (لا تُلمس القاعدة الحالية).
      يرفض الاستعادة فوق قاعدة موجودة أو فوق قاعدة البرنامج الحالية.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [Parameter(Mandatory = $true)][string]$TargetDatabase,
        [string]$ActiveDatabase,
        [scriptblock]$OnLine
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.pg_restore) { throw "أداة pg_restore غير موجودة — ثبّت PostgreSQL 19 كاملًا." }
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "ملف النسخة غير موجود: $File" }
    if (-not (Test-PgName $TargetDatabase)) { throw "اسم قاعدة الاستعادة غير صالح." }
    if ($ActiveDatabase -and $TargetDatabase -eq $ActiveDatabase) {
        throw "لا يمكن الاستعادة فوق قاعدة البرنامج الحالية — اختر اسمًا جديدًا، ثم بدّل القاعدة من الأداة."
    }
    $existing = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $TargetDatabase) + ";") -Quiet
    if (-not [string]::IsNullOrWhiteSpace($existing)) { throw "توجد قاعدة بيانات بالاسم $TargetDatabase — اختر اسمًا جديدًا." }

    $plain = Join-Path ([System.IO.Path]::GetTempPath()) ("erp-restore-" + [guid]::NewGuid().ToString("N") + ".dump")
    $env = @{ PGPASSWORD = $script:PgAdminPassword; PGCLIENTENCODING = "UTF8" }
    try {
        if ($OnLine) { & $OnLine "فك تشفير النسخة والتحقق منها ..." }
        $null = Invoke-ErpBackupHelper -Arguments @("decrypt", $File, $plain) -TimeoutSec 1800
        $check = Invoke-Process -FilePath $tools.pg_restore -Arguments @("-l", $plain) -Environment $env -TimeoutSec 600
        if ($check.ExitCode -ne 0) { throw "الملف ليس نسخة pg_dump صالحة." }

        $owner = $null
        if ($OnLine) { & $OnLine "إنشاء قاعدة الاستعادة $TargetDatabase ..." }
        $owner = $script:PgAppRole
        if ([string]::IsNullOrWhiteSpace($owner)) { $owner = $script:PgAdminUser }
        $null = New-PgDatabase -Name $TargetDatabase -Owner $owner

        if ($OnLine) { & $OnLine "استعادة البيانات ..." }
        $restore = Invoke-Process -FilePath $tools.pg_restore -Arguments @(
            "--no-owner", "--no-privileges", "--exit-on-error",
            "-h", $script:PgHost, "-p", [string]$script:PgPort,
            "-U", $script:PgAdminUser, "-d", $TargetDatabase, $plain
        ) -Environment $env -TimeoutSec 7200
        if ($restore.ExitCode -ne 0) {
            throw ("فشل pg_restore: " + ($restore.Error + " " + $restore.Output).Trim() + " — قاعدة الاستعادة تُركت كما هي للمراجعة.")
        }

        $probe = Invoke-Psql -Sql "SELECT to_regclass('public.django_migrations') IS NOT NULL;" -Database $TargetDatabase -Quiet
        if ($probe.Trim() -ne 't') { throw "قاعدة الاستعادة لا تحتوي مخطط البرنامج — لم تُعتمد." }
        Write-ToolkitLog "استعادة ناجحة إلى قاعدة جديدة: $TargetDatabase من $File"
        if ($OnLine) { & $OnLine ("تمت الاستعادة إلى قاعدة: " + $TargetDatabase) }
        return $TargetDatabase
    } finally {
        if (Test-Path -LiteralPath $plain) { Remove-Item -LiteralPath $plain -Force -ErrorAction SilentlyContinue }
    }
}

function Get-BackupFileList {
    param([string]$Directory)
    if (-not $Directory) { $Directory = Get-BackupDirectory }
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) { return @() }
    return @(Get-ChildItem -LiteralPath $Directory -File -Filter "*.dump" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        ForEach-Object {
            [pscustomobject]@{
                Name = $_.Name
                Path = $_.FullName
                Size = (Format-FileSize $_.Length)
                Date = $_.LastWriteTime.ToString("yyyy-MM-dd HH:mm")
            }
        })
}
