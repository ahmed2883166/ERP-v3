#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : القاعدة الشغالة الآن
# ----------------------------------------------------------------------------
# المشكلة التي وُلدت منها هذه الدوال: البرنامج فتح على قاعدة فاضية، فظهرت
# الشاشات بقوايم فاضية وافتكر المالك إن بياناته اتمسحت — وهي مكانها في قاعدة
# تانية. الأداة كانت تعرض اسم القاعدة فقط داخل سطر الحالة، وبشرط نجاح الاتصال.
#
# القاعدة هنا: المصدر الوحيد للحقيقة هو .env نفسه، بنفس ترتيب قراءة البرنامج
# في backend/erp_v3/settings.py:
#   * DATABASE_URL إلزامي، ومنه الاسم والخادم والبورت والمستخدم.
#   * كلمة السر من POSTGRES_PASSWORD أو DB_PASSWORD لو موجودة — تتجاوز كلمة
#     السر المكتوبة داخل الرابط (لأن كلمة سر فيها @ أو : تقطع الرابط).
#   * DB_NAME (اسم قديم) و POSTGRES_DB لا يُقرآن إلا لو الرابط غائب، مع
#     POSTGRES_HOST و POSTGRES_PORT و POSTGRES_USER.
#
# العدّ (كام شركة وكام مستخدم) يتم بدور التطبيق نفسه من .env — لا يحتاج كلمة
# سر postgres، فالمالك يقدر يشوف الحقيقة حتى لو نسي كلمة سر المدير.
# ============================================================================

$script:ActiveDbSnapshotCache = $null
$script:ActiveDbSnapshotAt = [datetime]::MinValue

function Format-DatabaseErrorText {
    <#
      رسالة psql إنجليزية وتقنية، والمالك يقرأ عربيًا. نترجم المتكرر منها
      (كلمة سر، قاعدة غائبة، خادم واقف) ونقصّ الطويل — والتفصيل الخام يبقى في
      ErrorDetail للسجل.
    #>
    param([string]$Message)
    if ([string]::IsNullOrWhiteSpace($Message)) { return "خطأ غير معروف." }
    $text = $Message.Trim()
    if ($text -match 'password authentication failed') { return "كلمة سر مستخدم قاعدة البيانات غير مطابقة — راجع POSTGRES_PASSWORD في .env." }
    if ($text -match 'role "?([\w\-]+)"? does not exist') { return ("مستخدم قاعدة البيانات غير موجود على الخادم: " + $Matches[1]) }
    if ($text -match 'database "?([\w\-]+)"? does not exist') { return ("القاعدة غير موجودة على الخادم: " + $Matches[1]) }
    if ($text -match 'could not connect|Connection refused|timeout expired|No route to host') { return "تعذّر الوصول إلى خادم قاعدة البيانات — اتأكد أن الخدمة تعمل وأن العنوان والبورت صح." }
    if ($text -match 'no pg_hba.conf entry') { return "الخادم يرفض الاتصال من هذا العنوان — راجع إعدادات pg_hba.conf على الخادم." }
    if ($text -match 'permission denied for table') { return "مستخدم قاعدة البيانات لا يملك قراءة جداول البرنامج — راجع صلاحياته." }
    if ($text.Length -gt 160) { return ($text.Substring(0, 160) + "…") }
    return $text
}

function Invoke-ActiveDbQuery {
    <#
      ينفّذ استعلامًا على قاعدة بعينها ببيانات اتصال صريحة (لا يعتمد على
      متغيرات الاتصال العامة في الأداة): العنوان والبورت من .env قد يختلفان
      عن خادم الأداة المحلي.
      يُعيد الخرج الخام لـ psql. كلمة السر تمرّ في البيئة لا في سطر الأوامر.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Sql,
        [Parameter(Mandatory = $true)][string]$Database,
        [string]$User = "",
        [string]$Password = "",
        [string]$HostName = "127.0.0.1",
        [int]$Port = 5432,
        [int]$TimeoutSec = 20
    )
    $tools = Get-PgTools
    if (-not $tools -or -not $tools.psql) { throw "أدوات PostgreSQL (psql) غير مثبتة على هذا الجهاز." }
    $envMap = @{ PGPASSWORD = $Password; PGCLIENTENCODING = "UTF8"; PGCONNECT_TIMEOUT = "10" }
    # -w: لا يسأل عن كلمة سر أبدًا (سؤالها يعلّق الأداة بلا نافذة)
    $arguments = @(
        "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1",
        "-h", $HostName,
        "-p", [string]$Port,
        "-U", $User,
        "-d", $Database,
        "-A", "-t",
        "-f", "-"
    )
    $result = Invoke-Process -FilePath $tools.psql -Arguments $arguments -Environment $envMap -StandardInput ($Sql.TrimEnd() + "`n") -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) {
        $detail = ($result.Error + " " + $result.Output).Trim()
        throw ("PostgreSQL رفض الاستعلام: " + $detail)
    }
    return $result.Output
}

