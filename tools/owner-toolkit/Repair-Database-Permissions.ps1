#requires -Version 5.1
<#
  إصلاح فوري لصلاحيات قاعدة بيانات البرنامج.

  المشكلة اللي بيعالجها: بعد أي استعادة أو رجوع، الجداول بترجع ملك دور
  PostgreSQL الإداري (postgres) بدل دور البرنامج، فكل قراءة أو ترحيل بيفشل بـ
  «permission denied for table django_migrations» — البرنامج بيبقى مشلول.

  اللي بيعمله:
    ١) يقرأ دور البرنامج وكلمة سرّه واسم القاعدة من .env بتاع التثبيت.
    ٢) ينقل ملكية المخطط والجداول والـsequences والـviews لدور البرنامج،
       ويدّي GRANT صريح ويظبط default privileges — بدور إداري.
    ٣) يفحص بعدها استعلامًا حقيقيًا بدور البرنامج نفسه (django_migrations
       وaccounting_journalline) ويطبع النتيجة.

  الاستخدام:
    Repair-Database-Permissions.cmd                          (المسار الافتراضي)
    Repair-Database-Permissions.cmd -AppRoot "D:\ERP"
    Repair-Database-Permissions.cmd -Database admrail11 -AppRole erp
    ... -DryRun      يعرض اللي هيتعمل بلا أي تغيير
    ... -SelfTest    فحص ذاتي سريع بلا قاعدة بيانات (للتأكد إن السكربت سليم)
#>
param(
    [string]$AppRoot = "",
    [string]$Database = "",
    [string]$AppRole = "",
    [string]$AdminUser = "postgres",
    [switch]$DryRun,
    [switch]$SelfTest
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Step([string]$Text) { Write-Host ("— " + $Text) }
function Write-Ok([string]$Text) { Write-Host ("  [تم] " + $Text) -ForegroundColor Green }
function Write-Fail([string]$Text) { Write-Host ("  [فشل] " + $Text) -ForegroundColor Red }
function Write-Note([string]$Text) { Write-Host ("  " + $Text) -ForegroundColor DarkGray }

function Quote-Identifier([string]$Name) {
    return ('"' + $Name.Replace('"', '""') + '"')
}

function Quote-Literal([string]$Value) {
    return ("'" + $Value.Replace("'", "''") + "'")
}

function New-CountSql {
    <# كام كائنًا في public مش مملوك لدور البرنامج #>
    param([Parameter(Mandatory = $true)][string]$AppRole)
    $roleLiteral = Quote-Literal $AppRole
    return @"
SELECT count(*)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'S', 'v', 'm', 'f')
  AND pg_get_userbyid(c.relowner) <> $roleLiteral;
"@
}

