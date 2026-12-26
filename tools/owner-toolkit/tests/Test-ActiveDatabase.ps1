#requires -Version 5.1
# ============================================================================
# فحص «القاعدة الشغالة الآن» — اللوحة اللي منعَت لبس «بياناتي اتمسحت».
#
# يغطي:
#   1. قراءة .env بنفس ترتيب البرنامج (DATABASE_URL، ثم DB_NAME/POSTGRES_DB،
#      وكلمة السر من POSTGRES_PASSWORD/DB_PASSWORD تتجاوز الرابط).
#   2. صياغة السطرين المعروضين: اللوحة وشريط الحالة — وألوان الحالات.
#   3. الحفظ المؤقت (دقيقة) و -Refresh.
#   4. عدّ الشركات والمستخدمين على قاعدة حقيقية — يُشغَّل فقط عند ضبط
#      ERP_TEST_ACTIVE_DB_URL، وإلا يُعلن تخطّيه بصراحة.
#
# التشغيل:
#   powershell -NoProfile -File tests\Test-ActiveDatabase.ps1
#   ومع قاعدة حقيقية:
#   $env:ERP_TEST_ACTIVE_DB_URL = "postgres://erp:pass@127.0.0.1:5432/admrail11"
#   $env:ERP_TEST_ACTIVE_DB_COMPANIES = "3"; $env:ERP_TEST_ACTIVE_DB_USERS = "7"
# ============================================================================
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"
. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Postgres.ps1")
. (Join-Path $Root "lib\Admrail-ActiveDb.ps1")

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

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("active-db-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

try {
    Write-Host "1) قراءة .env: الرابط هو المصدر الأول"
    $appRoot = Join-Path $tempRoot "app"
    New-Item -ItemType Directory -Force -Path $appRoot | Out-Null
    $envPath = Join-Path $appRoot ".env"
    @(
        "DEBUG=true",
        "DATABASE_URL=postgres://erp:p%40ss@127.0.0.1:5433/admrail11",
        "POSTGRES_DB=another_db"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8

    $info = Get-EnvDatabaseConnection -AppRoot $appRoot
    Check "يقرأ الاسم من DATABASE_URL لا من POSTGRES_DB" { $info.Name -eq "admrail11" }
    Check "يقرأ البورت من الرابط" { $info.Port -eq 5433 }
    Check "يقرأ المستخدم" { $info.User -eq "erp" }
    Check "يفك ترميز كلمة السر" { $info.Password -eq "p@ss" }
    Check "المصدر معلن" { $info.Source -eq "DATABASE_URL" }
    Check "لا رسالة خطأ" { $info.Error -eq "" }

    Write-Host "2) كلمة السر: POSTGRES_PASSWORD تتجاوز الرابط (نفس ترتيب settings.py)"
    @(
        "DATABASE_URL=postgres://erp:from_url@127.0.0.1:5433/admrail11",
        "POSTGRES_PASSWORD=from_env_var"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8
    $info2 = Get-EnvDatabaseConnection -AppRoot $appRoot
    Check "الكلمة من المتغير لا من الرابط" { $info2.Password -eq "from_env_var" }
    Check "مصدر الكلمة معلن" { $info2.PasswordFrom -eq "POSTGRES_PASSWORD" }

    @(
        "DATABASE_URL=postgres://erp:from_url@127.0.0.1:5433/admrail11",
        "DB_PASSWORD=from_db_password"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8
    $info3 = Get-EnvDatabaseConnection -AppRoot $appRoot
    Check "DB_PASSWORD بديل معتمد" { $info3.Password -eq "from_db_password" }

    Write-Host "3) بلا DATABASE_URL: الاسم من DB_NAME مع POSTGRES_*"
    @(
        "DB_NAME=admrail11_old",
        "POSTGRES_HOST=10.0.0.5",
        "POSTGRES_PORT=5434",
        "POSTGRES_USER=erp_role"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8
    $info4 = Get-EnvDatabaseConnection -AppRoot $appRoot
    Check "الاسم من DB_NAME" { $info4.Name -eq "admrail11_old" }
    Check "الخادم من POSTGRES_HOST" { $info4.HostName -eq "10.0.0.5" }
    Check "البورت من POSTGRES_PORT" { $info4.Port -eq 5434 }
    Check "المستخدم من POSTGRES_USER" { $info4.User -eq "erp_role" }
    Check "المصدر = DB_NAME" { $info4.Source -eq "DB_NAME" }

    Write-Host "4) .env غائب أو رابط مكسور: لا استثناء، ونص واضح"
    $emptyRoot = Join-Path $tempRoot "noenv"
    New-Item -ItemType Directory -Force -Path $emptyRoot | Out-Null
    $info5 = Get-EnvDatabaseConnection -AppRoot $emptyRoot
    Check "ينبّه أن .env غير موجود" { (-not $info5.EnvExists) -and ($info5.Error -ne "") }
    $line5 = Format-ActiveDatabaseLine -Info $info5
    Check "السطر يقول إن .env غير موجود" { $line5 -like "*ملف إعداد*" }

    @("DATABASE_URL=mysql://erp:pass@127.0.0.1/admrail11") | Set-Content -LiteralPath $envPath -Encoding UTF8
    $info6 = Get-EnvDatabaseConnection -AppRoot $appRoot
    Check "رابط بصيغة غلط يُعلَّم خطأ لا يُسقط الأداة" { $info6.Error -ne "" }
    Check "الاسم يبقى فارغًا بلا تخمين" { $info6.Name -eq "" }

    Write-Host "5) صياغة سطر اللوحة"
    @("DATABASE_URL=postgres://erp:pass@127.0.0.1:5433/admrail11") | Set-Content -LiteralPath $envPath -Encoding UTF8
    $info7 = Get-EnvDatabaseConnection -AppRoot $appRoot
    $line7 = Format-ActiveDatabaseLine -Info $info7
    Check "السطر يذكر الاسم" { $line7 -like "*admrail11*" }
    Check "السطر يذكر البورت" { $line7 -like "*5433*" }
    Check "السطر يذكر المستخدم" { $line7 -like "*erp*" }
    Check "السطر عربي" { $line7 -like "القاعدة الشغالة:*" }

    Write-Host "6) سطر الأعداد: اللون هو الرسالة"
    $good = [pscustomobject]@{ Ok = $true; HasCompanyTable = $true; HasUserTable = $true; Companies = 3; Users = 7; Error = "" }
    $goodLine = Format-ActiveDatabaseContentsLine -Info $info7 -Contents $good
    Check "قاعدة فيها شغل: أخضر" { $goodLine.Color -eq "#1a7f37" }
    Check "قاعدة فيها شغل: الأعداد ظاهرة" { ($goodLine.Text -like "*3*") -and ($goodLine.Text -like "*7*") }

    $empty = [pscustomobject]@{ Ok = $true; HasCompanyTable = $true; HasUserTable = $true; Companies = 0; Users = 0; Error = "" }
    $emptyLine = Format-ActiveDatabaseContentsLine -Info $info7 -Contents $empty
    Check "قاعدة فاضية: أحمر" { $emptyLine.Color -eq "#aa2222" }
    Check "قاعدة فاضية: تقول فاضية بصراحة" { $emptyLine.Text -like "*فاضية*" }

    $noTables = [pscustomobject]@{ Ok = $true; HasCompanyTable = $false; HasUserTable = $false; Companies = 0; Users = 0; Error = "" }
    $noTablesLine = Format-ActiveDatabaseContentsLine -Info $info7 -Contents $noTables
    Check "بلا جداول البرنامج: أحمر وتشرح السبب" { ($noTablesLine.Color -eq "#aa2222") -and ($noTablesLine.Text -like "*مفيش جداول*") }

    $failed = [pscustomobject]@{ Ok = $false; HasCompanyTable = $false; HasUserTable = $false; Companies = -1; Users = -1; Error = "تعذّر الاتصال" }
    $failedLine = Format-ActiveDatabaseContentsLine -Info $info7 -Contents $failed
    Check "تعذّر العدّ: أصفر بلا ادعاء" { ($failedLine.Color -eq "#b07800") -and ($failedLine.Text -like "*تعذّر*") }

    Write-Host "7) سطر شريط الحالة"
    $statusLine = Format-ActiveDatabaseStatusLine -Info $info7 -Contents $good -Connected $true
    Check "شريط الحالة: الاسم والبورت والأعداد في سطر" { ($statusLine -like "*admrail11*") -and ($statusLine -like "*5433*") -and ($statusLine -like "*3*") }
    $statusDown = Format-ActiveDatabaseStatusLine -Info $info7 -Contents $null -Connected $false
    Check "شريط الحالة: غير متصلة" { $statusDown -like "*غير متصلة*" }
    $statusMixed = Format-ActiveDatabaseStatusLine -Info $info7 -Contents $good -Connected $false
    Check "نجاح الأعداد = متصلة حتى لو فحص الأداة فشل" { ($statusMixed -notlike "*غير متصلة*") -and ($statusMixed -like "*3 شركة*") }

    Write-Host "8) الحفظ المؤقت و -Refresh"
    Reset-ActiveDatabaseCache
    $snapA = Get-ActiveDatabaseSnapshot -MaxAgeSeconds 60
    $snapB = Get-ActiveDatabaseSnapshot -MaxAgeSeconds 60
    Check "قراءتان متتاليتان تستخدمان نفس الصورة" { $snapA.At -eq $snapB.At }
    $snapC = Get-ActiveDatabaseSnapshot -Refresh -MaxAgeSeconds 60
    Check "-Refresh يقرأ من جديد" { $snapC.At -ne $snapA.At }
    Reset-ActiveDatabaseCache

    Write-Host "9) رسائل قاعدة البيانات بالعربي"
    $authText = Format-DatabaseErrorText -Message 'psql: error: connection to server at "127.0.0.1", port 5432 failed: FATAL:  password authentication failed for user "erp"'
    Check "كلمة سر غلط: رسالة عربية مفهومة" { $authText -like "*كلمة سر*" }
    $missingDb = Format-DatabaseErrorText -Message 'FATAL: database "admrail99" does not exist'
    Check "قاعدة غائبة: تذكر السبب" { $missingDb -like "*غير موجودة*" }
    $down = Format-DatabaseErrorText -Message 'could not connect to server: Connection refused'
    Check "خادم واقف: تقول ذلك" { $down -like "*تعذّر الوصول*" }
    $long = Format-DatabaseErrorText -Message ("x" * 400)
    Check "رسالة طويلة تُقصّ" { ($long.Length -le 161) -and ($long -like "*…") }

    Write-Host "10) عدّ الشركات والمستخدمين على قاعدة حقيقية"
    $testUrl = [string]$env:ERP_TEST_ACTIVE_DB_URL
    if ([string]::IsNullOrWhiteSpace($testUrl)) {
        Write-Host "  [تخطي] لم يُضبط ERP_TEST_ACTIVE_DB_URL — العدّ يحتاج قاعدة بيانات حقيقية." -ForegroundColor Yellow
    } else {
        $parts = Get-DatabaseUrlParts -Url $testUrl
        $counts = Get-DatabaseTableCounts -Database $parts.Database -User $parts.User -Password $parts.Password -HostName $parts.Host -Port $parts.Port
        Check ("الاتصال بدور التطبيق نجح: " + $counts.Error) { $counts.Ok -eq $true }
        Check "جدول الشركات موجود" { $counts.HasCompanyTable -eq $true }
        $wantCompanies = [string]$env:ERP_TEST_ACTIVE_DB_COMPANIES
        $wantUsers = [string]$env:ERP_TEST_ACTIVE_DB_USERS
        if ($wantCompanies -ne "") { Check ("عدد الشركات = " + $wantCompanies) { $counts.Companies -eq [int]$wantCompanies } }
        if ($wantUsers -ne "") { Check ("عدد المستخدمين = " + $wantUsers) { $counts.Users -eq [int]$wantUsers } }

        $blankUrl = [string]$env:ERP_TEST_ACTIVE_DB_BLANK_URL
        if ($blankUrl -ne "") {
            $blankParts = Get-DatabaseUrlParts -Url $blankUrl
            $blank = Get-DatabaseTableCounts -Database $blankParts.Database -User $blankParts.User -Password $blankParts.Password -HostName $blankParts.Host -Port $blankParts.Port
            Check "قاعدة بلا جداول: تُعدّ فاضية لا خطأ" { ($blank.Ok -eq $true) -and ($blank.HasCompanyTable -eq $false) -and ($blank.Companies -eq 0) }
        }

        $noPassword = Get-DatabaseTableCounts -Database $parts.Database -User $parts.User -Password "" -HostName $parts.Host -Port $parts.Port
        if ($noPassword.Ok) {
            Write-Host "  [تخطي] الخادم لا يطلب كلمة سر (trust) — فحص كلمة السر الغلط مش ممكن هنا." -ForegroundColor Yellow
        } else {
            $wrongPassword = Get-DatabaseTableCounts -Database $parts.Database -User $parts.User -Password "definitely-wrong-password" -HostName $parts.Host -Port $parts.Port
            Check "كلمة سر غلط: فشل مفهوم بلا استثناء" { ($wrongPassword.Ok -eq $false) -and ($wrongPassword.Error -ne "") }
        }
    }

    Write-Host "11) فحص الاتصال في الأداة يحترم تجاوز كلمة السر"
    # كان Get-ErpStatus و التشخيص يقرآن كلمة السر من الرابط فقط: على تثبيت كلمة
    # سره فيها @ أو : تقول الأداة «غير متصلة» والبرنامج شغال — نفس اللبس اللي
    # بنمنعه. الفحص هنا يمسك الرجوع.
    . (Join-Path $Root "lib\Admrail-Server.ps1")
    $script:TestAppRoot = $appRoot
    $script:CapturedConnection = $null
    function Get-AppRoot { param([string]$StartPath) return $script:TestAppRoot }
    function Get-ToolkitConfig { return [pscustomobject]@{ BackendPort = 8000; FrontendPort = 5173; BindAddress = "0.0.0.0" } }
    function Get-PythonExe { param([string]$AppRoot) return "python" }
    function Test-FrontendBuilt { param([string]$AppRoot) return $true }
    function Get-ErpProcessState { param([string]$Name) return $null }
    function Test-PgAppConnection {
        param([string]$Database, [string]$User, [string]$Password, [string]$HostName = "", [int]$Port = 0)
        $script:CapturedConnection = [pscustomobject]@{ Database = $Database; User = $User; Password = $Password; HostName = $HostName; Port = $Port }
        return [pscustomobject]@{ Ok = $true; ServerVersion = "19.0"; Size = "10 MB"; Tables = 40; HasMigrations = $true; Error = "" }
    }

    @(
        "DATABASE_URL=postgres://erp:truncated@127.0.0.1:5433/admrail11",
        "POSTGRES_PASSWORD=p@ss:word"
    ) | Set-Content -LiteralPath $envPath -Encoding UTF8
    $erpStatus = Get-ErpStatus
    Check "الاسم من الرابط" { $erpStatus.DatabaseName -eq "admrail11" }
    Check "كلمة السر من POSTGRES_PASSWORD لا من الرابط" { $script:CapturedConnection.Password -eq "p@ss:word" }
    Check "المستخدم والبورت من الرابط" { ($script:CapturedConnection.User -eq "erp") -and ($script:CapturedConnection.Port -eq 5433) }
    Check "الحالة تُعلن الاتصال" { $erpStatus.DatabaseOk -eq $true }

    @("DATABASE_URL=postgres://erp:only_url@127.0.0.1:5433/admrail11") | Set-Content -LiteralPath $envPath -Encoding UTF8
    $null = Get-ErpStatus
    Check "بلا تجاوز: كلمة السر من الرابط" { $script:CapturedConnection.Password -eq "only_url" }

    $doctorText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Doctor.ps1") -Raw -Encoding UTF8
    Check "التشخيص يستخدم نفس مصدر بيانات الاتصال" { $doctorText -like "*Get-EnvDatabaseConnection*" }
} finally {
    if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("نجحت كل الفحوص: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
