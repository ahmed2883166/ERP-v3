#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : PostgreSQL
# اكتشاف التثبيت والأدوات، الخدمة، فحص الإصدار، وقواعد البيانات والأدوار.
# كل أوامر psql تمرّ عبر الإدخال القياسي (لا كلمات سر في سطر الأوامر).
# ============================================================================

$script:PgAdminUser = "postgres"
$script:PgAdminPassword = $null
$script:PgToolsCache = $null
$script:PgHost = "127.0.0.1"
$script:PgPort = 5432

function Set-PgEndpoint {
    <# عنوان ومنفذ الخادم — من .env (POSTGRES_PORT) أو الافتراضي 5432 #>
    param([string]$HostName = "127.0.0.1", [int]$Port = 5432)
    if (-not [string]::IsNullOrWhiteSpace($HostName)) { $script:PgHost = $HostName }
    if ($Port -gt 0) { $script:PgPort = $Port }
}

function Get-PgEndpoint {
    return [pscustomobject]@{ HostName = $script:PgHost; Port = $script:PgPort }
}

function Get-PostgresInstalls {
    <# تثبيتات PostgreSQL تحت Program Files مرتّبة من الأحدث #>
    $roots = @()
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles "PostgreSQL") }
    if ($env:ProgramW6432 -and $env:ProgramW6432 -ne $env:ProgramFiles) { $roots += (Join-Path $env:ProgramW6432 "PostgreSQL") }
    $installs = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
        foreach ($dir in (Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue)) {
            $bin = Join-Path $dir.FullName "bin"
            if (Test-Path -LiteralPath (Join-Path $bin "psql.exe") -PathType Leaf) {
                $version = 0
                if ($dir.Name -match '^(\d+)') { $version = [int]$Matches[1] }
                $installs += [pscustomobject]@{ Version = $version; Name = $dir.Name; BinDir = $bin }
            }
        }
    }
    return @($installs | Sort-Object -Property Version -Descending)
}

function Get-PgTools {
    <# مسارات أدوات PostgreSQL (psql, pg_dump, pg_restore, createdb) #>
    if ($script:PgToolsCache) { return $script:PgToolsCache }
    $installs = Get-PostgresInstalls
    foreach ($install in $installs) {
        $tools = [ordered]@{ BinDir = $install.BinDir; Version = $install.Version; Name = $install.Name }
        foreach ($name in @("psql", "pg_dump", "pg_restore", "createdb")) {
            $path = Join-Path $install.BinDir ($name + ".exe")
            $tools[$name] = if (Test-Path -LiteralPath $path -PathType Leaf) { $path } else { $null }
        }
        if ($tools["psql"]) {
            $script:PgToolsCache = [pscustomobject]$tools
            return $script:PgToolsCache
        }
    }
    # بديل: أدوات في PATH
    $psqlCommand = Get-Command "psql.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $psqlCommand) { $psqlCommand = Get-Command "psql" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($psqlCommand -and $psqlCommand.Source) {
        $bin = Split-Path -Parent $psqlCommand.Source
        $version = 0
        try {
            $text = (& $psqlCommand.Source --version 2>&1 | Out-String)
            if ($text -match '(\d+)\.') { $version = [int]$Matches[1] }
        } catch { }
        $tools = [ordered]@{ BinDir = $bin; Version = $version; Name = "PATH" }
        foreach ($name in @("psql", "pg_dump", "pg_restore", "createdb")) {
            $path = Join-Path $bin ($name + ".exe")
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { $path = Join-Path $bin $name }
            $tools[$name] = if (Test-Path -LiteralPath $path -PathType Leaf) { $path } else { $null }
        }
        $script:PgToolsCache = [pscustomobject]$tools
        return $script:PgToolsCache
    }
    return $null
}

function Get-PgService {
    <# خدمة PostgreSQL على ويندوز (قد تكون بأي إصدار) #>
    try {
        $services = @(Get-Service -Name "postgresql*" -ErrorAction Stop)
    } catch {
        return @()
    }
    return @($services | ForEach-Object {
        [pscustomobject]@{ Name = $_.Name; Status = [string]$_.Status; DisplayName = $_.DisplayName }
    })
}

