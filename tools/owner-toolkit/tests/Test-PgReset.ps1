#requires -Version 5.1
# ============================================================================
# اختبار إعادة تعيين كلمة سر postgres — بلا ويندوز وبلا خدمة حقيقية.
# يغطي: تحويل pg_hba.conf إلى trust محليًا، النسخة الاحتياطية، تنفيذ ALTER،
#        إرجاع الملف الأصلي، والإرجاع حتى عند فشل الخطوة الوسطى (finally).
#   powershell -NoProfile -File tests\Test-PgReset.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Postgres.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-Installers.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-PgReset.ps1")

$script:Checks = 0
$script:Failures = 0
# المحاكاة تحتاج فرع ويندوز في الكود؛ تغيير المتغير هنا لا يمسّ أي شيء حقيقي.
$env:OS = "Windows_NT"
function Check([string]$Name, [bool]$Ok, [string]$Detail = "") {
    $script:Checks++
    if ($Ok) {
        Write-Host ("   [سليم] " + $Name) -ForegroundColor Green
    } else {
        $script:Failures++
        $line = "   [خطأ]  " + $Name
        if ($Detail) { $line += " — " + $Detail }
        Write-Host $line -ForegroundColor Red
    }
}

$sample = @(
    "# TYPE  DATABASE        USER            ADDRESS                 METHOD",
    "local   all             postgres                                peer",
    "host    all             all             127.0.0.1/32            scram-sha-256",
    "host    all             all             ::1/128                 scram-sha-256",
    "host    all             all             0.0.0.0/0               scram-sha-256",
    "hostssl all             all             10.0.0.0/8              md5"
)

Write-Host "`n== 1) تحويل pg_hba.conf =="
$result = Convert-PgHbaToLocalTrust -Lines $sample
Check "حُوّل سطران فقط (127.0.0.1/32 و ::1/128)" ($result.Changed -eq 2) ("المحوَّل: " + $result.Changed)
Check "سطر 127.0.0.1 أصبح trust" ($result.Lines[2] -match '^host\s+all\s+all\s+127\.0\.0\.1/32\s+trust$') $result.Lines[2]
Check "سطر ::1 أصبح trust" ($result.Lines[3] -match '^host\s+all\s+all\s+::1/128\s+trust$') $result.Lines[3]
Check "سطر 0.0.0.0/0 لم يُمسّ" ($result.Lines[4] -eq $sample[4]) $result.Lines[4]
Check "سطر hostssl لم يُمسّ" ($result.Lines[5] -eq $sample[5]) $result.Lines[5]
Check "التعليق الأول لم يُمسّ" ($result.Lines[0] -eq $sample[0])
Check "سطر local (peer) لم يُمسّ" ($result.Lines[1] -eq $sample[1])
$noLocal = Convert-PgHbaToLocalTrust -Lines @("local all all peer", "host all all 0.0.0.0/0 scram-sha-256")
Check "ملف بلا سطر محلي: لا تغيير" ($noLocal.Changed -eq 0)

