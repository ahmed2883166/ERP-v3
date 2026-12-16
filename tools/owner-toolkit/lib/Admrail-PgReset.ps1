#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : إعادة تعيين كلمة سر مدير PostgreSQL
# تُستخدم فقط عند نسيان كلمة سر postgres على خادم محلي.
# الطريقة: نسخة من pg_hba.conf ← trust مؤقت لـ127.0.0.1 و::1 ← إعادة تشغيل الخدمة
# ← ALTER USER ← إرجاع الملف الأصلي وإعادة التشغيل (في finally دائمًا).
# لا تُفترض نسخة معيّنة: الخدمة ومجلد البيانات يُكتشفان من التثبيت.
# ============================================================================

function Get-PgDataDirectory {
    <# مجلد data لخدمة PostgreSQL المحددة: من وسائط الخدمة، ثم الريجستري، ثم جوار مجلد bin #>
    param([string]$ServiceName, [string]$BinDir)
    $candidates = @()
    if ($ServiceName -and $env:OS -eq "Windows_NT") {
        try {
            $service = Get-CimInstance -ClassName Win32_Service -Filter ("Name='" + $ServiceName + "'") -ErrorAction Stop
            if ($service.PathName -match '-D\s+"?([^"]+)"?') { $candidates += $Matches[1].Trim('"') }
        } catch { }
    }
    if ($env:OS -eq "Windows_NT") {
        try {
            $root = "HKLM:\SOFTWARE\PostgreSQL\Installations"
            if (Test-Path -LiteralPath $root) {
                foreach ($key in (Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue)) {
                    $props = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
                    if ($props -and ($props.PSObject.Properties.Name -contains "Data Directory")) {
                        $candidates += [string]$props."Data Directory"
                    }
                }
            }
        } catch { }
    }
    if ($BinDir) { $candidates += (Join-Path (Split-Path -Parent $BinDir) "data") }
    foreach ($candidate in $candidates) {
        if ([string]::IsNullOrWhiteSpace($candidate)) { continue }
        if (Test-Path -LiteralPath (Join-Path $candidate "pg_hba.conf") -PathType Leaf) { return $candidate }
    }
    return ""
}

function Convert-PgHbaToLocalTrust {
    <# يحوّل أسطر الاتصال المحلي (127.0.0.1/32 و ::1/128) إلى trust ويترك أي سطر آخر كما هو #>
    param([string[]]$Lines = @())
    $out = @()
    $changed = 0
    foreach ($line in $Lines) {
        if ($line -match '^\s*(host|hostssl|hostnossl)\s+(\S+)\s+(\S+)\s+(127\.0\.0\.1/32|::1/128)\s+(\S+)(.*)$') {
            $out += ($Matches[1] + "`t" + $Matches[2] + "`t" + $Matches[3] + "`t" + $Matches[4] + "`ttrust" + $Matches[6])
            $changed++
        } else {
            $out += $line
        }
    }
    return [pscustomobject]@{ Lines = $out; Changed = $changed }
}

function Invoke-PsqlNoPassword {
    <# psql بلا كلمة سر — يُستدعى فقط بعد تحويل الاتصال المحلي إلى trust #>
    param(
        [Parameter(Mandatory = $true)][string]$Sql,
        [string]$Database = "postgres",
        [int]$TimeoutSec = 60
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.psql) { throw "أدوات PostgreSQL (psql) غير موجودة — ثبّت PostgreSQL كاملًا." }
    $endpoint = Get-PgEndpoint
    $envMap = @{ PGCLIENTENCODING = "UTF8"; PGPASSWORD = "" }
    $arguments = @(
        "-X", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", $endpoint.HostName,
        "-p", [string]$endpoint.Port,
        "-U", $script:PgAdminUser,
        "-d", $Database,
        "-A", "-t",
        "-f", "-"
    )
    $result = Invoke-Process -FilePath $tools.psql -Arguments $arguments -Environment $envMap -StandardInput ($Sql.TrimEnd() + "`n") -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) {
        throw ("PostgreSQL رفض الأمر: " + (($result.Error + " " + $result.Output).Trim()))
    }
    return $result.Output
}

function Wait-PgServiceRunning {
    <# ينتظر عودة الخدمة إلى حالة التشغيل بعد إعادة التشغيل #>
    param([Parameter(Mandatory = $true)][string]$ServiceName, [int]$WaitSeconds = 60)
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $service = Get-Service -Name $ServiceName -ErrorAction Stop
            if ([string]$service.Status -eq "Running") { return $true }
        } catch { }
        Start-Sleep -Milliseconds 700
    }
    throw ("الخدمة " + $ServiceName + " لم ترجع إلى حالة التشغيل خلال " + $WaitSeconds + " ثانية.")
}

function Restart-PgService {
    param([Parameter(Mandatory = $true)][string]$ServiceName)
    try {
        Restart-Service -Name $ServiceName -Force -ErrorAction Stop
    } catch {
        throw ("تعذّرت إعادة تشغيل خدمة PostgreSQL (" + $ServiceName + "): " + $_.Exception.Message + " — شغّل الأداة كمسؤول.")
    }
    return (Wait-PgServiceRunning -ServiceName $ServiceName)
}