function Start-PgServiceIfStopped {
    param([string]$ServiceName)
    $services = Get-PgService
    if ($services.Count -eq 0) { throw "لم يُعثر على خدمة PostgreSQL على هذا الجهاز — ثبّت PostgreSQL 19 أولًا." }
    $service = $services | Where-Object { $_.Name -eq $ServiceName } | Select-Object -First 1
    if (-not $service) { $service = $services | Select-Object -First 1 }
    if ($service.Status -eq "Running") { return $service.Name }
    try {
        Start-Service -Name $service.Name -ErrorAction Stop
        return $service.Name
    } catch {
        throw ("خدمة PostgreSQL متوقفة وتعذّر تشغيلها (" + $service.Name + "): " + $_.Exception.Message + " — شغّل الأداة كمسؤول أو ابدأ الخدمة من services.msc.")
    }
}

function Set-PgAdminCredential {
    param([string]$Password, [string]$User = "postgres")
    $script:PgAdminUser = $User
    $script:PgAdminPassword = $Password
}

function Clear-PgAdminCredential {
    $script:PgAdminPassword = $null
}

function Test-PgAdminCredential {
    <# هل بيانات مدير PostgreSQL صالحة؟ #>
    if ([string]::IsNullOrEmpty($script:PgAdminPassword)) { return $false }
    try {
        $null = Invoke-Psql -Sql "SELECT 1;" -Database "postgres" -Quiet
        return $true
    } catch {
        return $false
    }
}

function Invoke-Psql {
    <#
      ينفّذ SQL عبر psql ويُعيد الخرج كما هو.
      $Sql يُمرَّر عبر الإدخال القياسي (لا يظهر في سطر الأوامر ولا في السجل).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Sql,
        [string]$Database = "postgres",
        [switch]$Quiet,
        [int]$TimeoutSec = 120,
        # اتصال بدور آخر غير المدير: لازم لفحص صلاحيات دور البرنامج على قاعدة
        # مستعادة (الفحص بدور المدير بيعدّي دائمًا ويخفي المشكلة).
        [string]$User = "",
        [string]$Password = ""
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.psql) { throw "أدوات PostgreSQL (psql) غير مثبتة — ثبّت PostgreSQL 19 كاملًا (فيه Command Line Tools)." }
    $dbUser = if ($User) { $User } else { $script:PgAdminUser }
    $dbPassword = $script:PgAdminPassword
    $explicitPassword = $PSBoundParameters.ContainsKey('Password')
    if ($explicitPassword) { $dbPassword = $Password }
    if (-not $explicitPassword -and [string]::IsNullOrEmpty($dbPassword)) { throw "كلمة سر PostgreSQL مطلوبة لهذه العملية." }
    $env = @{ PGPASSWORD = $dbPassword; PGCLIENTENCODING = "UTF8" }
    $arguments = @(
        "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1",
        "-h", $script:PgHost,
        "-p", [string]$script:PgPort,
        "-U", $dbUser,
        "-d", $Database,
        "-A", "-t",
        "-f", "-"
    )
    $result = Invoke-Process -FilePath $tools.psql -Arguments $arguments -Environment $env -StandardInput ($Sql.TrimEnd() + "`n") -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) {
        $detail = ($result.Error + " " + $result.Output).Trim()
        if (-not $Quiet) { Write-ToolkitLog "فشل أمر psql: $detail" "WARN" }
        throw ("PostgreSQL رفض الأمر: " + $detail)
    }
    return $result.Output
}

function Get-PgServerVersion {
    <# إصدار الخادم الفعلي (مثال 19.0) — يتطلب بيانات مدير صالحة #>
    $output = Invoke-Psql -Sql "SHOW server_version;" -Quiet
    return ($output -split "\r?\n" | Where-Object { $_ } | Select-Object -First 1).Trim()
}

function Assert-PgVersionSupported {
    <# البرنامج يعمل على PostgreSQL 19 (docker-compose والنسخ الاحتياطي) #>
    param([int]$MinimumMajor = 19)
    $version = Get-PgServerVersion
    $major = 0
    if ($version -match '^(\d+)') { $major = [int]$Matches[1] }
    if ($major -lt $MinimumMajor) {
        throw ("إصدار PostgreSQL المثبّت هو $version، والبرنامج يحتاج PostgreSQL $MinimumMajor. " +
               "ثبّت PostgreSQL $MinimumMajor من https://www.enterprisedb.com/downloads/postgres-postgresql-downloads ثم أعد المحاولة.")
    }
    return $version
}

function Quote-PgIdentifier {
    param([string]$Name)
    return ('"' + $Name.Replace('"', '""') + '"')
}

function Quote-PgLiteral {
    param([string]$Text)
    return ("'" + $Text.Replace("'", "''") + "'")
}