function New-FixupSql {
    <#
      نقل الملكية + الصلاحيات. REASSIGN OWNED مش مستخدمة عمدًا: بتغيّر كمان
      ملكية كائنات مشتركة (قواعد وtablespaces) مملوكة لنفس الدور.

      الترتيب إجباري: جداول الأول ← views ← sequences المستقلة بس. PostgreSQL
      بيرفض «cannot change owner of sequence X» لو الـsequence مربوط بعمود
      جدول لسه مش مملوك للدور الجديد، وتغيير ملكية الجدول بينقل ملكية
      الـsequences المربوطة بأعمدته تلقائيًا.

      حدود معروفة: الأمر ده بينقل ملكية الجداول والأعمدة المربوطة والـviews
      والـsequences. أنواع الـdomains والأنواع المركّبة (CREATE TYPE/DOMAIN)
      وكائنات الامتدادات (CREATE EXTENSION) مابتتغطاش بـALTER TABLE ... OWNER،
      والـGRANT هنا مابيدّيش USAGE على الأنواع. البرنامج الحالي مابيعملش
      domains ولا أنواع مركّبة (الامتداد الوحيد btree_gist ووظائفه بتاخد
      EXECUTE من GRANT ALL ON ALL FUNCTIONS)، فمفيش أثر دلوقتي — لكن أي
      domain/type جديد في هجرة مستقبلية لازم ياخد ALTER ... OWNER TO وGRANT
      USAGE هنا، وإلا دور البرنامج يقع عليه permission denied على النوع.
    #>
    param([Parameter(Mandatory = $true)][string]$Database, [Parameter(Mandatory = $true)][string]$AppRole)
    $dbIdent = Quote-Identifier $Database
    $roleIdent = Quote-Identifier $AppRole
    $roleLiteral = Quote-Literal $AppRole
    return @"
ALTER SCHEMA public OWNER TO $roleIdent;
GRANT ALL ON SCHEMA public TO $roleIdent;
DO `$`$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT c.oid::regclass::text AS obj
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
  LOOP
    EXECUTE format('ALTER TABLE %s OWNER TO %I', r.obj, $roleLiteral);
  END LOOP;
END
`$`$;
DO `$`$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT c.oid::regclass::text AS obj,
           CASE c.relkind
             WHEN 'v' THEN 'VIEW'
             WHEN 'm' THEN 'MATERIALIZED VIEW'
             ELSE 'FOREIGN TABLE'
           END AS kind
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm', 'f')
  LOOP
    EXECUTE format('ALTER %s %s OWNER TO %I', r.kind, r.obj, $roleLiteral);
  END LOOP;
END
`$`$;
DO `$`$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT c.oid::regclass::text AS obj
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind = 'S'
      AND NOT EXISTS (
        SELECT 1
        FROM pg_depend d
        WHERE d.classid = 'pg_class'::regclass
          AND d.objid = c.oid
          AND d.deptype IN ('a', 'i')
      )
  LOOP
    EXECUTE format('ALTER SEQUENCE %s OWNER TO %I', r.obj, $roleLiteral);
  END LOOP;
END
`$`$;
GRANT ALL ON ALL TABLES IN SCHEMA public TO $roleIdent;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO $roleIdent;
GRANT ALL ON ALL FUNCTIONS IN SCHEMA public TO $roleIdent;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO $roleIdent;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO $roleIdent;
ALTER DATABASE $dbIdent OWNER TO $roleIdent;
GRANT CONNECT, CREATE, TEMP ON DATABASE $dbIdent TO $roleIdent;
"@
}