function Reset-PgAdminPassword {
    <#
      إعادة تعيين كلمة سر مدير PostgreSQL محليًا.
      تحتاج -Confirm صريحًا. ترجع Ok و Set و BackupPath و HbaPath و ServiceName و DataDirectory.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$NewPassword,
        [switch]$Confirm,
        [string]$AdminUser = "postgres",
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if (-not $Confirm) { throw "إعادة تعيين كلمة سر postgres تحتاج تأكيدًا صريحًا من المستخدم." }
    if ($env:OS -ne "Windows_NT") { throw "إعادة تعيين كلمة السر متاحة على ويندوز فقط." }
    if ([string]::IsNullOrWhiteSpace($NewPassword)) { throw "كلمة السر الجديدة فارغة." }

    $tools = Get-PgTools
    if (-not $tools -or -not $tools.psql) { throw "أدوات PostgreSQL (psql) غير موجودة — ثبّت PostgreSQL كاملًا (فيه Command Line Tools)." }
    $localPostgres = Get-PostgresLocalStatus
    if (-not $localPostgres.Installed) { throw "لم أجد تثبيت PostgreSQL على هذا الجهاز." }
    $serviceName = [string]$localPostgres.ServiceName
    if ([string]::IsNullOrWhiteSpace($serviceName)) { throw "لم أجد خدمة PostgreSQL على هذا الجهاز — شغّل الأداة كمسؤول أو ابدأ الخدمة يدويًا." }
    if ($localPostgres.Port -gt 0) { Set-PgEndpoint -Port $localPostgres.Port }

    $dataDir = Get-PgDataDirectory -ServiceName $serviceName -BinDir $tools.BinDir
    if ([string]::IsNullOrWhiteSpace($dataDir)) { throw "لم أجد مجلد بيانات PostgreSQL (data) للتثبيت الموجود." }
    $hbaPath = Join-Path $dataDir "pg_hba.conf"
    if (-not (Test-Path -LiteralPath $hbaPath -PathType Leaf)) { throw ("ملف pg_hba.conf غير موجود في: " + $dataDir) }

    Say ("الخطوة 1 من 6: نسخة احتياطية من pg_hba.conf ...")
    $original = [System.IO.File]::ReadAllBytes($hbaPath)
    $backupPath = Join-Path $dataDir ("pg_hba.conf.admrail-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    [System.IO.File]::WriteAllBytes($backupPath, $original)
    Say ("نسخة احتياطية: " + $backupPath)

    $setOk = $false
    try {
        Say "الخطوة 2 من 6: تحويل الاتصال المحلي إلى trust مؤقتًا ..."
        $text = [System.IO.File]::ReadAllText($hbaPath)
        $lines = $text -split "`r?`n"
        $converted = Convert-PgHbaToLocalTrust -Lines $lines
        if ($converted.Changed -lt 1) {
            throw "لم أجد سطر اتصال محلي (127.0.0.1/32 أو ::1/128) في pg_hba.conf — لن أغيّر أي شيء."
        }
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($hbaPath, ($converted.Lines -join "`r`n"), $utf8)
        Say ("حُوّل " + $converted.Changed + " سطرًا إلى trust مؤقتًا.")

        Say "الخطوة 3 من 6: إعادة تشغيل خدمة PostgreSQL ..."
        $null = Restart-PgService -ServiceName $serviceName

        Say "الخطوة 4 من 6: تعيين كلمة السر الجديدة ..."
        $escaped = $NewPassword.Replace("'", "''")
        $sql = "ALTER USER " + (Quote-PgIdentifier $AdminUser) + " WITH PASSWORD '" + $escaped + "';"
        $null = Invoke-PsqlNoPassword -Sql $sql
        $setOk = $true
        Say "تم تعيين كلمة السر."
    } finally {
        Say "الخطوة 5 من 6: إرجاع pg_hba.conf الأصلي ..."
        try {
            [System.IO.File]::WriteAllBytes($hbaPath, $original)
            Say "أُرجع الملف الأصلي."
        } catch {
            Write-ToolkitLog ("تعذّر إرجاع pg_hba.conf: " + $_.Exception.Message + " — النسخة الأصلية محفوظة في " + $backupPath) "ERROR"
        }
        Say "الخطوة 6 من 6: إعادة تشغيل الخدمة بعد الإرجاع ..."
        try { $null = Restart-PgService -ServiceName $serviceName }
        catch { Write-ToolkitLog ("تعذّرت إعادة التشغيل بعد الإرجاع: " + $_.Exception.Message) "ERROR" }
    }

    Set-PgAdminCredential -Password $NewPassword -User $AdminUser
    $ok = $false
    try { $ok = Test-PgAdminCredential } catch { $ok = $false }
    if ($ok) { Say "تم التحقق: كلمة السر الجديدة تعمل." }
    else { Write-ToolkitLog "تعيين كلمة السر تم لكن التحقق فشل." "WARN" }
    return [pscustomobject]@{
        Ok            = $ok
        Set           = $setOk
        BackupPath    = $backupPath
        HbaPath       = $hbaPath
        ServiceName   = $serviceName
        DataDirectory = $dataDir
    }
}