function Test-PgName {
    param([string]$Name)
    return ($Name -match '^[A-Za-z][A-Za-z0-9_]{2,62}$')
}

# ----------------------------------------------------------------------------
# قواعد البيانات
# ----------------------------------------------------------------------------

function Get-PgDatabaseList {
    <# قائمة قواعد البيانات مع المالك والحجم وهل هي قاعدة البرنامج الحالية #>
    param([string]$ActiveDatabase)
    $sql = @"
SELECT json_build_object(
  'name', d.datname,
  'owner', pg_get_userbyid(d.datdba),
  'size', pg_size_pretty(pg_database_size(d.datname))
)::text
FROM pg_database d
WHERE NOT d.datistemplate AND d.datallowconn AND d.datname <> 'postgres'
ORDER BY d.datname;
"@
    $output = Invoke-Psql -Sql $sql
    $items = @()
    foreach ($line in ($output -split "\r?\n")) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        $row = $line | ConvertFrom-Json
        # هل تحمل هذه القاعدة مخطط البرنامج؟ يُفحص بالاتصال بها نفسها
        $isErp = $false
        try {
            $probe = Invoke-Psql -Sql "SELECT to_regclass('public.django_migrations') IS NOT NULL;" -Database $row.name -Quiet
            $isErp = ($probe.Trim() -eq 't')
        } catch { $isErp = $false }
        $items += [pscustomobject]@{
            Name    = $row.name
            Owner   = $row.owner
            Size    = $row.size
            IsErp   = $isErp
            Active  = ($ActiveDatabase -and $row.name -eq $ActiveDatabase)
        }
    }
    return $items
}

function New-PgDatabase {
    param([string]$Name, [string]$Owner)
    if (-not (Test-PgName $Name)) { throw "اسم القاعدة غير صالح: استخدم حروفًا إنجليزية وأرقامًا وشرطة سفلية (3 أحرف على الأقل، ويبدأ بحرف)." }
    $exists = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $Name) + ";") -Quiet
    if (-not [string]::IsNullOrWhiteSpace($exists)) { throw "توجد قاعدة بيانات بهذا الاسم بالفعل: $Name" }
    $sql = "CREATE DATABASE " + (Quote-PgIdentifier $Name) + " OWNER " + (Quote-PgIdentifier $Owner) + " ENCODING 'UTF8' TEMPLATE template0;"
    $null = Invoke-Psql -Sql $sql
    Write-ToolkitLog "أُنشئت قاعدة بيانات جديدة: $Name (المالك: $Owner)"
    return $Name
}

function Rename-PgDatabase {
    param([string]$OldName, [string]$NewName)
    if (-not (Test-PgName $NewName)) { throw "الاسم الجديد غير صالح." }
    $exists = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $NewName) + ";") -Quiet
    if (-not [string]::IsNullOrWhiteSpace($exists)) { throw "توجد قاعدة بيانات بالاسم الجديد بالفعل: $NewName" }
    $null = Invoke-Psql -Sql ("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = " + (Quote-PgLiteral $OldName) + " AND pid <> pg_backend_pid();")
    $null = Invoke-Psql -Sql ("ALTER DATABASE " + (Quote-PgIdentifier $OldName) + " RENAME TO " + (Quote-PgIdentifier $NewName) + ";")
    Write-ToolkitLog "أُعيدت تسمية القاعدة: $OldName -> $NewName"
    return $NewName
}

function Remove-PgDatabase {
    param([string]$Name)
    $null = Invoke-Psql -Sql ("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = " + (Quote-PgLiteral $Name) + " AND pid <> pg_backend_pid();")
    $null = Invoke-Psql -Sql ("DROP DATABASE " + (Quote-PgIdentifier $Name) + " WITH (FORCE);")
    Write-ToolkitLog "حُذفت قاعدة البيانات: $Name"
}

function Get-ErpForeignObjectCount {
    <# كم كائنًا في public مش مملوك لدور البرنامج (جداول/sequences/views) #>
    param([Parameter(Mandatory = $true)][string]$Database, [Parameter(Mandatory = $true)][string]$AppRole)
    $roleLiteral = Quote-PgLiteral $AppRole
    $sql = @"
SELECT count(*)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'S', 'v', 'm', 'f')
  AND pg_get_userbyid(c.relowner) <> $roleLiteral;