function Find-InstallRoot {
    param([string]$Hint)
    $candidates = @()
    if ($Hint) { $candidates += $Hint }
    $candidates += @(
        (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
        (Split-Path -Parent $PSScriptRoot),
        $PSScriptRoot,
        "C:\Admrail ERP v3",
        "C:\Program Files\Admrail ERP v3",
        "C:\erp-v3",
        "D:\Admrail ERP v3"
    )
    foreach ($candidate in $candidates) {
        if ([string]::IsNullOrWhiteSpace($candidate)) { continue }
        $root = [System.IO.Path]::GetFullPath($candidate)
        if (Test-Path -LiteralPath (Join-Path $root ".env") -PathType Leaf) { return $root }
        if (Test-Path -LiteralPath (Join-Path $root "system\.env") -PathType Leaf) { return $root }
        if (Test-Path -LiteralPath (Join-Path $root "backend\manage.py") -PathType Leaf) { return $root }
    }
    return ""
}

function Get-EnvPath([string]$Root) {
    $rootEnv = Join-Path $Root ".env"
    if (Test-Path -LiteralPath $rootEnv -PathType Leaf) { return $rootEnv }
    $systemEnv = Join-Path $Root "system\.env"
    if (Test-Path -LiteralPath $systemEnv -PathType Leaf) { return $systemEnv }
    return ""
}

function Read-EnvValue {
    param([string]$Path, [string]$Key)
    if (-not $Path) { return "" }
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        $index = $trimmed.IndexOf("=")
        if ($index -lt 1) { continue }
        if ($trimmed.Substring(0, $index).Trim() -ne $Key) { continue }
        $value = $trimmed.Substring($index + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value.Substring(0, 1)
            $last = $value.Substring($value.Length - 1, 1)
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        return $value
    }
    return ""
}

function Get-DatabaseUrlParts([string]$Url) {
    $m = [regex]::Match($Url, '^postgres(?:ql)?://(?<user>[^:@/]+):(?<pass>[^@]*)@(?<host>[^:/]+)(?::(?<port>\d+))?/(?<db>[^?]+)')
    if (-not $m.Success) { throw "صيغة DATABASE_URL غير مفهومة في .env" }
    return [pscustomobject]@{
        User     = [System.Uri]::UnescapeDataString($m.Groups['user'].Value)
        Password = [System.Uri]::UnescapeDataString($m.Groups['pass'].Value)
        Host     = $m.Groups['host'].Value
        Port     = if ($m.Groups['port'].Success) { [int]$m.Groups['port'].Value } else { 5432 }
        Database = $m.Groups['db'].Value
    }
}

function Find-Psql {
    $command = Get-Command "psql" -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $roots = @("C:\Program Files\PostgreSQL", "C:\Program Files (x86)\PostgreSQL")
    $found = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        foreach ($dir in @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue)) {
            $candidate = Join-Path $dir.FullName "bin\psql.exe"
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $found += $candidate }
        }
    }
    if ($found.Count -eq 0) { return "" }
    return ($found | Sort-Object -Descending | Select-Object -First 1)
}