Write-Host "`n== 2) التدفق الكامل على مجلد وهمي =="
$root = Join-Path ([System.IO.Path]::GetTempPath()) ("pgreset-test-" + [Guid]::NewGuid().ToString("N"))
$dataDir = Join-Path $root "data"
$binDir = Join-Path $root "bin"
New-Item -ItemType Directory -Force -Path $dataDir, $binDir | Out-Null
$hba = Join-Path $dataDir "pg_hba.conf"
[System.IO.File]::WriteAllText($hba, ($sample -join "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
$originalBytes = [System.IO.File]::ReadAllBytes($hba)

$script:restartCount = 0
$script:capturedSql = ""
$script:hbaDuringAlter = ""
$script:alterShouldFail = $false
$script:psqlMissing = $false

function Get-PgTools {
    if ($script:psqlMissing) { return $null }
    return [pscustomobject]@{ BinDir = $binDir; Version = 19; Name = "test"; psql = (Join-Path $binDir "psql.exe") }
}
function Get-PostgresLocalStatus {
    return [pscustomobject]@{ Installed = $true; Major = 19; BinDir = $binDir; InstallNames = "test"; ServiceName = "postgresql-x64-19"; ServiceRunning = $true; Port = 5433 }
}
function Restart-PgService {
    param([string]$ServiceName)
    $script:restartCount++
    return $true
}
function Invoke-PsqlNoPassword {
    param([string]$Sql, [string]$Database = "postgres", [int]$TimeoutSec = 60)
    $script:capturedSql = $Sql
    $script:hbaDuringAlter = [System.IO.File]::ReadAllText($hba)
    if ($script:alterShouldFail) { throw "PostgreSQL رفض الأمر: simulated failure" }
    return ""
}
function Test-PgAdminCredential { return $true }
function Write-ToolkitLog { param([string]$Text, [string]$Level = "INFO") }

# قيمة اختبار فقط (مش سر): فيها علامة اقتباس عشان نتأكد إن الهروب في ALTER USER شغال.
$newPassword = "Abc'123"
$result = Reset-PgAdminPassword -NewPassword $newPassword -Confirm -AdminUser "postgres"

Check "النتيجة Ok" ($result.Ok -eq $true)
Check "اكتُشف مجلد البيانات من جوار bin" ($result.DataDirectory -eq $dataDir) $result.DataDirectory
Check "اسم الخدمة مأخوذ من التثبيت لا مفترضًا" ($result.ServiceName -eq "postgresql-x64-19") $result.ServiceName
Check "النسخة الاحتياطية موجودة" (Test-Path -LiteralPath $result.BackupPath -PathType Leaf) $result.BackupPath
$backupBytes = [System.IO.File]::ReadAllBytes($result.BackupPath)
Check "النسخة الاحتياطية مطابقة للأصل" ([Convert]::ToBase64String($backupBytes) -eq [Convert]::ToBase64String($originalBytes))
Check "أثناء ALTER كان الملف محوَّلًا إلى trust" ($script:hbaDuringAlter -match '127\.0\.0\.1/32\s+trust') 
Check "ALTER USER بالكلمة الجديدة مع تهريب علامة التنصيص" ($script:capturedSql -eq "ALTER USER ""postgres"" WITH PASSWORD 'Abc''123';") $script:capturedSql
Check "أُعيد تشغيل الخدمة مرتين (قبل وبعد)" ($script:restartCount -eq 2) ("مرات: " + $script:restartCount)
$afterBytes = [System.IO.File]::ReadAllBytes($hba)
Check "الملف رجع للأصل بعد الانتهاء" ([Convert]::ToBase64String($afterBytes) -eq [Convert]::ToBase64String($originalBytes))

Write-Host "`n== 3) فشل في النص: الملف لازم يرجع برضه =="
$script:restartCount = 0
$script:alterShouldFail = $true
$threw = $false
try { $null = Reset-PgAdminPassword -NewPassword "Another1" -Confirm } catch { $threw = $true }
$afterFailBytes = [System.IO.File]::ReadAllBytes($hba)
Check "الخطأ وصل للمستخدم" ($threw)
Check "الملف رجع للأصل رغم الفشل" ([Convert]::ToBase64String($afterFailBytes) -eq [Convert]::ToBase64String($originalBytes))
Check "أُعيد تشغيل الخدمة بعد الإرجاع رغم الفشل" ($script:restartCount -eq 2) ("مرات: " + $script:restartCount)
$script:alterShouldFail = $false

Write-Host "`n== 4) رفض بلا تأكيد صريح =="
$blocked = $false
try { $null = Reset-PgAdminPassword -NewPassword "X1" } catch { $blocked = ($_.Exception.Message -match 'تأكيد') }
Check "بلا -Confirm يرفض" $blocked

Write-Host "`n== 5) بلا أدوات PostgreSQL =="
$script:psqlMissing = $true
$noTools = $false
try { $null = Reset-PgAdminPassword -NewPassword "X1" -Confirm } catch { $noTools = ($_.Exception.Message -match 'psql') }
Check "رسالة واضحة عند غياب psql" $noTools

Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل فحوص إعادة تعيين كلمة السر: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