function Get-DatabaseTableCounts {
    <#
      عدد الشركات والمستخدمين في قاعدة بعينها — استعلام مباشر على الجداول
      الحقيقية (core_company و core_user) بدور التطبيق، بلا كلمة سر مدير.
      الجدول الغائب يعني قاعدة لم تُرحَّل بعد، لا خطأ: تُعلَّم HasCompanyTable=false.
      لا ترمي استثناء: الفشل يُعاد في Error لتعرضه الواجهة كما هو.
    #>
    param(
        [string]$Database,
        [string]$User = "",
        [string]$Password = "",
        [string]$HostName = "127.0.0.1",
        [int]$Port = 5432,
        [int]$TimeoutSec = 20
    )
    $result = [pscustomobject]@{
        Ok              = $false
        Database        = $Database
        Companies       = -1
        Users           = -1
        HasCompanyTable = $false
        HasUserTable    = $false
        HasMigrations   = $false
        Error           = ""
        ErrorDetail     = ""
    }
    if ([string]::IsNullOrWhiteSpace($Database)) {
        $result.Error = "اسم القاعدة غير معروف — لم يُقرأ من .env."
        return $result
    }
    $probeSql = @"
SELECT json_build_object(
  'migrations', to_regclass('public.django_migrations') IS NOT NULL,
  'companies', to_regclass('public.core_company') IS NOT NULL,
  'users', to_regclass('public.core_user') IS NOT NULL
)::text;
"@
    try {
        $raw = Invoke-ActiveDbQuery -Sql $probeSql -Database $Database -User $User -Password $Password -HostName $HostName -Port $Port -TimeoutSec $TimeoutSec
    } catch {
        $result.ErrorDetail = $_.Exception.Message
        $result.Error = Format-DatabaseErrorText -Message $result.ErrorDetail
        return $result
    }
    $probe = $null
    try {
        $firstLine = ($raw -split "\r?\n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -First 1)
        $probe = $firstLine | ConvertFrom-Json
    } catch {
        $result.Error = "خرج غير مفهوم من psql."
        return $result
    }
    if (-not $probe) {
        $result.Error = "خرج فارغ من psql."
        return $result
    }
    $result.HasMigrations = [bool]$probe.migrations
    $result.HasCompanyTable = [bool]$probe.companies
    $result.HasUserTable = [bool]$probe.users
    if (-not $result.HasCompanyTable -and -not $result.HasUserTable) {
        # قاعدة بلا جداول البرنامج: فاضية بالتعريف، ولا داعي لاستعلام يفشل
        $result.Ok = $true
        $result.Companies = 0
        $result.Users = 0
        return $result
    }
    # الجدول الغائب لا يُستعلم عنه أصلًا: ذكره داخل CASE لا يمنع خطأ التحليل
    $pairs = @()
    if ($result.HasCompanyTable) { $pairs += "'companies', (SELECT count(*) FROM public.core_company)" }
    if ($result.HasUserTable) { $pairs += "'users', (SELECT count(*) FROM public.core_user)" }
    $countSql = "SELECT json_build_object(" + ($pairs -join ", ") + ")::text;"
    try {
        $rawCounts = Invoke-ActiveDbQuery -Sql $countSql -Database $Database -User $User -Password $Password -HostName $HostName -Port $Port -TimeoutSec $TimeoutSec
        $firstCount = ($rawCounts -split "\r?\n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -First 1)
        $counts = $firstCount | ConvertFrom-Json
    } catch {
        $result.ErrorDetail = $_.Exception.Message
        $result.Error = Format-DatabaseErrorText -Message $result.ErrorDetail
        return $result
    }
    $result.Ok = $true
    if ($result.HasCompanyTable) { $result.Companies = [int]$counts.companies }
    if ($result.HasUserTable) { $result.Users = [int]$counts.users }
    return $result
}

function Get-ActiveDatabaseSnapshot {
    <#
      صورة كاملة لحالة القاعدة الشغالة: بيانات .env + الأعداد. تُحفظ دقيقة
      واحدة حتى لا يستعلم شريط الحالة قاعدة البيانات مع كل ضغطة زر.
      -Refresh يتجاوز الحفظ (بعد تبديل القاعدة أو الترحيل أو زر التحديث).
    #>
    param([switch]$Refresh, [int]$MaxAgeSeconds = 60)
    if (-not $Refresh -and $script:ActiveDbSnapshotCache) {
        $age = ((Get-Date) - $script:ActiveDbSnapshotAt).TotalSeconds
        if ($age -ge 0 -and $age -lt $MaxAgeSeconds) { return $script:ActiveDbSnapshotCache }
    }
    $info = Get-EnvDatabaseConnection
    $contents = $null
    if ($info.Name -and -not $info.Error) {
        $contents = Get-DatabaseTableCounts -Database $info.Name -User $info.User -Password $info.Password -HostName $info.HostName -Port $info.Port
    }
    $snapshot = [pscustomobject]@{ Info = $info; Contents = $contents; At = (Get-Date) }
    $script:ActiveDbSnapshotCache = $snapshot
    $script:ActiveDbSnapshotAt = $snapshot.At
    return $snapshot
}

function Reset-ActiveDatabaseCache {
    <# يُلزم القراءة التالية من .env ومن قاعدة البيانات — بعد أي تغيير حقيقي #>
    $script:ActiveDbSnapshotCache = $null
    $script:ActiveDbSnapshotAt = [datetime]::MinValue
}

function Format-ActiveDatabaseLine {
    <# السطر البارز: اسم القاعدة الشغالة والبورت والمستخدم — كما هي في .env #>
    param($Info)
    if (-not $Info) { return "القاعدة الشغالة: غير معروفة" }
    if (-not $Info.EnvExists) { return "القاعدة الشغالة: لا يوجد ملف إعداد .env بعد" }
    if (-not $Info.Name) {
        if ($Info.Error) { return ("القاعدة الشغالة: تعذّرت القراءة — " + $Info.Error) }
        return "القاعدة الشغالة: غير مضبوطة في .env"
    }
    $text = "القاعدة الشغالة: " + $Info.Name
    $extra = @()
    if ($Info.HostName) { $extra += ("الخادم " + $Info.HostName) }
    if ($Info.Port -gt 0) { $extra += ("البورت " + $Info.Port) }
    if ($Info.User) { $extra += ("المستخدم " + $Info.User) }
    if ($extra.Count -gt 0) { $text += " — " + ($extra -join " — ") }
    if ($Info.Error) { $text += " — " + $Info.Error }
    return $text
}

function Format-ActiveDatabaseContentsLine {
    <#
      سطر الأعداد: الشركات والمستخدمون في القاعدة الشغالة. اللون هو الرسالة:
      أخضر = فيها شغل، أحمر = فاضية (دي الحالة اللي لبّست على المالك).
    #>
    param($Info, $Contents)
    $out = [pscustomobject]@{ Text = ""; Color = "#555555" }
    if (-not $Info -or -not $Info.Name) {
        $out.Text = "عدد الشركات والمستخدمين: يظهر بعد ضبط القاعدة في .env."
        return $out
    }
    if (-not $Contents) {
        $out.Text = "عدد الشركات والمستخدمين: لم يُقرأ بعد."
        return $out
    }
    if (-not $Contents.Ok) {
        $out.Text = "عدد الشركات والمستخدمين: تعذّر العدّ — " + $Contents.Error
        $out.Color = "#b07800"
        return $out
    }
    if (-not $Contents.HasCompanyTable) {
        $out.Text = "القاعدة فاضية تمامًا: مفيش جداول البرنامج فيها — مش دي قاعدة شغلك، أو لسه ما اتعملهاش ترحيل."
        $out.Color = "#aa2222"
        return $out
    }
    if ($Contents.Companies -le 0) {
        $out.Text = ("القاعدة فيها صفر شركة و" + $Contents.Users + " مستخدم — يعني فاضية: بياناتك في قاعدة تانية، واسمها في القائمة تحت.")
        $out.Color = "#aa2222"
        return $out
    }
    $out.Text = ("الشركات: " + $Contents.Companies + " — المستخدمون: " + $Contents.Users + " — البيانات موجودة، دي قاعدة شغلك.")
    $out.Color = "#1a7f37"
    return $out
}

function Format-ActiveDatabaseStatusLine {
    <# سطر واحد لشريط الحالة في تبويب «الحالة والتشغيل» #>
    param($Info, $Contents, [bool]$Connected = $true)
    if (-not $Info) { return "قاعدة البيانات: غير معروفة" }
    if (-not $Info.EnvExists) { return "لم يُنفّذ الإعداد الأول" }
    if (-not $Info.Name) { return "قاعدة البيانات غير مضبوطة في .env" }
    $head = "قاعدة " + $Info.Name
    if ($Info.Port -gt 0) { $head += " (بورت " + $Info.Port + ")" }
    if ($Info.User) { $head += " مستخدم " + $Info.User }
    # نجاح استعلام الأعداد دليل قاطع على الاتصال: فحص الأداة يقرأ كلمة السر من
    # الرابط وحده، وقد تتجاوزها .env بـ POSTGRES_PASSWORD، فلا نعلن «غير متصلة»
    # وقاعدة البيانات تجيب أعدادها.
    if (-not $Connected -and -not ($Contents -and $Contents.Ok)) { return ($head + " — غير متصلة") }
    if (-not $Contents) { return ($head + " — متصلة") }
    if (-not $Contents.Ok) { return ($head + " — متصلة، وتعذّر عدّ الشركات") }
    if (-not $Contents.HasCompanyTable) { return ($head + " — متصلة لكنها فاضية: مفيش جداول البرنامج") }
    if ($Contents.Companies -le 0) { return ($head + " — متصلة لكنها فاضية: صفر شركة") }
    return ($head + " — متصلة: " + $Contents.Companies + " شركة و" + $Contents.Users + " مستخدم")
}