function Invoke-PsqlScript {
    <# ينفّذ SQL عبر psql (ملف مؤقت UTF-8 بلا BOM) ويعيد { ExitCode; Output } #>
    param([string]$PsqlPath, [string]$Sql, [string]$DbName, [string]$DbUser, [string]$DbPassword, [int]$Port = 5432, [string]$HostName = "127.0.0.1")
    $tempDir = [System.IO.Path]::GetTempPath()
    if ($env:TEMP) { $tempDir = $env:TEMP }
    $file = Join-Path $tempDir ("admrail-fix-" + [guid]::NewGuid().ToString("N") + ".sql")
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($file, $Sql, $encoding)
    $previous = $env:PGPASSWORD
    try {
        # $null = من غير PGPASSWORD خالص: psql ساعتها بيستخدم pgpass.conf أو
        # trust من pg_hba.conf — يعني ممكن ندخل إداري بلا ما نسأل المستخدم.
        if ($null -eq $DbPassword) {
            Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
        } else {
            $env:PGPASSWORD = $DbPassword
        }
        # -w: psql مايسألش عن كلمة سر أبدًا. من غيره بيسأل ويقرا من الإدخال
        # القياسي — وساعتها بنحسبها «نجحت بلا كلمة سر» وهو لسه بيسأل، ويسأل
        # تاني في كل خطوة.
        $arguments = @("-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-h", $HostName, "-p", [string]$Port, "-U", $DbUser, "-d", $DbName, "-A", "-t", "-f", $file)
        $output = & $PsqlPath @arguments 2>&1 | Out-String
        return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = $output.Trim() }
    } finally {
        if ($null -eq $previous) { Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue } else { $env:PGPASSWORD = $previous }
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------------------
# فحص ذاتي: بلا قاعدة بيانات — يتأكد إن الفهم والـSQL سليمين
# ---------------------------------------------------------------------------
if ($SelfTest) {
    $failures = 0
    $parts = Get-DatabaseUrlParts -Url "postgres://erp:p%40ss%3Aword@127.0.0.1:5433/admrail11"
    if ($parts.User -ne "erp" -or $parts.Database -ne "admrail11" -or $parts.Password -ne "p@ss:word" -or $parts.Port -ne 5433) {
        Write-Fail "تحليل DATABASE_URL"; $failures++
    } else { Write-Ok "تحليل DATABASE_URL" }
    $sql = New-FixupSql -Database "admrail11" -AppRole "erp"
    $expectations = @(
        'ALTER SCHEMA public OWNER TO "erp"',
        'GRANT ALL ON SCHEMA public TO "erp"',
        'ALTER DATABASE "admrail11" OWNER TO "erp"',
        'GRANT ALL ON ALL TABLES IN SCHEMA public TO "erp"',
        'GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO "erp"',
        "ALTER TABLE %s OWNER TO %I",
        "ALTER SEQUENCE %s OWNER TO %I",
        "d.deptype IN ('a', 'i')",
        "ALTER DEFAULT PRIVILEGES"
    )
    foreach ($item in $expectations) {
        if ($sql.Contains($item)) { Write-Ok ("SQL فيه: " + $item) } else { Write-Fail ("SQL ناقص: " + $item); $failures++ }
    }
    if ($sql.Contains("REASSIGN OWNED")) { Write-Fail "SQL فيه REASSIGN OWNED (مرفوض)"; $failures++ } else { Write-Ok "مفيش REASSIGN OWNED" }
    # الترتيب: جداول ← views ← sequences مستقلة (وإلا PostgreSQL يرفض sequence مربوط)
    $tablesAt = $sql.IndexOf("ALTER TABLE %s OWNER TO %I")
    $viewsAt = $sql.IndexOf("WHEN 'v' THEN 'VIEW'")
    $sequencesAt = $sql.IndexOf("ALTER SEQUENCE %s OWNER TO %I")
    if ($tablesAt -gt 0 -and $viewsAt -gt $tablesAt -and $sequencesAt -gt $viewsAt) {
        Write-Ok "الترتيب: جداول ← views ← sequences مستقلة"
    } else { Write-Fail "ترتيب نقل الملكية"; $failures++ }
    # جداول بلا فلتر مالك: تغيير ملكية الجدول بينقل ملكية الـsequences المربوطة
    $tablesBlock = $sql.Substring($tablesAt, [Math]::Min(700, $sql.Length - $tablesAt))
    if ($tablesBlock.Contains("pg_get_userbyid")) { Write-Fail "فلتر مالك على الجداول (بيخلّي الـsequences المربوطة تتأخر)"; $failures++ }
    else { Write-Ok "الجداول بلا فلتر مالك (ملكية الـsequences المربوطة بتتغير معاها)" }
    if ($sql.Contains("relkind IN ('r', 'p')") -and $sql.Contains("c.relkind IN ('v', 'm', 'f')")) {
        Write-Ok "تصنيف الكائنات: جداول/partitioned ← views/matviews/foreign"
    } else { Write-Fail "تصنيف الكائنات"; $failures++ }

    if ((New-CountSql -AppRole "erp").Contains("<> 'erp'")) { Write-Ok "استعلام العدّ بيقارن بدور البرنامج" } else { Write-Fail "استعلام العدّ"; $failures++ }
    if ((Quote-Identifier 'we"ird') -eq '"we""ird"') { Write-Ok "تهريب أسماء الأدوار" } else { Write-Fail "تهريب أسماء الأدوار"; $failures++ }
    if ($failures -eq 0) { Write-Host "SelfTest OK" -ForegroundColor Green; exit 0 }
    exit 1
}

Write-Host ""
Write-Host "إصلاح صلاحيات قاعدة بيانات Admrail ERP v3" -ForegroundColor Cyan
Write-Host ""

$root = Find-InstallRoot -Hint $AppRoot
$envPath = ""
if ($root) { $envPath = Get-EnvPath $root }
if (-not $envPath) {
    Write-Fail "مش لاقي ملف .env للتثبيت في الأماكن المعتادة."
    Write-Host "اكتب مسار مجلد التثبيت (المجلد اللي فيه .env أو مجلد backend) واضغط Enter:" -ForegroundColor Yellow
    $typed = Read-Host
    if ($typed) {
        $root = Find-InstallRoot -Hint $typed.Trim('"', ' ')
        if ($root) { $envPath = Get-EnvPath $root }
    }
}
if (-not $envPath) {
    Write-Fail "لسه مش لاقي .env."
    Write-Note "شغّله بالمسار صراحةً: Repair-Database-Permissions.cmd -AppRoot ""C:\Admrail ERP v3"""
    exit 2
}
Write-Step ("مجلد التثبيت: " + $root)

$url = Read-EnvValue -Path $envPath -Key "DATABASE_URL"
if (-not $url) {
    Write-Fail "DATABASE_URL مش موجود في .env — مفيش طريقة نعرف بها دور البرنامج."
    exit 2
}
$parts = Get-DatabaseUrlParts -Url $url
if (-not $Database) { $Database = $parts.Database }
if (-not $AppRole) { $AppRole = $parts.User }
Write-Step ("القاعدة: " + $Database + " — دور البرنامج: " + $AppRole)
Write-Step ("الخادم: " + $parts.Host + ":" + $parts.Port)

$psql = Find-Psql
if (-not $psql) {
    Write-Fail "مش لاقي psql.exe. ثبّت PostgreSQL كامل (فيه Command Line Tools) أو ضيف مجلد bin للمسار."
    exit 2
}
Write-Note ("psql: " + $psql)

# الأداة مش بتخزّن كلمة سر المدير في أي ملف (بتطلبها كل مرة من نافذة).
# فبنجرّب بالترتيب: متغيّر بيئة (لو حد حطّه) ← من غير كلمة سر خالص (ملف
# pgpass.conf أو trust في pg_hba.conf) ← سؤال المستخدم آخر حل.
$adminPassword = $null
$adminReady = $false
if ($env:ADMRAIL_ADMIN_PASSWORD) {
    $adminPassword = $env:ADMRAIL_ADMIN_PASSWORD
    Write-Note "استخدمت كلمة السر من المتغيّر ADMRAIL_ADMIN_PASSWORD."
    $adminReady = $true
} else {
    $pgpass = ""
    if ($env:APPDATA) { $pgpass = Join-Path $env:APPDATA "postgresql\pgpass.conf" }
    if ($pgpass -and (Test-Path -LiteralPath $pgpass -PathType Leaf)) {
        Write-Note ("لقيت ملف كلمات السر بتاع psql: " + $pgpass)
    }
    Write-Step "محاولة الدخول بدور المدير من غير كلمة سر (trust أو pgpass) ..."
    $probe = Invoke-PsqlScript -PsqlPath $psql -Sql "SELECT 1;" -DbName "postgres" -DbUser $AdminUser -DbPassword $null -Port $parts.Port -HostName $parts.Host
    if ($probe.ExitCode -eq 0) {
        Write-Ok "دخلنا بدور المدير بلا كلمة سر — مش محتاجين نسأل المستخدم."
        $adminReady = $true
    } else {
        Write-Note ("الدخول بلا كلمة سر مش متاح: " + (($probe.Output -split "`n") | Select-Object -Last 1))
    }
}
if (-not $adminReady) {
    Write-Host ""
    Write-Host ("اكتب كلمة سر مدير PostgreSQL (" + $AdminUser + "):") -ForegroundColor Yellow
    Write-Note "لو مش فاكرها: تاب «قاعدة البيانات» في الأداة فيه «إعادة تعيين كلمة سر postgres» — بيعملها من غير ما يعرف القديمة (محتاج تشغيل الأداة كمسؤول)."
    $secure = Read-Host -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $adminPassword = [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ([string]::IsNullOrEmpty($adminPassword)) {
        Write-Fail "كلمة سر المدير مطلوبة — بلاها مفيش تغيير في الصلاحيات."
        exit 2
    }
}

$countSql = New-CountSql -AppRole $AppRole
$fixSql = New-FixupSql -Database $Database -AppRole $AppRole

Write-Host ""
Write-Step "فحص الحالة قبل الإصلاح ..."
$before = Invoke-PsqlScript -PsqlPath $psql -Sql $countSql -DbName $Database -DbUser $AdminUser -DbPassword $adminPassword -Port $parts.Port -HostName $parts.Host
if ($before.ExitCode -ne 0) {
    Write-Fail ("تعذّر الاتصال بالقاعدة بدور المدير: " + $before.Output)
    exit 1
}
$beforeCount = 0
if ($before.Output -match '(\d+)') { $beforeCount = [int]$Matches[1] }
Write-Ok ("كائنات مش مملوكة لدور البرنامج: " + $beforeCount)

if ($DryRun) {
    Write-Host ""
    Write-Note "تشغيل تجريبي (-DryRun): مفيش أي تغيير اتنفّذ."
    Write-Note ("الأمر اللي كان هيتنفّذ: نقل ملكية المخطط والجداول والـsequences وGRANT لدور " + $AppRole)
    exit 0
}

Write-Host ""
Write-Step ("نقل الملكية والصلاحيات لدور " + $AppRole + " ...")
$fix = Invoke-PsqlScript -PsqlPath $psql -Sql $fixSql -DbName $Database -DbUser $AdminUser -DbPassword $adminPassword -Port $parts.Port -HostName $parts.Host
if ($fix.ExitCode -ne 0) {
    Write-Fail ("فشل الإصلاح: " + $fix.Output)
    exit 1
}
Write-Ok ("اتحوّل " + $beforeCount + " كائنًا لدور " + $AppRole)

$after = Invoke-PsqlScript -PsqlPath $psql -Sql $countSql -DbName $Database -DbUser $AdminUser -DbPassword $adminPassword -Port $parts.Port -HostName $parts.Host
$afterCount = -1
if ($after.Output -match '(\d+)') { $afterCount = [int]$Matches[1] }
if ($afterCount -ne 0) {
    Write-Fail ("لسه فيه " + $afterCount + " كائنًا مش مملوك لدور البرنامج.")
    exit 1
}
Write-Ok "كل كائنات القاعدة بقت ملك دور البرنامج."

Write-Host ""
Write-Step ("فحص الوصول بدور البرنامج " + $AppRole + " ...")
$check = Invoke-PsqlScript -PsqlPath $psql -Sql "SELECT count(*) FROM django_migrations;" -DbName $Database -DbUser $AppRole -DbPassword $parts.Password -Port $parts.Port -HostName $parts.Host
if ($check.ExitCode -ne 0) {
    Write-Fail ("دور البرنامج لسه مش قادر يقرأ django_migrations: " + $check.Output)
    Write-Note "لو الرسالة فيها صلاحية على الـschema، شغّل السكربت تاني بدور مدير أعلى (superuser)."
    exit 1
}
Write-Ok ("django_migrations: " + ($check.Output -replace "\s+", " ") + " صف")

$line = Invoke-PsqlScript -PsqlPath $psql -Sql "SELECT count(*) FROM accounting_journalline;" -DbName $Database -DbUser $AppRole -DbPassword $parts.Password -Port $parts.Port -HostName $parts.Host
if ($line.ExitCode -eq 0) {
    Write-Ok ("accounting_journalline: " + ($line.Output -replace "\s+", " ") + " صف")
} elseif ($line.Output -match "does not exist") {
    Write-Note "accounting_journalline مش موجود في القاعدة دي — تخطّي."
} else {
    Write-Fail ("دور البرنامج لسه مش قادر يقرأ accounting_journalline: " + $line.Output)
    exit 1
}

Write-Host ""
Write-Host "القاعدة بقت سليمة لدور البرنامج. جرّب تدخل البرنامج أو تشغّل التحديث تاني." -ForegroundColor Green
exit 0