"@
    $value = Invoke-Psql -Sql $sql -Database $Database -Quiet
    $text = ([string]$value).Trim()
    if ($text -match '^\d+$') { return [int]$text }
    return 0
}

function Set-ErpDatabaseOwnership {
    <#
      ملكية وصلاحيات قاعدة بعد استعادة.

      السبب: pg_restore بيتشغّل بدور المدير مع --no-owner --no-privileges، فكل
      الجداول بترجع ملك الدور الإداري وبلا ACL — ودور البرنامج (اللي في .env)
      مالوش صلاحية عليها. النتيجة عند العميل: «permission denied for table
      django_migrations» بعد كل رجوع، وأي تحديث بعده مستحيل يعدّي، والتقارير
      كمان بتقع.

      هنا بننقل ملكية المخطط والجداول والـsequences والـviews لدور البرنامج،
      وندّي GRANT صريح كضمان إضافي، ونضبط default privileges.

      REASSIGN OWNED مش مستخدمة عمدًا: بتغيّر كمان ملكية كائنات مشتركة
      (قواعد وtablespaces) مملوكة لنفس الدور — أثر خارج القاعدة المستعادة.

      الترتيب إجباري: جداول الأول ← views ← sequences المستقلة بس. PostgreSQL
      بيرفض تغيير ملكية sequence مربوط بعمود جدول («cannot change owner of
      sequence X») لو الجدول لسه مش مملوك للدور الجديد، وتغيير ملكية الجدول
      بينقل ملكية الـsequences المربوطة بأعمدته تلقائيًا. فالـsequences
      المربوطة (اللي لها صف في pg_depend بـdeptype a/i) مابتتلمسش هنا خالص.

      حدود معروفة: الأمر ده بينقل ملكية الجداول والأعمدة المربوطة والـviews
      والـsequences. أنواع الـdomains والأنواع المركّبة (CREATE TYPE/DOMAIN)
      وكائنات الامتدادات (CREATE EXTENSION) مابتتغطاش بـALTER TABLE ... OWNER،
      والـGRANT هنا مابيدّيش USAGE على الأنواع. البرنامج الحالي مابيعملش
      domains ولا أنواع مركّبة (الامتداد الوحيد btree_gist ووظائفه بتاخد
      EXECUTE من GRANT ALL ON ALL FUNCTIONS)، فمفيش أثر دلوقتي — لكن أي
      domain/type جديد في هجرة مستقبلية لازم ياخد ALTER ... OWNER TO وGRANT
      USAGE هنا، وإلا دور البرنامج يقع عليه permission denied على النوع.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$AppRole,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $db = Quote-PgIdentifier $Database
    $role = Quote-PgIdentifier $AppRole
    $roleLiteral = Quote-PgLiteral $AppRole
    $before = Get-ErpForeignObjectCount -Database $Database -AppRole $AppRole
    Say ("ضبط ملكية وصلاحيات القاعدة " + $Database + " لدور البرنامج " + $AppRole + " (كائنات مش مملوكة له: " + $before + ") ...")
    $sql = @"
ALTER SCHEMA public OWNER TO $role;
GRANT ALL ON SCHEMA public TO $role;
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
GRANT ALL ON ALL TABLES IN SCHEMA public TO $role;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO $role;
GRANT ALL ON ALL FUNCTIONS IN SCHEMA public TO $role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO $role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO $role;
ALTER DATABASE $db OWNER TO $role;
GRANT CONNECT, CREATE, TEMP ON DATABASE $db TO $role;
"@
    $null = Invoke-Psql -Sql $sql -Database $Database -TimeoutSec 900
    $after = Get-ErpForeignObjectCount -Database $Database -AppRole $AppRole
    if ($after -ne 0) {
        throw ("لسه " + $after + " كائنًا في القاعدة " + $Database + " مش مملوك لدور البرنامج " + $AppRole + " — الملكية لم تكتمل.")
    }
    Say ("ملكية القاعدة وصلاحياتها اتضبطت لدور " + $AppRole + " (كائنات محوّلة: " + $before + ").")
    return $before
}

