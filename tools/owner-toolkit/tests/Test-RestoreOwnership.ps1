#requires -Version 5.1
<#
  فحص ملكية وصلاحيات قاعدة بعد الاستعادة.

  الحادثة اللي وراه: بعد رجوع ناجح، القاعدة رجعت والبرنامج مش قادر يقرأ منها
  — «permission denied for table django_migrations» — لأن pg_restore بيشتغل
  بدور المدير مع --no-owner --no-privileges، فالجداول بقت ملك postgres ودور
  البرنامج مالوش صلاحية عليها. أي تحديث بعدها مستحيل يعدّي.

  الاستخدام:  powershell -NoProfile -File tests\Test-RestoreOwnership.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"
. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Backup.ps1")
. (Join-Path $Root "lib\Admrail-Server.ps1")
. (Join-Path $Root "lib\Admrail-Installers.ps1")
. (Join-Path $Root "lib\Admrail-Postgres.ps1")
. (Join-Path $Root "lib\Admrail-Upgrade.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        if ((& $Condition) -eq $true) {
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

# ---------------------------------------------------------------------------
# بدائل: psql نفسه هو الحد الوحيد اللي بنقف عنده
# ---------------------------------------------------------------------------
$script:Calls = New-Object System.Collections.ArrayList
$script:Counts = New-Object System.Collections.ArrayList
$script:AccessAnswers = @{}
$script:AccessError = @{}

function Write-ToolkitLog { param([string]$Message, [string]$Level = "INFO") }
function Get-PgTools { return [pscustomobject]@{ psql = "psql"; pg_dump = "pg_dump"; pg_restore = "pg_restore" } }
function Invoke-Psql {
    param([string]$Sql, [string]$Database = "postgres", [switch]$Quiet, [int]$TimeoutSec = 120, [string]$User = "", [string]$Password = "")
    $null = $script:Calls.Add([pscustomobject]@{ Sql = $Sql; Database = $Database; User = $User; Password = $Password })
    if ($Sql -match 'SELECT count\(\*\)\s+FROM pg_class') {
        if ($script:Counts.Count -gt 0) { $value = $script:Counts[0]; $script:Counts.RemoveAt(0); return $value }
        return "0"
    }
    foreach ($key in $script:AccessError.Keys) {
        if ($Sql -match [regex]::Escape($key)) { throw $script:AccessError[$key] }
    }
    foreach ($key in $script:AccessAnswers.Keys) {
        if ($Sql -match [regex]::Escape($key)) { return $script:AccessAnswers[$key] }
    }
    return ""
}

function Reset-Mocks {
    $script:Calls.Clear()
    $script:Counts.Clear()
    $script:AccessAnswers = @{}
    $script:AccessError = @{}
}

try {
    Write-Host ""
    Write-Host "١) ضبط الملكية: SQL اللي بيتنفّذ"
    Reset-Mocks
    $null = $script:Counts.Add("3")
    $null = $script:Counts.Add("0")
    $lines = New-Object System.Collections.ArrayList
    $null = Set-ErpDatabaseOwnership -Database "admrail11" -AppRole "erp" -OnLine { param($line) $null = $lines.Add($line) }
    $fixup = @($script:Calls | Where-Object { $_.Sql -match 'ALTER SCHEMA public OWNER' })
    Check "اتنفّذ أمر إصلاح واحد على القاعدة نفسها" { $fixup.Count -eq 1 -and $fixup[0].Database -eq "admrail11" }
    Check "بيتنفّذ بدور المدير (مش دور البرنامج)" { $fixup.Count -eq 1 -and [string]::IsNullOrEmpty($fixup[0].User) }
    Check "ملكية المخطط public لدور البرنامج" { $fixup[0].Sql.Contains('ALTER SCHEMA public OWNER TO "erp"') }
    Check "GRANT على المخطط" { $fixup[0].Sql.Contains('GRANT ALL ON SCHEMA public TO "erp"') }
    Check "ملكية الجداول بـALTER TABLE" {
        $fixup[0].Sql.Contains("ALTER TABLE %s OWNER TO %I") -and $fixup[0].Sql.Contains("c.relkind IN ('r', 'p')")
    }
    Check "ملكية الـviews/matviews/foreign tables" {
        $fixup[0].Sql.Contains("WHEN 'v' THEN 'VIEW'") -and $fixup[0].Sql.Contains("c.relkind IN ('v', 'm', 'f')")
    }
    Check "الـsequences المستقلة بس (اللي مش مربوطة بجدول)" {
        $fixup[0].Sql.Contains("ALTER SEQUENCE %s OWNER TO %I") -and
        $fixup[0].Sql.Contains("NOT EXISTS") -and
        $fixup[0].Sql.Contains("d.deptype IN ('a', 'i')") -and
        $fixup[0].Sql.Contains("d.classid = 'pg_class'::regclass")
    }
    Check "الترتيب: جداول ← views ← sequences مستقلة" {
        $tablesAt = $fixup[0].Sql.IndexOf("ALTER TABLE %s OWNER TO %I")
        $viewsAt = $fixup[0].Sql.IndexOf("WHEN 'v' THEN 'VIEW'")
        $sequencesAt = $fixup[0].Sql.IndexOf("ALTER SEQUENCE %s OWNER TO %I")
        $tablesAt -gt 0 -and $viewsAt -gt $tablesAt -and $sequencesAt -gt $viewsAt
    }
    Check "الجداول بلا فلتر مالك (ملكية الـsequences المربوطة بتتغير معاها)" {
        $tablesAt = $fixup[0].Sql.IndexOf("ALTER TABLE %s OWNER TO %I")
        $tablesBlock = $fixup[0].Sql.Substring($tablesAt, [Math]::Min(700, $fixup[0].Sql.Length - $tablesAt))
        -not $tablesBlock.Contains("pg_get_userbyid")
    }
    Check "الـsequence المربوط مش بيتلمس مباشرة" {
        $seqAt = $fixup[0].Sql.IndexOf("ALTER SEQUENCE %s OWNER TO %I")
        $seqBlock = $fixup[0].Sql.Substring([Math]::Max(0, $seqAt - 900), [Math]::Min(900, $seqAt))
        $seqBlock.Contains("NOT EXISTS") -and $seqBlock.Contains("deptype IN ('a', 'i')")
    }
    Check "GRANT على كل الجداول والـsequences" {
        $fixup[0].Sql.Contains('GRANT ALL ON ALL TABLES IN SCHEMA public TO "erp"') -and $fixup[0].Sql.Contains('GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO "erp"')
    }
    Check "GRANT على الدوال + default privileges" {
        $fixup[0].Sql.Contains('GRANT ALL ON ALL FUNCTIONS IN SCHEMA public TO "erp"') -and $fixup[0].Sql.Contains("ALTER DEFAULT PRIVILEGES")
    }
    Check "ملكية القاعدة نفسها لدور البرنامج" {
        $fixup[0].Sql.Contains('ALTER DATABASE "admrail11" OWNER TO "erp"') -and $fixup[0].Sql.Contains('GRANT CONNECT, CREATE, TEMP ON DATABASE "admrail11" TO "erp"')
    }
    Check "مفيش REASSIGN OWNED (بيغيّر كائنات مشتركة برّه القاعدة)" { -not $fixup[0].Sql.Contains("REASSIGN OWNED") }
    Check "بيتحقق إن مفيش كائنات باقية لحد دور تاني" {
        $countCalls = @($script:Calls | Where-Object { $_.Sql -match 'SELECT count\(\*\)\s+FROM pg_class' })
        $countCalls.Count -eq 2
    }
    Check "الرسائل بتقول الكام كائن اتحوّل" { (($lines -join "\n")).Contains("3") }
    Check "وبتسمّي القاعدة والدور" { (($lines -join "\n")).Contains("admrail11") -and (($lines -join "\n")).Contains("erp") }

    Reset-Mocks
    $null = $script:Counts.Add("2")
    $null = $script:Counts.Add("1")
    $threw = $false
    $message = ""
    try { $null = Set-ErpDatabaseOwnership -Database "admrail11" -AppRole "erp" } catch { $threw = $true; $message = $_.Exception.Message }
    Check "ملكية ماكتملتش => استثناء بيقول الكام كائن" { $threw -and $message.Contains("1") -and $message.Contains("erp") }

    Write-Host ""
    Write-Host "٢) فحص الوصول بدور البرنامج (إلزامي قبل «نجحت»)"
    Reset-Mocks
    $script:AccessAnswers["django_migrations"] = "412"
    $script:AccessAnswers["accounting_journalline"] = "18022"
    $access = Test-ErpDatabaseAppAccess -Database "admrail11" -AppRole "erp" -AppPassword "s3cret"
    Check "نجاح => Ok" { $access.Ok -eq $true }
    Check "التقرير فيه عدد الصفوف من الجدولين" { $access.Detail.Contains("412") -and $access.Detail.Contains("18022") }
    $roleCalls = @($script:Calls | Where-Object { $_.User -eq "erp" })
    Check "الاستعلامات اتنفّذت بدور البرنامج نفسه" { $roleCalls.Count -eq 2 }
    Check "وبكلمة سر البرنامج من .env" { $roleCalls.Count -eq 2 -and $roleCalls[0].Password -eq "s3cret" }
    Check "استعلام حقيقي مش فحص ملكية بس" {
        ($roleCalls[0].Sql -match 'FROM django_migrations') -and ($roleCalls[1].Sql -match 'FROM accounting_journalline')
    }

    Reset-Mocks
    $script:AccessError["django_migrations"] = 'PostgreSQL رفض الأمر: ERROR: permission denied for table django_migrations'
    $access = Test-ErpDatabaseAppAccess -Database "admrail11" -AppRole "erp" -AppPassword "x"
    Check "permission denied => Ok = false" { $access.Ok -eq $false }
    Check "والسبب الحقيقي في التفصيل" { $access.Detail.Contains("permission denied for table django_migrations") }

    Reset-Mocks
    $script:AccessError["accounting_journalline"] = 'PostgreSQL رفض الأمر: ERROR: permission denied for table accounting_journalline'
    $access = Test-ErpDatabaseAppAccess -Database "admrail11" -AppRole "erp" -AppPassword "x"
    Check "فشل الجدول المحاسبي كذلك بيفشّل الفحص" { $access.Ok -eq $false -and $access.Detail.Contains("accounting_journalline") }

    Reset-Mocks
    $script:AccessAnswers["django_migrations"] = "12"
    $script:AccessError["accounting_journalline"] = 'PostgreSQL رفض الأمر: ERROR: relation "accounting_journalline" does not exist'
    $access = Test-ErpDatabaseAppAccess -Database "admrail11" -AppRole "erp" -AppPassword "x"
    Check "جدول مش موجود في الإصدار ده => يتخطى مش يفشّل" { $access.Ok -eq $true -and $access.Detail.Contains("django_migrations") }

    Reset-Mocks
    $script:AccessError["django_migrations"] = 'PostgreSQL رفض الأمر: ERROR: relation "django_migrations" does not exist'
    $script:AccessError["accounting_journalline"] = 'PostgreSQL رفض الأمر: ERROR: relation "accounting_journalline" does not exist'
    $access = Test-ErpDatabaseAppAccess -Database "admrail11" -AppRole "erp" -AppPassword "x"
    Check "مفيش أي جدول اتفحص => فشل (مش نجاح كاذب)" { $access.Ok -eq $false }

    Write-Host ""
    Write-Host "٣) الربط في مسار الاستعادة"
    $backupText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Backup.ps1") -Raw -Encoding UTF8
    $restoreBody = [regex]::Match($backupText, '(?s)function Restore-ErpBackup \{.*?\n\}').Value
    Check "دور البرنامج بيتقرا من DATABASE_URL في .env" {
        $restoreBody.Contains("Get-DatabaseUrlParts") -and $restoreBody.Contains("DATABASE_URL")
    }
    Check "القاعدة المستعادة بتتعمل باسم دور البرنامج" { $restoreBody.Contains('$owner = $appRole') }
    Check "بيضبط الملكية بعد الاستعادة" { $restoreBody.Contains('Set-ErpDatabaseOwnership -Database $TargetDatabase -AppRole $appRole') }
    Check "وبيتحقق بدور البرنامج قبل إعلان النجاح" {
        $accessAt = $restoreBody.IndexOf("Test-ErpDatabaseAppAccess")
        $doneAt = $restoreBody.IndexOf("تمت الاستعادة إلى قاعدة")
        $accessAt -gt 0 -and $doneAt -gt 0 -and $accessAt -lt $doneAt
    }
    Check "فشل الفحص = فشل الاستعادة" {
        $restoreBody.Contains("-not `$access.Ok") -and $restoreBody.Contains("لم تُعتمد الاستعادة")
    }
    Check "الاستعادة العادية (تاب قاعدة البيانات) بتمر على نفس المسار" {
        (Get-Command Restore-ErpBackup -ErrorAction SilentlyContinue) -ne $null
    }

    Write-Host ""
    Write-Host "٤) psql مايسألش عن كلمة سر أبدًا (-w)"
    $postgresText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Postgres.ps1") -Raw -Encoding UTF8
    Check "Invoke-Psql بيبعت -w" {
        $invokeBlock = [regex]::Match($postgresText, '(?s)function Invoke-Psql \{.*?\n\}').Value
        $invokeBlock.Contains('"-w"')
    }
    $repairText = Get-Content -LiteralPath (Join-Path $Root "Repair-Database-Permissions.ps1") -Raw -Encoding UTF8
    Check "سكربت الإصلاح بيبعت -w كمان" { $repairText.Contains('"-w"') }

    Write-Host ""
    Write-Host "٥) توافق PowerShell 5.1"
    foreach ($file in @("lib\Admrail-Postgres.ps1", "lib\Admrail-Backup.ps1", "tests\Test-RestoreOwnership.ps1")) {
        Check ("ملف سليم لغويًا: " + $file) {
            $tokens = $null
            $errors = $null
            $null = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Root $file), [ref]$tokens, [ref]$errors)
            $errors.Count -eq 0
        }
    }
    Check "Invoke-Psql بيقبل الاتصال بدور تاني (للفحص)" {
        (Get-Command Invoke-Psql).Parameters.ContainsKey("User") -and (Get-Command Invoke-Psql).Parameters.ContainsKey("Password")
    }
} finally {
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