function Test-ErpDatabaseAppAccess {
    <#
      فحص إلزامي بعد أي استعادة: استعلام حقيقي بدور البرنامج نفسه (لا المدير).
      المدير بيعدّي دائمًا، والفحص اللي بيعدّي دائمًا هو اللي ساب قاعدة العميل
      مشلولة في صمت: «استعادة ناجحة» وبعدها permission denied على كل جدول.
      فشل الصلاحيات = فشل الاستعادة، وبيقول السبب الحقيقي.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$AppRole,
        [string]$AppPassword = ""
    )
    $checks = @(
        [pscustomobject]@{ Label = "django_migrations"; Sql = "SELECT count(*) FROM django_migrations;" },
        [pscustomobject]@{ Label = "accounting_journalline"; Sql = "SELECT count(*) FROM accounting_journalline;" }
    )
    $done = @()
    foreach ($check in $checks) {
        try {
            $value = Invoke-Psql -Sql $check.Sql -Database $Database -User $AppRole -Password $AppPassword -Quiet
            $done += ($check.Label + ": " + (([string]$value).Trim()))
        } catch {
            $message = $_.Exception.Message
            if ($message -match "does not exist" -or $message -match "42P01") {
                # الجدول مش موجود في هذا الإصدار — مش عيب صلاحيات.
                Write-ToolkitLog ("فحص الوصول: " + $check.Label + " غير موجود في هذه القاعدة — تخطّي.") "WARN"
                continue
            }
            return [pscustomobject]@{ Ok = $false; Detail = ($check.Label + " — " + $message); Checked = $done }
        }
    }
    if ($done.Count -eq 0) {
        return [pscustomobject]@{ Ok = $false; Detail = "مفيش جدول واحد اتفحص — القاعدة لا تحتوي مخطط البرنامج."; Checked = $done }
    }
    return [pscustomobject]@{ Ok = $true; Detail = ($done -join " · "); Checked = $done }
}

# ----------------------------------------------------------------------------
# الأدوار
# ----------------------------------------------------------------------------

function Get-PgRoleList {
    $sql = @"
SELECT json_build_object(
  'name', r.rolname,
  'login', r.rolcanlogin,
  'super', r.rolsuper,
  'createdb', r.rolcreatedb,
  'createrole', r.rolcreaterole,
  'sessions', (SELECT count(*) FROM pg_stat_activity a WHERE a.usename = r.rolname)
)::text
FROM pg_roles r
WHERE r.rolname NOT LIKE 'pg\_%'
ORDER BY r.rolname;
"@
    $output = Invoke-Psql -Sql $sql
    $items = @()
    foreach ($line in ($output -split "\r?\n")) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        $row = $line | ConvertFrom-Json
        $items += [pscustomobject]@{
            Name      = $row.name
            Login     = [bool]$row.login
            Superuser = [bool]$row.super
            CreateDb  = [bool]$row.createdb
            Sessions  = [int]$row.sessions
        }
    }
    return $items
}

function New-PgRole {
    <# ينشئ دور دخول بكلمة سر — ويمنح CREATEDB إن طُلب (لازم لاختبارات Django والاستعادة) #>
    param([string]$Name, [string]$Password, [switch]$CanCreateDatabase)
    if (-not (Test-PgName $Name)) { throw "اسم الدور غير صالح." }
    if ([string]::IsNullOrWhiteSpace($Password) -or $Password.Length -lt 12) { throw "كلمة سر الدور قصيرة جدًا (12 حرفًا على الأقل)." }
    $exists = Invoke-Psql -Sql ("SELECT 1 FROM pg_roles WHERE rolname = " + (Quote-PgLiteral $Name) + ";") -Quiet
    if (-not [string]::IsNullOrWhiteSpace($exists)) { throw "يوجد دور بهذا الاسم بالفعل: $Name" }
    $sql = "CREATE ROLE " + (Quote-PgIdentifier $Name) + " LOGIN PASSWORD " + (Quote-PgLiteral $Password)
    if ($CanCreateDatabase) { $sql += " CREATEDB" }
    $sql += ";"
    $null = Invoke-Psql -Sql $sql
    Write-ToolkitLog "أُنشئ دور قاعدة بيانات: $Name (CREATEDB=$([bool]$CanCreateDatabase))"
    return $Name
}

function Set-PgRolePassword {
    param([string]$Name, [string]$Password)
    if ([string]::IsNullOrWhiteSpace($Password) -or $Password.Length -lt 12) { throw "كلمة السر قصيرة جدًا (12 حرفًا على الأقل)." }
    $null = Invoke-Psql -Sql ("ALTER ROLE " + (Quote-PgIdentifier $Name) + " PASSWORD " + (Quote-PgLiteral $Password) + ";")
    Write-ToolkitLog "تغيّرت كلمة سر الدور: $Name"
}

function Set-PgRoleLogin {
    param([string]$Name, [bool]$Enabled)
    $clause = if ($Enabled) { "LOGIN" } else { "NOLOGIN" }
    $null = Invoke-Psql -Sql ("ALTER ROLE " + (Quote-PgIdentifier $Name) + " " + $clause + ";")
    Write-ToolkitLog "دور $Name : الدخول = $Enabled"
}

function Remove-PgRole {
    param([string]$Name, [string]$KeepRole)
    if ($KeepRole -and $Name -eq $KeepRole) { throw "هذا هو دور التطبيق الحالي — لا يمكن حذفه." }
    if ($Name -eq $script:PgAdminUser) { throw "لا يمكن حذف دور مدير PostgreSQL." }
    $owned = Invoke-Psql -Sql ("SELECT count(*) FROM pg_database WHERE datdba = (SELECT oid FROM pg_roles WHERE rolname = " + (Quote-PgLiteral $Name) + ");") -Quiet
    if (($owned -match '\d+') -and [int]$Matches[0] -gt 0) {
        throw "الدور $Name يملك قواعد بيانات — أعد تعيين مالكها أولًا ثم احذفه."
    }
    $sessions = Invoke-Psql -Sql ("SELECT count(*) FROM pg_stat_activity WHERE usename = " + (Quote-PgLiteral $Name) + ";") -Quiet
    if (($sessions -match '\d+') -and [int]$Matches[0] -gt 0) {
        throw "يوجد اتصال نشط بهذا الدور الآن — أوقف البرنامج ثم أعد المحاولة."
    }
    $null = Invoke-Psql -Sql ("DROP ROLE " + (Quote-PgIdentifier $Name) + ";")
    Write-ToolkitLog "حُذف الدور: $Name"
}

function Test-PgAppConnection {
    <# فحص اتصال التطبيق نفسه (دور التطبيق + قاعدة البرنامج) #>
    param([string]$Database, [string]$User, [string]$Password, [string]$HostName = "", [int]$Port = 0)
    if ([string]::IsNullOrWhiteSpace($HostName)) { $HostName = $script:PgHost }
    if ($Port -le 0) { $Port = $script:PgPort }
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.psql) {
        # بلا psql (خادم قاعدة بيانات في الشبكة بلا PostgreSQL محلي): فحص عبر بايثون/psycopg
        if (Get-Command Test-ErpDatabaseConnection -ErrorAction SilentlyContinue) {
            $probe = Test-ErpDatabaseConnection -HostName $HostName -Port $Port -User $User -Password $Password -Database $Database
            if (-not $probe.Ok) { return [pscustomobject]@{ Ok = $false; Error = $probe.Detail } }
            return [pscustomobject]@{
                Ok            = $true
                Database      = $probe.Database
                Role          = $probe.Role
                ServerVersion = $probe.ServerVersion
                Size          = $probe.Size
                Tables        = $probe.Tables
                HasMigrations = $probe.HasMigrations
                Error         = ""
            }
        }
        return [pscustomobject]@{ Ok = $false; Error = "أدوات PostgreSQL غير مثبتة." }
    }
    $sql = @"
SELECT json_build_object(
  'database', current_database(),
  'role', current_user,
  'server_version', current_setting('server_version'),
  'size', pg_size_pretty(pg_database_size(current_database())),
  'tables', (SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'),
  'migrations', to_regclass('public.django_migrations') IS NOT NULL
)::text;
"@
    $env = @{ PGPASSWORD = $Password; PGCLIENTENCODING = "UTF8" }
    $arguments = @("-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", $HostName, "-p", [string]$Port, "-U", $User, "-d", $Database, "-A", "-t", "-f", "-")
    $result = Invoke-Process -FilePath $tools.psql -Arguments $arguments -Environment $env -StandardInput $sql -TimeoutSec 30
    if ($result.ExitCode -ne 0) {
        return [pscustomobject]@{ Ok = $false; Error = ($result.Error + " " + $result.Output).Trim() }
    }
    try {
        $row = ($result.Output -split "\r?\n" | Where-Object { $_ } | Select-Object -First 1) | ConvertFrom-Json
    } catch {
        return [pscustomobject]@{ Ok = $false; Error = "خرج غير مفهوم من psql." }
    }
    return [pscustomobject]@{
        Ok              = $true
        Database        = $row.database
        Role            = $row.role
        ServerVersion   = $row.server_version
        Size            = $row.size
        Tables          = [int]$row.tables
        HasMigrations   = [bool]$row.migrations
        Error           = ""
    }
}
