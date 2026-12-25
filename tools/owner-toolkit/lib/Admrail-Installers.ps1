#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : تنزيل وتثبيت المتطلبات بلا خطوات يدوية
#
#   Python  : يُنزَّل من python.org ويُثبَّت بصمت (تثبيت للمستخدم، بلا صلاحيات
#             مسؤول) ثم يُتحقق من pip.
#   Node.js : يُنزَّل من nodejs.org ويُفَكّ في مجلد الأداة (بلا مسؤول وبلا
#             Windows Installer) ثم يُضاف إلى PATH — يكفي لبناء الواجهة.
#   PostgreSQL: لا يُثبَّت أبدًا. يُكتشف المحلي (الخدمة، الإصدار، المنفذ،
#             مجلد bin) ويُستخدم كما هو، أو يُضبط خادم آخر في الشبكة بعد
#             اختبار الاتصال. إن لم يوجد أو كان أقدم من 19: رسالة عربية
#             ورابط تنزيل مباشر، والقرار للمالك.
#
# كل قرار أو رسالة هنا دالة صرفة (بلا شبكة وبلا تثبيت) حتى تُختبر على أي
# نظام. دوال التثبيت تقبل -WhatIf فلا تغيّر شيئًا على الجهاز.
# ============================================================================

$script:MinimumPythonVersion   = "3.12"
$script:PythonInstallerVersion = "3.12.10"   # آخر إصدار 3.12 فيه مثبّت ويندوز رسمي (بعدها إصدارات أمنية بلا مثبّتات)
$script:MinimumNodeVersion     = "20.19.0"  # الحد الافتراضي لو الحزمة مفيهاش engines.node (vite 8 يطلب ^20.19.0 || >=22.12.0)
$script:NodeFallbackVersion    = "v26.15.0"  # يُستخدم لو تعذّر قراءة قائمة إصدارات Node (بلا إنترنت)
$script:MinimumPostgresMajor   = 19

$script:PythonDownloadBase  = "https://www.python.org/ftp/python"
$script:NodeDownloadBase    = "https://nodejs.org/dist"
$script:NodeIndexUrl        = "https://nodejs.org/dist/index.json"
$script:PostgresDownloadPage = "https://www.enterprisedb.com/downloads/postgres-postgresql-downloads"
$script:PostgresDirectUrl    = "https://get.enterprisedb.com/postgresql/postgresql-19.0-4-windows-x64.exe"
$script:PostgresChecksumUrl  = "https://get.enterprisedb.com/postgresql/postgresql-19.0-4-windows-x64.exe.sha256"

# ----------------------------------------------------------------------------
# قرارات صرفة (بلا شبكة وبلا لمس الجهاز) — تُختبر مباشرة
# ----------------------------------------------------------------------------

function ConvertTo-ToolkitVersion {
    <# يحوّل نص إصدار (3.12.10 / v26.15.0 / 19.0) إلى [version] أو $null #>
    param([string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return $null }
    $match = [regex]::Match($Text.Trim(), '^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?')
    if (-not $match.Success) { return $null }
    $major = [int]$match.Groups[1].Value
    $minor = 0
    $build = 0
    if ($match.Groups[2].Success) { $minor = [int]$match.Groups[2].Value }
    if ($match.Groups[3].Success) { $build = [int]$match.Groups[3].Value }
    return (New-Object System.Version($major, $minor, $build))
}

function Test-VersionAtLeast {
    <# هل النص $Version >= $Minimum؟ نص غير مفهوم = $false #>
    param([string]$Version, [string]$Minimum)
    $have = ConvertTo-ToolkitVersion $Version
    $need = ConvertTo-ToolkitVersion $Minimum
    if (-not $have -or -not $need) { return $false }
    return ($have -ge $need)
}

function Get-FrontendNodeRangeFromJson {
    <# مدى Node المطلوب من نص frontend\package.json (`engines.node`)، أو سلسلة فاضية #>
    param([string]$Json)
    if ([string]::IsNullOrWhiteSpace($Json)) { return "" }
    try {
        $data = $Json | ConvertFrom-Json
        if (-not $data) { return "" }
        if ($data.PSObject.Properties.Name -notcontains "engines") { return "" }
        if (-not $data.engines) { return "" }
        if ($data.engines.PSObject.Properties.Name -notcontains "node") { return "" }
        return ([string]$data.engines.node).Trim()
    } catch { return "" }
}

function Get-FrontendNodeMinimum {
    <#
      أقل إصدار Node تقبله الواجهة، من `engines.node` في frontend\package.json.
      ليه: الحد الثابت 18 كان أقدم من اللي الواجهة بتطلبه فعليًا (vite 8:
      `^20.19.0 || >=22.12.0`)، فالفحص كان يعدّي وجهاز المالك عليه Node 18
      وبعدها يفشل البناء برسالة عامة مش مفهومة.
      المدى ممكن يكون مركّبًا (`^20.19.0 || >=22.12.0`): نأخذ أقل رقم فيه لأنه
      أقل إصدار مقبول. مفيش حقل/mفيش ملف = الحد الافتراضي القديم.
    #>
    param([string]$PackageRoot = "", [string]$Range = "")
    if ([string]::IsNullOrWhiteSpace($Range) -and -not [string]::IsNullOrWhiteSpace($PackageRoot)) {
        $packageJson = Join-Path (Join-Path $PackageRoot "frontend") "package.json"
        if (Test-Path -LiteralPath $packageJson -PathType Leaf) {
            try {
                $Range = Get-FrontendNodeRangeFromJson -Json (Get-Content -LiteralPath $packageJson -Raw -Encoding UTF8)
            } catch { $Range = "" }
        }
    }
    if ([string]::IsNullOrWhiteSpace($Range)) { return $script:MinimumNodeVersion }
    $best = $null
    foreach ($match in [regex]::Matches($Range, '\d+(?:\.\d+){0,2}')) {
        $candidate = ConvertTo-ToolkitVersion $match.Value
        if (-not $candidate) { continue }
        if ($null -eq $best -or $candidate -lt $best) { $best = $candidate }
    }
    if ($null -eq $best) { return $script:MinimumNodeVersion }
    return $best.ToString()
}

function Get-ErpNpmPath {
    <#
      مسار npm بنفس ترتيب Get-NodeRuntimeStatus: نسخة الأداة المحمولة أولًا ثم PATH.
      ليه: الفحص كان بيلاقي Node المحمول، والبناء يدوّر على npm في PATH بس —
      فيفشل بـ«npm غير موجود» وجهاز عليه Node من الأداة نفسها.
    #>
    param($Status)
    if (-not $Status) { $Status = Get-NodeRuntimeStatus }
    if ($Status -and $Status.NpmPath -and (Test-Path -LiteralPath ([string]$Status.NpmPath) -PathType Leaf)) { return ([string]$Status.NpmPath) }
    $npm = Get-Command "npm.cmd" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npm) { $npm = Get-Command "npm" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($npm -and $npm.Source) { return ([string]$npm.Source) }
    return ""
}

function Get-PythonInstallDecision {
    <#
      قرار Python: تثبيت / تخطٍّ / إصلاح pip.
      DetectedVersion = الإصدار الموجود (فارغ = غير مثبت)، PipOk = هل pip يعمل.
    #>
    param([string]$DetectedVersion, [bool]$PipOk = $true, [switch]$Force)
    if ([string]::IsNullOrWhiteSpace($DetectedVersion)) {
        return [pscustomobject]@{
            Action = "Install"
            Reason = "بايثون غير مثبت على هذا الجهاز — ستُنزَّل نسخة $script:PythonInstallerVersion وتُثبَّت بصمت."
        }
    }
    if (-not (Test-VersionAtLeast $DetectedVersion $script:MinimumPythonVersion)) {
        return [pscustomobject]@{
            Action = "Install"
            Reason = ("الموجود بايثون " + $DetectedVersion + " وهو أقدم من " + $script:MinimumPythonVersion +
                      " — ستُثبَّت نسخة " + $script:PythonInstallerVersion + " إلى جانبه، والقديمة تبقى كما هي.")
        }
    }
    if (-not $PipOk) {
        return [pscustomobject]@{
            Action = "RepairPip"
            Reason = ("بايثون " + $DetectedVersion + " موجود لكن pip لا يعمل — ستُصلَح أداة pip (ensurepip) بلا إعادة تثبيت.")
        }
    }
    if ($Force) {
        return [pscustomobject]@{
            Action = "Install"
            Reason = ("بايثون " + $DetectedVersion + " موجود ويعمل — سيُعاد التثبيت لأنك طلبت ذلك صراحة.")
        }
    }
    return [pscustomobject]@{ Action = "Skip"; Reason = ("بايثون " + $DetectedVersion + " موجود وpip يعمل — لا حاجة لتثبيت.") }
}

function Get-NodeInstallDecision {
    param([string]$DetectedVersion, [switch]$Force)
    if ([string]::IsNullOrWhiteSpace($DetectedVersion)) {
        return [pscustomobject]@{
            Action = "Install"
            Reason = "Node.js غير مثبت — سيُنزَّل ويُفَكّ داخل مجلد الأداة بلا صلاحيات مسؤول (مطلوب لبناء الواجهة)."
        }
    }
    if (-not (Test-VersionAtLeast $DetectedVersion $script:MinimumNodeVersion)) {
        return [pscustomobject]@{
            Action = "Install"
            Reason = ("الموجود Node.js " + $DetectedVersion + " وهو أقدم من " + $script:MinimumNodeVersion +
                      " — ستُضاف نسخة أحدث داخل مجلد الأداة وتُستخدم هي، والقديمة تبقى كما هي.")
        }
    }
    if ($Force) {
        return [pscustomobject]@{ Action = "Install"; Reason = ("Node.js " + $DetectedVersion + " موجود — سيُعاد التثبيت لأنك طلبت ذلك صراحة.") }
    }
    return [pscustomobject]@{ Action = "Skip"; Reason = ("Node.js " + $DetectedVersion + " موجود — لا حاجة لتثبيت.") }
}

function Get-PostgresInstallDecision {
    <#
      قرار PostgreSQL: لا تثبيت تلقائي أبدًا.
      Action = Use (استخدم الموجود) / Manual (نزّل يدويًا) / Remote (خادم آخر)
    #>
    param([int]$MajorVersion, [bool]$RemoteConfigured = $false, [string]$RemoteHost = "")
    if ($RemoteConfigured) {
        return [pscustomobject]@{
            Action = "Remote"
            Reason = ("البرنامج مضبوط على خادم PostgreSQL آخر (" + $RemoteHost + ") — لا يُثبَّت شيء على هذا الجهاز.")
        }
    }
    if ($MajorVersion -le 0) {
        return [pscustomobject]@{
            Action = "Manual"
            Reason = "PostgreSQL غير موجود على هذا الجهاز. الأداة لا تثبّته: نزّله وثبّته مرة واحدة، أو اضبط خادمًا آخر في الشبكة."
        }
    }
    if ($MajorVersion -lt $script:MinimumPostgresMajor) {
        return [pscustomobject]@{
            Action = "Manual"
            Reason = ("الموجود PostgreSQL " + $MajorVersion + " والبرنامج يحتاج " + $script:MinimumPostgresMajor +
                      ". لن تُثبَّت نسخة ثانية تلقائيًا — القرار لك: رقِّ النسخة، أو اضبط خادمًا آخر، أو اتركها إن كنت تعرف ما تفعل.")
        }
    }
    return [pscustomobject]@{ Action = "Use"; Reason = ("PostgreSQL " + $MajorVersion + " موجود — سيُستخدم كما هو بلا تثبيت.") }
}

function Get-InstallerExitResult {
    <# يترجم كود خروج المثبّت إلى نتيجة ورسالة عربية وخطوة تالية #>
    param([string]$Kind = "Python", [int]$ExitCode = 0)
    $label = "بايثون"
    if ($Kind -eq "Node") { $label = "Node.js" }
    switch ($ExitCode) {
        0    { return [pscustomobject]@{ Ok = $true;  NeedsReboot = $false; Message = ("تم تثبيت " + $label + " بنجاح.") } }
        3010 { return [pscustomobject]@{ Ok = $true;  NeedsReboot = $true;  Message = ("تم تثبيت " + $label + "، لكن ويندوز يطلب إعادة تشغيل لإكمال التثبيت. أعِد تشغيل الجهاز ثم اضغط «فحص المتطلبات».") } }
        1641 { return [pscustomobject]@{ Ok = $true;  NeedsReboot = $true;  Message = ("تم تثبيت " + $label + " وأعاد المثبّت تشغيل الجهاز. بعد الإقلاع اضغط «فحص المتطلبات».") } }
        1602 { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("أُلغي تثبيت " + $label + " قبل أن يكتمل. أعد المحاولة من الزر نفسه.") } }
        1603 { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("فشل تثبيت " + $label + " (1603) — غالبًا نسخة أخرى قيد التثبيت أو نقص صلاحيات على مجلد التثبيت. أغلق نوافذ التثبيت الأخرى وأعد المحاولة، وإن تكرر شغّل الأداة كمسؤول.") } }
        1618 { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("تثبيت آخر ما زال يعمل على الجهاز (1618). انتظر دقيقة ثم أعد المحاولة.") } }
        1625 { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("سياسة الجهاز تمنع التثبيت (1625). تواصل مع مسؤول النظام، أو استخدم نسخة محمولة إن وُجدت.") } }
        5    { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("ويندوز رفض التثبيت لعدم كفاية الصلاحيات (5). أغلق الأداة وافتحها بـ«تشغيل كمسؤول» ثم أعد المحاولة.") } }
        2    { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("لم يبدأ ملف تثبيت " + $label + " (2) — الملف تالف أو ناقص. اضغط الزر مرة أخرى ليُعاد التنزيل.") } }
        -1   { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("تعذّر تشغيل ملف تثبيت " + $label + ". الملف قد يكون محذوفًا أو محجوبًا بسياسة أمان — أعد المحاولة، وإن تكرر راجع السجل.") } }
        -2   { return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("انتهت المهلة قبل انتهاء تثبيت " + $label + ". قد يكون التثبيت أكمل في الخلفية: اضغط «فحص المتطلبات» قبل إعادة المحاولة.") } }
        default {
            return [pscustomobject]@{ Ok = $false; NeedsReboot = $false; Message = ("فشل تثبيت " + $label + " بكود " + $ExitCode + ". راجع السجل في مجلد logs، وأعد المحاولة؛ وإن تكرر شغّل الأداة كمسؤول.") }
        }
    }
}

function Get-DownloadFailureMessage {
    <# رسالة عربية لكل سبب فشل تنزيل، مع الخطوة التالية #>
    param([string]$Reason = "Unknown", [string]$Url = "")
    $tail = if ($Url) { "`nرابط التنزيل المباشر (افتحه في المتصفح إن استمر الفشل): " + $Url } else { "" }
    switch ($Reason) {
        "NoInternet" { return ("لا يوجد اتصال بإنترنت على هذا الجهاز — تعذّر التنزيل." + $tail + "`nلو الجهاز يعمل على شبكة بلا إنترنت، نزّل الملف من جهاز آخر وضعه في مجلد التنزيل ثم اضغط الزر مرة أخرى.") }
        "Unreachable" { return ("تعذّر الوصول إلى خادم التنزيل — لا اتصال بالشبكة أو الموقع محجوب على هذا الجهاز." + $tail) }
        "HttpError"  { return ("الخادم رفض التنزيل (رمز خطأ). قد يكون الرابط تغيّر أو الشبكة تحجب الموقع." + $tail) }
        "Truncated"  { return ("التنزيل توقف قبل اكتمال الملف (اتصال متقطع). أعد المحاولة — الأداة تُكمل من حيث توقفت." + $tail) }
        "Timeout"    { return ("انتهت مهلة التنزيل. الاتصال بطيء أو متقطع — أعد المحاولة." + $tail) }
        "Signature"  { return ("الملف نُزّل لكن توقيعه الرقمي غير سليم — لا يُشغَّل. الملف قد يكون تالفًا أو تم العبث به. احذفه وأعد المحاولة." + $tail) }
        "Disk"       { return "تعذّر الكتابة على القرص (المساحة ممتلئة أو المجلد محمي). أفرغ مساحة ثم أعد المحاولة." }
        default      { return ("تعذّر تنزيل الملف لسبب غير متوقع." + $tail) }
    }
}

function New-PythonInstallerUrl {
    <# رابط مثبّت Python الرسمي لويندوز حسب المعمارية #>
    param([string]$Version = "", [string]$Architecture = "")
    if ([string]::IsNullOrWhiteSpace($Version)) { $Version = $script:PythonInstallerVersion }
    if ([string]::IsNullOrWhiteSpace($Architecture)) { $Architecture = "amd64" }
    return ($script:PythonDownloadBase + "/" + $Version + "/python-" + $Version + "-" + $Architecture + ".exe")
}

function New-NodeArchiveUrl {
    <# رابط أرشيف Node.js المحمول لويندوز (x64 أو arm64) #>
    param([string]$Version = "", [string]$Architecture = "x64")
    if ([string]::IsNullOrWhiteSpace($Version)) { $Version = $script:NodeFallbackVersion }
    return ($script:NodeDownloadBase + "/" + $Version + "/node-" + $Version + "-win-" + $Architecture + ".zip")
}

function Get-PostgresDownloadInfo {
    <# معلومات التنزيل اليدوي لـPostgreSQL 19 (الأداة لا تثبّته) #>
    return [pscustomobject]@{
        MinimumMajor = $script:MinimumPostgresMajor
        DirectUrl    = $script:PostgresDirectUrl
        PageUrl      = $script:PostgresDownloadPage
        ChecksumUrl  = $script:PostgresChecksumUrl
    }
}

function Get-NodeLtsVersion {
    <# أحدث إصدار LTS من قائمة nodejs.org — يرجع الإصدار الاحتياطي لو تعذّر الاتصال #>
    param([object[]]$Index = $null)
    if ($null -eq $Index) { return $script:NodeFallbackVersion }
    foreach ($entry in $Index) {
        if ($entry -and $entry.lts) { return [string]$entry.version }
    }
    return $script:NodeFallbackVersion
}

# ----------------------------------------------------------------------------
# اكتشاف ما هو مثبت فعلًا
# ----------------------------------------------------------------------------

function Get-PythonRuntimeStatus {
    <# حالة بايثون: المسار، الإصدار، وهل pip يعمل #>
    param([string]$AppRoot)
    $exe = Get-PythonExe -AppRoot $AppRoot
    if (-not $exe) {
        return [pscustomobject]@{ Found = $false; Path = ""; Version = ""; PipOk = $false; PipVersion = ""; Error = "غير مثبت" }
    }
    $versionResult = Invoke-Process -FilePath $exe -Arguments @("-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])") -TimeoutSec 30
    if ($versionResult.ExitCode -ne 0) {
        return [pscustomobject]@{ Found = $false; Path = $exe; Version = ""; PipOk = $false; PipVersion = ""; Error = (($versionResult.Error + " " + $versionResult.Output).Trim()) }
    }
    $pip = Invoke-Process -FilePath $exe -Arguments @("-m", "pip", "--version") -TimeoutSec 60
    $pipText = ($pip.Output).Trim()
    return [pscustomobject]@{
        Found      = $true
        Path       = $exe
        Version    = ($versionResult.Output).Trim()
        PipOk      = ($pip.ExitCode -eq 0)
        PipVersion = $pipText
        Error      = ""
    }
}

function Get-NodeRuntimeRoot {
    <# مجلد Node المحمول الخاص بالأداة (لا يمس تثبيتًا آخر على الجهاز) #>
    param([string]$Version = "", [string]$Architecture = "")
    if ([string]::IsNullOrWhiteSpace($Architecture)) { $Architecture = Get-WindowsArchitecture }
    if ([string]::IsNullOrWhiteSpace($Version)) {
        $stateRoot = Get-ToolkitStateRoot
        $runtime = Join-Path $stateRoot "runtime"
        if (Test-Path -LiteralPath $runtime -PathType Container) {
            $existing = @(Get-ChildItem -LiteralPath $runtime -Directory -Filter ("node-v*-win-" + $Architecture) -ErrorAction SilentlyContinue |
                Sort-Object -Property Name -Descending | Select-Object -First 1)
            if ($existing.Count -gt 0) { return $existing[0].FullName }
        }
        return (Join-Path (Join-Path $stateRoot "runtime") ("node-" + $script:NodeFallbackVersion + "-win-" + $Architecture))
    }
    return (Join-Path (Join-Path (Get-ToolkitStateRoot) "runtime") ("node-" + $Version + "-win-" + $Architecture))
}

function Get-WindowsArchitecture {
    <# amd64 أو arm64 — لتختار الملف الصحيح من مواقع التنزيل #>
    $arch = $env:PROCESSOR_ARCHITECTURE
    if ([string]::IsNullOrWhiteSpace($arch)) { $arch = $env:PROCESSOR_ARCHITEW6432 }
    if ($arch -eq "ARM64") { return "arm64" }
    return "amd64"
}

function Get-NodeRuntimeStatus {
    <# حالة Node.js: أولًا نسخة الأداة المحمولة، ثم PATH #>
    param([string]$AppRoot)
    $root = Get-NodeRuntimeRoot
    $npmCandidates = @((Join-Path $root "npm.cmd"))
    $npm = Get-Command "npm.cmd" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npm) { $npm = Get-Command "npm" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($npm -and $npm.Source) { $npmCandidates += $npm.Source }
    foreach ($candidate in $npmCandidates) {
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $dir = Split-Path -Parent $candidate
        $nodeExe = Join-Path $dir "node.exe"
        if (-not (Test-Path -LiteralPath $nodeExe -PathType Leaf)) { $nodeExe = Join-Path $dir "node" }
        $version = ""
        if (Test-Path -LiteralPath $nodeExe -PathType Leaf) {
            $result = Invoke-Process -FilePath $nodeExe -Arguments @("--version") -TimeoutSec 20
            $version = ($result.Output).Trim()
        }
        return [pscustomobject]@{ Found = $true; NpmPath = $candidate; NodePath = $nodeExe; Version = $version; Root = $dir }
    }
    return [pscustomobject]@{ Found = $false; NpmPath = ""; NodePath = ""; Version = ""; Root = $root }
}

# ----------------------------------------------------------------------------
# شبكة وتنزيل
# ----------------------------------------------------------------------------

function Test-InternetAccess {
    <# فحص سريع لاتصال الإنترنت (TCP 443) بلا الاعتماد على DNS للاسم #>
    param([string]$HostName = "www.python.org", [int]$Port = 443, [int]$TimeoutSec = 8)
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutSec * 1000)) {
            return [pscustomobject]@{ Ok = $false; Detail = ("لا استجابة من " + $HostName + " خلال " + $TimeoutSec + " ثانية.") }
        }
        $client.EndConnect($async)
        return [pscustomobject]@{ Ok = $true; Detail = ("اتصال سليم بـ " + $HostName) }
    } catch {
        return [pscustomobject]@{ Ok = $false; Detail = ("تعذّر الاتصال بـ " + $HostName + ": " + $_.Exception.Message) }
    } finally {
        if ($client) { try { $client.Close() } catch { } }
    }
}

function Get-RemoteJson {
    <# يقرأ JSON من عنوان (قائمة إصدارات Node مثلًا) — يرجع $null عند الفشل #>
    param([string]$Url, [int]$TimeoutSec = 20)
    try {
        if ($PSVersionTable.PSVersion.Major -lt 6) {
            try { [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12 } catch { }
            return (Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop).Content | ConvertFrom-Json
        }
        return (Invoke-WebRequest -Uri $Url -TimeoutSec $TimeoutSec -ErrorAction Stop).Content | ConvertFrom-Json
    } catch {
        Write-ToolkitLog ("تعذّرت قراءة " + $Url + ": " + $_.Exception.Message) "WARN"
        return $null
    }
}

function Invoke-DownloadFile {
    <#
      تنزيل مع إعادة محاولة واستكمال من موضع التوقف.
      يعيد: Ok / Path / Reason / Detail. لا يرمي استثناءً.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Destination,
        [long]$MinBytes = 1024,
        [int]$Attempts = 3,
        [int]$TimeoutSec = 900,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $partial = $Destination + ".part"
    $directory = Split-Path -Parent $Destination
    if ($directory -and -not (Test-Path -LiteralPath $directory -PathType Container)) {
        try { New-Item -ItemType Directory -Force -Path $directory | Out-Null } catch { }
    }
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        try { [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12 } catch { }
    }
    $reason = "Unknown"
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $resumeFrom = 0
        if (Test-Path -LiteralPath $partial -PathType Leaf) {
            try { $resumeFrom = (Get-Item -LiteralPath $partial).Length } catch { $resumeFrom = 0 }
        }
        if ($resumeFrom -gt 0) { Say ("إكمال التنزيل من " + [math]::Round($resumeFrom / 1MB, 1) + " ميجابايت (محاولة " + $attempt + " من " + $Attempts + ") ...") }
        else { Say ("تنزيل " + $Url + " (محاولة " + $attempt + " من " + $Attempts + ") ...") }
        $response = $null
        $stream = $null
        $file = $null
        try {
            $request = [System.Net.HttpWebRequest]::Create($Url)
            $request.UserAgent = "Admrail-Owner-Toolkit"
            $request.Timeout = 30000
            $request.ReadWriteTimeout = 120000
            $request.AllowAutoRedirect = $true
            if ($resumeFrom -gt 0) { $request.AddRange([long]$resumeFrom) }
            $response = $request.GetResponse()
            $expected = $response.ContentLength
            if ($resumeFrom -gt 0 -and ([int]$response.StatusCode -ne 206)) {
                # الخادم لا يدعم الاستكمال: ابدأ من جديد
                $resumeFrom = 0
                if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue }
            }
            $mode = [System.IO.FileMode]::Append
            if ($resumeFrom -eq 0) { $mode = [System.IO.FileMode]::Create }
            $file = [System.IO.File]::Open($partial, $mode, [System.IO.FileAccess]::Write)
            $stream = $response.GetResponseStream()
            $buffer = New-Object byte[] 131072
            $deadline = (Get-Date).AddSeconds($TimeoutSec)
            while ($true) {
                $read = $stream.Read($buffer, 0, $buffer.Length)
                if ($read -le 0) { break }
                $file.Write($buffer, 0, $read)
                if ((Get-Date) -gt $deadline) { throw [System.TimeoutException]::new("تجاوزت مدة التنزيل المسموحة.") }
            }
            $file.Close(); $file = $null
            $stream.Close(); $stream = $null
            $response.Close(); $response = $null
            $size = (Get-Item -LiteralPath $partial).Length
            if ($expected -ge 0 -and $size -lt ($resumeFrom + $expected)) {
                $reason = "Truncated"
                Say ("التنزيل توقف عند " + [math]::Round($size / 1MB, 1) + " من " + [math]::Round(($resumeFrom + $expected) / 1MB, 1) + " ميجابايت.")
                Start-Sleep -Seconds 2
                continue
            }
            if ($size -lt $MinBytes) {
                $reason = "HttpError"
                Say ("الملف المنزَّل أصغر من المتوقع (" + $size + " بايت).")
                Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
                continue
            }
            Move-Item -LiteralPath $partial -Destination $Destination -Force
            Say ("اكتمل التنزيل: " + [math]::Round($size / 1MB, 1) + " ميجابايت.")
            return [pscustomobject]@{ Ok = $true; Path = $Destination; Reason = ""; Detail = "" }
        } catch {
            $message = $_.Exception.Message
            if ($_.Exception -is [System.TimeoutException]) { $reason = "Timeout" }
            elseif ($message -match "404|403|401|410") { $reason = "HttpError" }
            elseif ($message -match "(?i)name or service|remote name|could not be resolved|no such host|nodename nor servname|لا يوجد اتصال") { $reason = "NoInternet" }
            elseif ($message -match "(?i)connection refused|actively refused|no route to host|network is unreachable") { $reason = "Unreachable" }
            elseif ($message -match "(?i)timed out|timeout|مهلة") { $reason = "Timeout" }
            else { $reason = "Truncated" }
            Say ("تعذّر التنزيل: " + $message)
            Start-Sleep -Seconds 2
        } finally {
            if ($file) { try { $file.Close() } catch { } }
            if ($stream) { try { $stream.Close() } catch { } }
            if ($response) { try { $response.Close() } catch { } }
        }
    }
    return [pscustomobject]@{ Ok = $false; Path = $Destination; Reason = $reason; Detail = (Get-DownloadFailureMessage -Reason $reason -Url $Url) }
}

function Test-FileChecksum {
    <# مقارنة SHA256 لملف منزَّل بقيمة منشورة #>
    param([string]$Path, [string]$ExpectedHash)
    if ([string]::IsNullOrWhiteSpace($ExpectedHash)) { return $false }
    try {
        $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
        return ($actual -eq $ExpectedHash.Trim().ToUpperInvariant())
    } catch {
        return $false
    }
}

function Get-RemoteChecksum {
    <# يقرأ سطر البصمة لملف معيّن من ملف SHA256 منشور #>
    param([string]$Url, [string]$FileName, [int]$TimeoutSec = 30)
    try {
        if ($PSVersionTable.PSVersion.Major -lt 6) {
            try { [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12 } catch { }
            $content = (Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop).Content
        } else {
            $content = (Invoke-WebRequest -Uri $Url -TimeoutSec $TimeoutSec -ErrorAction Stop).Content
        }
        foreach ($line in ($content -split "\r?\n")) {
            if ($line -match ('^([0-9A-Fa-f]{64})\s+\*?' + [regex]::Escape($FileName) + '$')) { return $Matches[1] }
        }
        return ""
    } catch {
        return ""
    }
}

function Test-InstallerSignature {
    <# توقيع Authenticode لمثبّت ويندوز — يُتخطّى خارج ويندوز #>
    param([string]$Path, [string]$PublisherLike = "")
    if ($env:OS -ne "Windows_NT") {
        return [pscustomobject]@{ Ok = $true; Status = "Skipped"; Signer = ""; Detail = "تخطّي التحقق من التوقيع (ليس ويندوز)." }
    }
    try {
        $signature = Get-AuthenticodeSignature -LiteralPath $Path -ErrorAction Stop
        $signer = ""
        if ($signature.SignerCertificate) { $signer = $signature.SignerCertificate.Subject }
        if ($signature.Status -ne "Valid") {
            return [pscustomobject]@{ Ok = $false; Status = [string]$signature.Status; Signer = $signer; Detail = ("توقيع الملف غير سليم (" + $signature.Status + ").") }
        }
        if ($PublisherLike -and $signer -notmatch $PublisherLike) {
            return [pscustomobject]@{ Ok = $false; Status = "WrongPublisher"; Signer = $signer; Detail = ("الملف موقّع لكن باسم غير متوقع: " + $signer) }
        }
        return [pscustomobject]@{ Ok = $true; Status = "Valid"; Signer = $signer; Detail = ("توقيع سليم: " + $signer) }
    } catch {
        return [pscustomobject]@{ Ok = $false; Status = "Error"; Signer = ""; Detail = ("تعذّر فحص التوقيع: " + $_.Exception.Message) }
    }
}

function Update-ProcessPathFromRegistry {
    <# يعيد قراءة PATH من الريجستري بعد التثبيت حتى تُجد python/node في هذه الجلسة #>
    if ($env:OS -ne "Windows_NT") { return }
    $parts = New-Object 'System.Collections.Generic.List[string]'
    foreach ($scope in @("Machine", "User")) {
        try {
            $value = [Environment]::GetEnvironmentVariable("Path", $scope)
            if ($value) { foreach ($item in ($value -split ';')) { if ($item) { [void]$parts.Add($item) } } }
        } catch { }
    }
    if ($env:PATH) { foreach ($item in ($env:PATH -split ';')) { if ($item) { [void]$parts.Add($item) } } }
    $seen = @{}
    $unique = @()
    foreach ($item in $parts) {
        $key = $item.TrimEnd('\').ToLowerInvariant()
        if (-not $seen.ContainsKey($key)) { $seen[$key] = $true; $unique += $item }
    }
    $env:PATH = ($unique -join ';')
}

function Add-PersistentUserPath {
    <# يضيف مجلدًا إلى PATH الخاص بالمستخدم (بلا صلاحيات مسؤول) #>
    param([string]$Directory)
    if ($env:OS -ne "Windows_NT") { return }
    if ([string]::IsNullOrWhiteSpace($Directory)) { return }
    $clean = $Directory.TrimEnd('\')
    try {
        $current = [Environment]::GetEnvironmentVariable("Path", "User")
        $items = @()
        if ($current) { $items = @($current -split ';' | Where-Object { $_ }) }
        $already = $false
        foreach ($item in $items) { if ($item.TrimEnd('\').ToLowerInvariant() -eq $clean.ToLowerInvariant()) { $already = $true } }
        if (-not $already) {
            $updated = (@($clean) + $items) -join ';'
            [Environment]::SetEnvironmentVariable("Path", $updated, "User")
            Write-ToolkitLog ("أُضيف إلى PATH: " + $clean)
        }
    } catch {
        Write-ToolkitLog ("تعذّر تحديث PATH: " + $_.Exception.Message) "WARN"
    }
    if (-not (($env:PATH -split ';') | Where-Object { $_.TrimEnd('\').ToLowerInvariant() -eq $clean.ToLowerInvariant() })) {
        $env:PATH = $clean + ';' + $env:PATH
    }
}

# ----------------------------------------------------------------------------
# تثبيت Python (تنزيل + تثبيت صامت + التحقق من pip)
# ----------------------------------------------------------------------------

function Install-PythonRuntime {
    param(
        [switch]$Force,
        [switch]$Machine,
        [switch]$WhatIf,
        [string]$InstallerPath,
        [string]$Version = "",
        [scriptblock]$OnLine,
        [int]$TimeoutSec = 1800
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    if (-not [string]::IsNullOrWhiteSpace($Version)) { $script:PythonInstallerVersion = $Version }
    $status = Get-PythonRuntimeStatus
    $decision = Get-PythonInstallDecision -DetectedVersion $status.Version -PipOk $status.PipOk -Force:$Force
    Say $decision.Reason

    if ($decision.Action -eq "Skip") {
        return [pscustomobject]@{ Ok = $true; Action = "Skip"; Version = $status.Version; Path = $status.Path; NeedsReboot = $false; Simulated = $false; Message = $decision.Reason }
    }

    if ($decision.Action -eq "RepairPip") {
        Say "إصلاح pip ..."
        if ($WhatIf) {
            return [pscustomobject]@{ Ok = $true; Action = "RepairPip"; Version = $status.Version; Path = $status.Path; NeedsReboot = $false; Simulated = $true; Message = "وضع المعاينة: كان سيُنفَّذ ensurepip لإصلاح pip." }
        }
        $repair = Invoke-Process -FilePath $status.Path -Arguments @("-m", "ensurepip", "--upgrade") -TimeoutSec 300
        if ($repair.ExitCode -ne 0) {
            return [pscustomobject]@{ Ok = $false; Action = "RepairPip"; Version = $status.Version; Path = $status.Path; NeedsReboot = $false; Simulated = $false; Message = ("تعذّر إصلاح pip: " + (($repair.Error + " " + $repair.Output).Trim()) + " — شغّل الأداة كمسؤول أو أعد تثبيت بايثون.") }
        }
        $after = Get-PythonRuntimeStatus
        return [pscustomobject]@{ Ok = $after.PipOk; Action = "RepairPip"; Version = $after.Version; Path = $after.Path; NeedsReboot = $false; Simulated = $false; Message = $(if ($after.PipOk) { "أُصلح pip." } else { "pip ما زال لا يعمل — أعد تثبيت بايثون بالزر نفسه." }) }
    }

    $arch = Get-WindowsArchitecture
    $url = New-PythonInstallerUrl -Architecture $arch
    $installAllUsers = 0
    if ($Machine) { $installAllUsers = 1 }

    if ($WhatIf) {
        $mode = "تثبيت للمستخدم الحالي (بلا صلاحيات مسؤول)"
        if ($Machine) { $mode = "تثبيت لكل المستخدمين (يحتاج صلاحيات مسؤول)" }
        Say ("وضع المعاينة: كان سيُنزَّل " + $url + " ويُثبَّت بصمت (" + $mode + ") ثم يُتحقق من pip.")
        return [pscustomobject]@{
            Ok = $true; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $true
            Message = ("وضع المعاينة: تنزيل " + $url + " ثم تثبيت صامت " + $mode + " ثم التحقق من pip.")
        }
    }

    if (-not $InstallerPath) {
        $internet = Test-InternetAccess -HostName "www.python.org"
        if (-not $internet.Ok) {
            $message = Get-DownloadFailureMessage -Reason "NoInternet" -Url $url
            Say $message
            return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $message }
        }
        $downloadDir = Join-Path (Get-ToolkitStateRoot) "downloads"
        $InstallerPath = Join-Path $downloadDir ("python-" + $script:PythonInstallerVersion + "-" + $arch + ".exe")
        $download = Invoke-DownloadFile -Url $url -Destination $InstallerPath -MinBytes 20MB -Attempts 3 -OnLine $OnLine
        if (-not $download.Ok) {
            return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $download.Detail }
        }
    }

    $signature = Test-InstallerSignature -Path $InstallerPath -PublisherLike "Python Software Foundation"
    Say $signature.Detail
    if (-not $signature.Ok) {
        $message = Get-DownloadFailureMessage -Reason "Signature" -Url $url
        Say $message
        return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = $InstallerPath; NeedsReboot = $false; Simulated = $false; Message = ($message + "`n(" + $signature.Detail + ")") }
    }

    $installLog = Join-Path (Join-Path (Get-ToolkitStateRoot) "logs") ("python-install-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
    $arguments = @(
        "/quiet",
        ("InstallAllUsers=" + $installAllUsers),
        "PrependPath=1",
        "Include_pip=1",
        "Include_launcher=1",
        "Include_test=0",
        "Include_doc=0",
        "Include_tcltk=1",
        "AssociateFiles=0",
        "Shortcuts=1",
        "/log", $installLog
    )
    Say "تثبيت بايثون بصمت ..."
    $run = Invoke-Process -FilePath $InstallerPath -Arguments $arguments -TimeoutSec $TimeoutSec
    $outcome = Get-InstallerExitResult -Kind "Python" -ExitCode $run.ExitCode
    Say $outcome.Message
    if (-not $outcome.Ok) {
        return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = $InstallerPath; NeedsReboot = $outcome.NeedsReboot; Simulated = $false; Message = $outcome.Message }
    }

    Update-ProcessPathFromRegistry
    $after = [pscustomobject]@{ Found = $false; Version = ""; Path = ""; PipOk = $false }
    for ($try = 1; $try -le 6; $try++) {
        $after = Get-PythonRuntimeStatus
        if ($after.Found -and (Test-VersionAtLeast $after.Version $script:MinimumPythonVersion)) { break }
        Start-Sleep -Seconds 2
    }
    if (-not $after.Found -or -not (Test-VersionAtLeast $after.Version $script:MinimumPythonVersion)) {
        $message = "تم التثبيت لكن لم يُعثر على python في هذه الجلسة. أغلق الأداة وافتحها مرة أخرى ثم اضغط «فحص المتطلبات»."
        if ($outcome.NeedsReboot) { $message = $outcome.Message }
        Say $message
        return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = $after.Version; Path = $after.Path; NeedsReboot = $outcome.NeedsReboot; Simulated = $false; Message = $message }
    }
    if (-not $after.PipOk) {
        Say "pip غير جاهز — إصلاحه ..."
        $null = Invoke-Process -FilePath $after.Path -Arguments @("-m", "ensurepip", "--upgrade") -TimeoutSec 300
        $after = Get-PythonRuntimeStatus
    }
    $finalMessage = ("بايثون " + $after.Version + " جاهز (pip: " + $(if ($after.PipOk) { "يعمل" } else { "لا يعمل" }) + ").")
    if ($outcome.NeedsReboot) { $finalMessage = $finalMessage + " " + $outcome.Message }
    Say $finalMessage
    return [pscustomobject]@{
        Ok = $after.PipOk; Action = "Install"; Version = $after.Version; Path = $after.Path
        NeedsReboot = $outcome.NeedsReboot; Simulated = $false; Message = $finalMessage
    }
}

# ----------------------------------------------------------------------------
# تثبيت Node.js (أرشيف محمول داخل مجلد الأداة — بلا مسؤول وبلا Windows Installer)
# ----------------------------------------------------------------------------

function Install-NodeRuntime {
    param(
        [switch]$Force,
        [switch]$WhatIf,
        [string]$ArchivePath,
        [scriptblock]$OnLine,
        [int]$TimeoutSec = 1800
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $status = Get-NodeRuntimeStatus
    $decision = Get-NodeInstallDecision -DetectedVersion $status.Version -Force:$Force
    Say $decision.Reason
    if ($decision.Action -eq "Skip") {
        return [pscustomobject]@{ Ok = $true; Action = "Skip"; Version = $status.Version; Path = $status.Root; NeedsReboot = $false; Simulated = $false; Message = $decision.Reason }
    }

    $arch = "x64"
    if ((Get-WindowsArchitecture) -eq "arm64") { $arch = "arm64" }
    $version = $script:NodeFallbackVersion
    if ($WhatIf) {
        # المعاينة لا تلمس الشبكة: تُستخدم النسخة الاحتياطية المثبَّتة في الأداة
        $previewUrl = New-NodeArchiveUrl -Version $version -Architecture $arch
        $previewRoot = Get-NodeRuntimeRoot -Version $version -Architecture $arch
        Say ("وضع المعاينة: كان سيُنزَّل " + $previewUrl + " ويُفَكّ في " + $previewRoot + " ثم يُضاف إلى PATH.")
        return [pscustomobject]@{
            Ok = $true; Action = "Install"; Version = $version; Path = $previewRoot; NeedsReboot = $false; Simulated = $true
            Message = ("وضع المعاينة: تنزيل " + $previewUrl + " وفكّه في " + $previewRoot + " وإضافته إلى PATH (بلا صلاحيات مسؤول).")
        }
    }
    $index = Get-RemoteJson -Url $script:NodeIndexUrl
    if ($index) {
        $version = Get-NodeLtsVersion -Index $index
        Say ("أحدث إصدار Node.js LTS: " + $version)
    } else {
        Say ("تعذّرت قراءة قائمة إصدارات Node — سيُستخدم الإصدار " + $version + ".")
    }
    $url = New-NodeArchiveUrl -Version $version -Architecture $arch
    $root = Get-NodeRuntimeRoot -Version $version -Architecture $arch

    if (-not $ArchivePath) {
        $internet = Test-InternetAccess -HostName "nodejs.org"
        if (-not $internet.Ok) {
            $message = Get-DownloadFailureMessage -Reason "NoInternet" -Url $url
            Say $message
            return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $message }
        }
        $downloadDir = Join-Path (Get-ToolkitStateRoot) "downloads"
        $ArchivePath = Join-Path $downloadDir ("node-" + $version + "-win-" + $arch + ".zip")
        $download = Invoke-DownloadFile -Url $url -Destination $ArchivePath -MinBytes 10MB -Attempts 3 -OnLine $OnLine
        if (-not $download.Ok) {
            return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $download.Detail }
        }
        $fileName = Split-Path -Leaf $ArchivePath
        $expected = Get-RemoteChecksum -Url ($script:NodeDownloadBase + "/" + $version + "/SHASUMS256.txt") -FileName $fileName
        if ($expected) {
            if (-not (Test-FileChecksum -Path $ArchivePath -ExpectedHash $expected)) {
                Remove-Item -LiteralPath $ArchivePath -Force -ErrorAction SilentlyContinue
                $message = Get-DownloadFailureMessage -Reason "Signature" -Url $url
                Say $message
                return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $message }
            }
            Say "تطابقت بصمة SHA256 للملف المنزَّل."
        } else {
            Say "تعذّرت قراءة البصمة المنشورة — سيُكمل التثبيت بلا تحقق checksum."
        }
    }

    Say ("فكّ أرشيف Node.js في " + $root + " ...")
    $runtime = Join-Path (Get-ToolkitStateRoot) "runtime"
    if (-not (Test-Path -LiteralPath $runtime -PathType Container)) { New-Item -ItemType Directory -Force -Path $runtime | Out-Null }
    try {
        if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue }
        Expand-Archive -LiteralPath $ArchivePath -DestinationPath $runtime -Force -ErrorAction Stop
    } catch {
        $message = ("تعذّر فك الأرشيف: " + $_.Exception.Message + " — احذف " + $ArchivePath + " وأعد المحاولة.")
        Say $message
        return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $message }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $root "npm.cmd") -PathType Leaf)) {
        $message = ("فُكّ الأرشيف لكن npm.cmd غير موجود في " + $root + " — أعد المحاولة، وإن تكرر احذف المجلد.")
        Say $message
        return [pscustomobject]@{ Ok = $false; Action = "Install"; Version = ""; Path = ""; NeedsReboot = $false; Simulated = $false; Message = $message }
    }
    Add-PersistentUserPath -Directory $root
    $after = Get-NodeRuntimeStatus
    $message = ("Node.js " + $after.Version + " جاهز في " + $after.Root + ".")
    Say $message
    return [pscustomobject]@{ Ok = $after.Found; Action = "Install"; Version = $after.Version; Path = $after.Root; NeedsReboot = $false; Simulated = $false; Message = $message }
}

# ----------------------------------------------------------------------------
# PostgreSQL: اكتشاف محلي (بلا تثبيت) وخادم آخر في الشبكة
# ----------------------------------------------------------------------------

function Get-PgConfiguredPort {
    <# منفذ PostgreSQL الفعلي: من وسائط الخدمة ثم postgresql.conf ثم 5432 #>
    param([string]$ServiceName, [string]$BinDir)
    $dataDir = ""
    if ($ServiceName -and $env:OS -eq "Windows_NT") {
        try {
            $service = Get-CimInstance -ClassName Win32_Service -Filter ("Name='" + $ServiceName + "'") -ErrorAction Stop
            if ($service.PathName -match '-D\s+"?([^"]+)"?') { $dataDir = $Matches[1].Trim('"') }
        } catch { }
    }
    if (-not $dataDir -and $BinDir) {
        $candidate = Join-Path (Split-Path -Parent $BinDir) "data"
        if (Test-Path -LiteralPath $candidate -PathType Container) { $dataDir = $candidate }
    }
    if ($dataDir) {
        $conf = Join-Path $dataDir "postgresql.conf"
        if (Test-Path -LiteralPath $conf -PathType Leaf) {
            try {
                foreach ($line in (Get-Content -LiteralPath $conf -Encoding UTF8)) {
                    if ($line -match "^\s*port\s*=\s*'?(\d+)'?") { return [int]$Matches[1] }
                }
            } catch { }
        }
    }
    return 5432
}

function Get-DatabaseTargetFromEnv {
    <# قاعدة البيانات المضبوطة حاليًا في .env: محلية أم على خادم آخر #>
    param([string]$AppRoot)
    $result = [pscustomobject]@{
        Configured = $false; HostName = ""; Port = 5432; User = ""; Database = ""; IsRemote = $false; Url = ""
    }
    $path = Get-EnvFilePath -AppRoot $AppRoot
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $result }
    $values = Read-EnvFile -Path $path
    if (-not $values.Contains("DATABASE_URL")) { return $result }
    $url = [string]$values["DATABASE_URL"]
    if ([string]::IsNullOrWhiteSpace($url)) { return $result }
    try { $parts = Get-DatabaseUrlParts -Url $url } catch { return $result }
    $hostName = [string]$parts.Host
    $isRemote = $true
    foreach ($local in @("localhost", "127.0.0.1", "::1", ".", "")) {
        if ($hostName.ToLowerInvariant() -eq $local) { $isRemote = $false }
    }
    return [pscustomobject]@{
        Configured = $true
        HostName   = $hostName
        Port       = [int]$parts.Port
        User       = [string]$parts.User
        Database   = [string]$parts.Database
        IsRemote   = $isRemote
        Url        = $url
    }
}

function Get-PostgresLocalStatus {
    <# كل ما يلزم لاستخدام PostgreSQL الموجود: الخدمة، الإصدار، المنفذ، مجلد bin #>
    param([string]$AppRoot)
    $installs = @(Get-PostgresInstalls)
    $tools = Get-PgTools
    $services = @(Get-PgService)
    $major = 0
    if ($installs.Count -gt 0) { $major = [int]$installs[0].Version }
    elseif ($tools -and $tools.Version) { $major = [int]$tools.Version }
    $running = @($services | Where-Object { $_.Status -eq "Running" })
    $serviceName = ""
    if ($running.Count -gt 0) { $serviceName = $running[0].Name }
    elseif ($services.Count -gt 0) { $serviceName = $services[0].Name }
    $binDir = ""
    if ($tools) { $binDir = $tools.BinDir }
    elseif ($installs.Count -gt 0) { $binDir = $installs[0].BinDir }
    $port = Get-PgConfiguredPort -ServiceName $serviceName -BinDir $binDir
    $names = ""
    if ($installs.Count -gt 0) { $names = (($installs | ForEach-Object { $_.Name }) -join ", ") }
    $target = Get-DatabaseTargetFromEnv -AppRoot $AppRoot
    $isRemoteTarget = ($target.Configured -and $target.IsRemote)
    $decision = Get-PostgresInstallDecision -MajorVersion $major -RemoteConfigured $isRemoteTarget -RemoteHost ($target.HostName + ":" + $target.Port)
    return [pscustomobject]@{
        Installed      = ($major -gt 0)
        Major          = $major
        BinDir         = $binDir
        InstallNames   = $names
        ServiceName    = $serviceName
        ServiceRunning = ($running.Count -gt 0)
        Port           = $port
        Target         = $target
        Decision       = $decision
        Download       = (Get-PostgresDownloadInfo)
    }
}

function Test-TcpPort {
    <# هل المنفذ مفتوح على العنوان؟ (تشخيص سريع قبل محاولة الاتصال بقاعدة البيانات) #>
    param([string]$HostName = "127.0.0.1", [int]$Port = 5432, [int]$TimeoutSec = 6)
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutSec * 1000)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        if ($client) { try { $client.Close() } catch { } }
    }
}

function Test-ErpDatabaseConnection {
    <#
      اختبار اتصال بقاعدة بيانات (محلية أو على خادم آخر) قبل حفظها.
      الطريقة: psql إن وُجد، وإلا بايثون + psycopg، وإلا فحص المنفذ فقط.
    #>
    param(
        [string]$HostName = "127.0.0.1",
        [int]$Port = 5432,
        [string]$User,
        [string]$Password,
        [string]$Database,
        [int]$TimeoutSec = 25
    )
    $result = [pscustomobject]@{
        Ok = $false; Detail = ""; ServerVersion = ""; Database = ""; Role = ""; Method = ""; TcpOk = $false
        Size = ""; Tables = 0; HasMigrations = $false
    }
    $result.TcpOk = Test-TcpPort -HostName $HostName -Port $Port
    if (-not $result.TcpOk) {
        $result.Method = "tcp"
        $result.Detail = ("لا يوجد استجابة من " + $HostName + ":" + $Port + " — تأكد أن الخادم يعمل وأن المنفذ مفتوح في جدار الحماية، وأن اسم الخادم صحيح.")
        return $result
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
    $tools = Get-PgTools
    if ($tools -and $tools.psql) {
        $envMap = @{ PGPASSWORD = $Password; PGCLIENTENCODING = "UTF8"; PGCONNECT_TIMEOUT = "10" }
        $arguments = @("-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", $HostName, "-p", [string]$Port, "-U", $User, "-d", $Database, "-A", "-t", "-f", "-")
        $run = Invoke-Process -FilePath $tools.psql -Arguments $arguments -Environment $envMap -StandardInput $sql -TimeoutSec $TimeoutSec
        $result.Method = "psql"
        if ($run.ExitCode -ne 0) {
            $result.Detail = (($run.Error + " " + $run.Output).Trim())
            return $result
        }
        try {
            $row = ($run.Output -split "\r?\n" | Where-Object { $_ } | Select-Object -First 1) | ConvertFrom-Json
            $result.Ok = $true
            $result.Database = [string]$row.database
            $result.Role = [string]$row.role
            $result.ServerVersion = [string]$row.server_version
            $result.Size = [string]$row.size
            $result.Tables = [int]$row.tables
            $result.HasMigrations = [bool]$row.migrations
            $result.Detail = ("اتصال ناجح بـ " + $HostName + ":" + $Port + " — PostgreSQL " + $result.ServerVersion)
            return $result
        } catch {
            $result.Detail = "خرج غير مفهوم من psql."
            return $result
        }
    }

    $python = Get-PythonExe
    if ($python) {
        $probePath = Join-Path (Get-ToolkitStateRoot) "db-probe.py"
        $probe = @'
import json, os, sys
try:
    import psycopg
except Exception as exc:
    print(json.dumps({"ok": False, "missing": True, "error": "psycopg: %s" % exc}, ensure_ascii=False))
    sys.exit(0)
try:
    with psycopg.connect("", connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                select current_database(), current_user, current_setting('server_version'),
                       pg_size_pretty(pg_database_size(current_database())),
                       (select count(*) from information_schema.tables
                         where table_schema = 'public' and table_type = 'BASE TABLE'),
                       to_regclass('public.django_migrations') is not null
            """)
            database, role, version, size, tables, migrations = cur.fetchone()
    print(json.dumps({"ok": True, "database": database, "role": role, "server_version": version,
                      "size": size, "tables": tables, "migrations": migrations}, ensure_ascii=False))
except Exception as exc:
    print(json.dumps({"ok": False, "missing": False, "error": str(exc)}, ensure_ascii=False))
'@
        try {
            $utf8 = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($probePath, $probe, $utf8)
        } catch { }
        $envMap = @{
            PGHOST = $HostName; PGPORT = [string]$Port; PGUSER = $User; PGPASSWORD = $Password
            PGDATABASE = $Database; PGSSLMODE = "prefer"; PYTHONIOENCODING = "utf-8"
        }
        $run = Invoke-Process -FilePath $python -Arguments @($probePath) -Environment $envMap -TimeoutSec $TimeoutSec
        $result.Method = "psycopg"
        $text = ($run.Output).Trim()
        if ($text) {
            try {
                $row = ($text -split "\r?\n" | Where-Object { $_ } | Select-Object -Last 1) | ConvertFrom-Json
                if ($row.ok) {
                    $result.Ok = $true
                    $result.Database = [string]$row.database
                    $result.Role = [string]$row.role
                    $result.ServerVersion = [string]$row.server_version
                    $result.Size = [string]$row.size
                    $result.Tables = [int]$row.tables
                    $result.HasMigrations = [bool]$row.migrations
                    $result.Detail = ("اتصال ناجح بـ " + $HostName + ":" + $Port + " — PostgreSQL " + $result.ServerVersion)
                    return $result
                }
                if ($row.missing) {
                    $result.Detail = ("الخادم يستجيب على المنفذ " + $Port + " لكن حزم بايثون غير مثبتة بعد، فلا يمكن التحقق من اسم القاعدة وكلمة السر. اضغط «تثبيت متطلبات بايثون» ثم أعد الاختبار.")
                    return $result
                }
                $result.Detail = [string]$row.error
                return $result
            } catch { }
        }
        $result.Detail = (($run.Error + " " + $run.Output).Trim())
        if (-not $result.Detail) { $result.Detail = "لم يرد فحص الاتصال بأي نتيجة." }
        return $result
    }

    $result.Method = "tcp"
    $result.Detail = ("المنفذ " + $Port + " مفتوح على " + $HostName + "، لكن لا psql ولا بايثون متاح للتحقق من اسم القاعدة وكلمة السر. ثبّت المتطلبات أولًا ثم أعد الاختبار.")
    return $result
}

function Set-ErpDatabaseTarget {
    <#
      حفظ خادم قاعدة البيانات (محلي أو في الشبكة) في .env بعد اختبار ناجح.
      لا يلمس أي مفتاح آخر، ويقصر صلاحيات الملف على مستخدم ويندوز الحالي.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$HostName,
        [int]$Port = 5432,
        [Parameter(Mandatory = $true)][string]$User,
        [Parameter(Mandatory = $true)][string]$Password,
        [Parameter(Mandatory = $true)][string]$Database,
        [string]$AppRoot,
        [switch]$WhatIf
    )
    $cleanHost = $HostName.Trim()
    if ([string]::IsNullOrWhiteSpace($cleanHost)) { throw "اسم الخادم مطلوب." }
    if ($cleanHost -match '[\s/]') { throw "اسم الخادم غير صالح — اكتب اسم الجهاز أو عنوان IP بلا مسافات." }
    if ($Port -lt 1 -or $Port -gt 65535) { throw "المنفذ غير صالح (1 إلى 65535)." }
    if (-not (Test-PgName $User)) { throw "اسم مستخدم قاعدة البيانات غير صالح: حروف إنجليزية وأرقام وشرطة سفلية، 3 أحرف على الأقل." }
    if (-not (Test-PgName $Database)) { throw "اسم قاعدة البيانات غير صالح: حروف إنجليزية وأرقام وشرطة سفلية، 3 أحرف على الأقل." }
    if ([string]::IsNullOrWhiteSpace($Password)) { throw "كلمة سر مستخدم قاعدة البيانات مطلوبة." }

    $url = New-DatabaseUrl -User $User -Password $Password -HostName $cleanHost -Port $Port -Database $Database
    $values = [ordered]@{
        POSTGRES_HOST     = $cleanHost
        POSTGRES_PORT     = [string]$Port
        POSTGRES_USER     = $User
        POSTGRES_PASSWORD = $Password
        POSTGRES_DB       = $Database
        DATABASE_URL      = $url
    }
    if ($WhatIf) {
        return [pscustomobject]@{ Ok = $true; Simulated = $true; HostName = $cleanHost; Port = $Port; Database = $Database; User = $User; Message = ("وضع المعاينة: كان سيُحفظ في .env الاتصال بـ " + $cleanHost + ":" + $Port + "/" + $Database + " بلا أي كتابة فعلية.") }
    }
    $path = Get-EnvFilePath -AppRoot $AppRoot
    Set-EnvValues -Path $path -Values $values
    Set-PgEndpoint -HostName $cleanHost -Port $Port
    Write-ToolkitLog ("ضُبطت قاعدة البيانات على " + $cleanHost + ":" + $Port + "/" + $Database)
    return [pscustomobject]@{
        Ok = $true; Simulated = $false; HostName = $cleanHost; Port = $Port; Database = $Database; User = $User
        Message = ("حُفظ الاتصال بقاعدة " + $Database + " على " + $cleanHost + ":" + $Port + " في .env. أعد تشغيل البرنامج ليأخذ التغيير.")
    }
}

# ----------------------------------------------------------------------------
# التنسيق والعرض
# ----------------------------------------------------------------------------

function Format-InstallResultLine {
    <# سطر عربي واحد لنتيجة أي تثبيت — يُستخدم في الواجهة والطرفية #>
    param([string]$Name, $Result)
    if (-not $Result) { return ($Name + ": لا نتيجة.") }
    $mark = "[×]"
    if ($Result.Ok) { $mark = "[✔]" }
    $text = ($mark + " " + $Name + ": " + $Result.Message)
    if ($Result.Simulated) { $text = $text + " (معاينة)" }
    return $text
}

function Get-PostgresGuidanceText {
    <# نص عربي واحد يشرح حالة PostgreSQL والخطوة التالية #>
    param($Status)
    if (-not $Status) { return "تعذّر فحص PostgreSQL." }
    if ($Status.Decision.Action -eq "Remote") {
        return ("PostgreSQL: البرنامج مضبوط على خادم آخر (" + $Status.Target.HostName + ":" + $Status.Target.Port + "/" + $Status.Target.Database + ") — لا تثبيت على هذا الجهاز.")
    }
    if ($Status.Decision.Action -eq "Use") {
        $serviceText = "الخدمة متوقفة"
        if ($Status.ServiceRunning) { $serviceText = "الخدمة تعمل: " + $Status.ServiceName }
        return ("PostgreSQL " + $Status.Major + " موجود — " + $serviceText + " — المنفذ " + $Status.Port + " — " + $Status.BinDir)
    }
    $lines = @()
    $lines += $Status.Decision.Reason
    $lines += ("تنزيل مباشر (Windows x64): " + $Status.Download.DirectUrl)
    $lines += ("صفحة كل الإصدارات: " + $Status.Download.PageUrl)
    $lines += ("البصمة للتحقق: " + $Status.Download.ChecksumUrl)
    return ($lines -join "`n")
}

function Install-ErpPrerequisites {
    <#
      تثبيت ما يمكن تثبيته تلقائيًا: Python ثم Node.js (إن كانت الواجهة تحتاج بناء).
      PostgreSQL لا يُثبَّت — يُكتشف فقط ويُعاد نص إرشاده.
    #>
    param(
        [switch]$Force,
        [switch]$SkipNode,
        [switch]$WhatIf,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $results = @()
    $appRoot = $null
    try { $appRoot = Get-AppRoot } catch { }

    $python = Install-PythonRuntime -Force:$Force -WhatIf:$WhatIf -OnLine $OnLine
    $results += [pscustomobject]@{ Name = "Python"; Result = $python }

    $needNode = -not $SkipNode
    if ($needNode -and $appRoot -and (Test-FrontendBuilt -AppRoot $appRoot)) {
        $nodeStatus = Get-NodeRuntimeStatus
        if ($nodeStatus.Found) { $needNode = $false }
    }
    if ($needNode) {
        $node = Install-NodeRuntime -Force:$Force -WhatIf:$WhatIf -OnLine $OnLine
        $results += [pscustomobject]@{ Name = "Node.js"; Result = $node }
    } else {
        Say "الواجهة مبنية وNode.js موجود أو غير مطلوب — لا حاجة لتثبيته."
    }

    $postgres = Get-PostgresLocalStatus -AppRoot $appRoot
    Say (Get-PostgresGuidanceText -Status $postgres)
    return [pscustomobject]@{ Items = $results; Postgres = $postgres }
}


function Get-DjangoImportStatus {
    <# هل Django يُستورد فعليًا داخل بايثون البرنامج؟ استيراد حقيقي لا مجرد وجود بايثون. #>
    param([string]$AppRoot)
    $python = $null
    try { $python = Get-PythonExe -AppRoot $AppRoot } catch { }
    if (-not $python) {
        return [pscustomobject]@{ Ok = $false; Version = ""; Message = "بايثون غير موجود — اضغط «إعداد كامل بضغطة واحدة»." }
    }
    $probe = Invoke-Process -FilePath $python -Arguments @("-c", "import django; print(django.get_version())") -WorkingDirectory $AppRoot -TimeoutSec 120
    if ($probe.ExitCode -eq 0) {
        $version = ($probe.Output | Out-String).Trim()
        return [pscustomobject]@{ Ok = $true; Version = $version; Message = ("Django " + $version + " يُستورد بنجاح.") }
    }
    $text = ((($probe.Error | Out-String) + " " + ($probe.Output | Out-String))).Trim()
    if ($text.Length -gt 240) { $text = $text.Substring(0, 240) }
    if (-not $text) { $text = "لا رسالة من بايثون." }
    return [pscustomobject]@{ Ok = $false; Version = ""; Message = ("Django لا يُستورد: " + $text) }
}

function Get-NodeVersionProblem {
    <#
      رسالة واضحة عن سبب عدم صلاحية Node.js لبناء الواجهة، أو $null لو صالح.
      الغرض: التوقف برسالة دقيقة قبل المحاولة، بدل «فشل بناء الواجهة» العامة.
    #>
    param($Status, [string]$Minimum = "")
    if ([string]::IsNullOrWhiteSpace($Minimum)) { $Minimum = $script:MinimumNodeVersion }
    if (-not $Status) { $Status = Get-NodeRuntimeStatus }
    if (-not $Status.Found) {
        return ("Node.js غير مثبت — بناء الواجهة يحتاج Node " + $Minimum + " أو أحدث.")
    }
    if (-not (Test-VersionAtLeast $Status.Version $Minimum)) {
        $have = if ([string]::IsNullOrWhiteSpace([string]$Status.Version)) { "غير معروف" } else { ([string]$Status.Version).Trim() }
        return ("Node قديم (" + $have + ") — بناء الواجهة يحتاج Node " + $Minimum + " أو أحدث (من frontend\package.json).")
    }
    return $null
}

function Install-ErpFullSetup {
    <#
      إعداد كامل بضغطة واحدة: بايثون، ثم مكتبات requirements.txt، ثم الواجهة المبنية،
      ثم تحقق نهائي حقيقي باستيراد Django. ينتهي بحالة واحدة واضحة: Ok=True ورسالة
      «جاهز»، أو Ok=False وسطر واحد يقول المطلوب. لا يسأل أي سؤال ولا يترك المستخدم
      يبحث عن زر آخر.
    #>
    param([switch]$Force, [switch]$WhatIf, [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $items = @()
    $appRoot = $null
    try { $appRoot = Get-AppRoot } catch { }

    # 1) بايثون
    Say "الخطوة 1 من 4: بايثون ..."
    $python = Install-PythonRuntime -Force:$Force -WhatIf:$WhatIf -OnLine $OnLine
    $items += [pscustomobject]@{ Name = "Python"; Result = $python }
    if (-not $python.Ok) {
        return [pscustomobject]@{
            Ok = $false
            Items = $items
            Postgres = $null
            Message = ("توقف عند بايثون — " + $python.Message + " أعد المحاولة، وإن تكرر نزّل Python " + $script:PythonInstallerVersion + " يدويًا من " + $script:DownloadLinks.Python)
        }
    }

    # 2) مكتبات requirements.txt — هذا ما كان ناقصًا فظهر «Django غير موجود»
    Say "الخطوة 2 من 4: مكتبات بايثون (requirements.txt) ..."
    if ($WhatIf) {
        Say "وضع المعاينة: كان سيُنفَّذ pip install -r requirements.txt."
        $requirements = [pscustomobject]@{ Ok = $true; Message = "معاينة: تثبيت المكتبات." }
    } else {
        try {
            Install-ErpPythonRequirements -OnLine $OnLine
            $requirements = [pscustomobject]@{ Ok = $true; Message = "حزم requirements.txt مثبتة." }
        } catch {
            $requirements = [pscustomobject]@{ Ok = $false; Message = $_.Exception.Message }
        }
    }
    $items += [pscustomobject]@{ Name = "مكتبات بايثون"; Result = $requirements }
    if (-not $requirements.Ok) {
        return [pscustomobject]@{
            Ok = $false
            Items = $items
            Postgres = $null
            Message = ("توقف عند مكتبات بايثون — " + $requirements.Message + " تأكد من الإنترنت ثم أعد المحاولة.")
        }
    }

    # 3) الواجهة المبنية (Node.js يُثبَّت تلقائيًا إن كان البناء لازمًا)
    Say "الخطوة 3 من 4: الواجهة المبنية ..."
    if ($appRoot -and (Test-FrontendBuilt -AppRoot $appRoot)) {
        # الواجهة جاهزة: لا Node ولا npm ولا بناء. هذا المسار مقصود لأجهزة بلا Node أصلًا.
        Say "الواجهة موجودة — تخطي البناء."
        $frontend = [pscustomobject]@{ Ok = $true; Message = "الواجهة موجودة — تخطي البناء." }
    } elseif ($WhatIf) {
        $frontend = [pscustomobject]@{ Ok = $true; Message = "معاينة: بناء الواجهة." }
    } else {
        try {
            $nodeStatus = Get-NodeRuntimeStatus
            $nodeProblem = Get-NodeVersionProblem -Status $nodeStatus
            if ($nodeProblem -and $nodeStatus.Found) {
                # Node موجود لكنه قديم: نقول السبب بالظبط ونتوقف، ولا نحاول بناء يفشل برسالة عامة.
                throw ($nodeProblem + " حدّثه من زر «تثبيت Node.js تلقائيًا»، أو ضع مجلد frontend\dist جاهزًا وتخطَّ البناء كله.")
            }
            if ($nodeProblem) {
                Say "Node.js مطلوب لبناء الواجهة — تثبيت تلقائي ..."
                $node = Install-NodeRuntime -Force:$Force -OnLine $OnLine
                if (-not $node.Ok) { throw ($nodeProblem + " " + $node.Message) }
                $nodeProblem = Get-NodeVersionProblem -Status (Get-NodeRuntimeStatus)
                if ($nodeProblem) { throw $nodeProblem }
            }
            Build-ErpFrontend -OnLine $OnLine
            $frontend = [pscustomobject]@{ Ok = $true; Message = "الواجهة بُنيت." }
        } catch {
            $frontend = [pscustomobject]@{ Ok = $false; Message = $_.Exception.Message }
        }
    }
    $items += [pscustomobject]@{ Name = "الواجهة المبنية"; Result = $frontend }
    if (-not $frontend.Ok) {
        return [pscustomobject]@{
            Ok = $false
            Items = $items
            Postgres = $null
            Message = ("توقف عند الواجهة — " + $frontend.Message + " أعد المحاولة، وإن تكرر نزّل Node.js LTS من " + $script:DownloadLinks.Node)
        }
    }

    # 4) تحقق نهائي حقيقي: استيراد Django داخل بايثون البرنامج
    Say "الخطوة 4 من 4: تحقق نهائي (استيراد Django) ..."
    $django = Get-DjangoImportStatus -AppRoot $appRoot
    $items += [pscustomobject]@{ Name = "استيراد Django"; Result = [pscustomobject]@{ Ok = $django.Ok; Message = $django.Message } }
    if (-not $django.Ok) {
        return [pscustomobject]@{ Ok = $false; Items = $items; Postgres = $null; Message = ("التحقق فشل — " + $django.Message + " أعد المحاولة، وإن تكرر ابعت نص الخطأ ده للمورّد.") }
    }

    $postgres = $null
    try { $postgres = Get-PostgresLocalStatus -AppRoot $appRoot } catch { }
    Say (Get-PostgresGuidanceText -Status $postgres)
    return [pscustomobject]@{
        Ok = $true
        Items = $items
        Postgres = $postgres
        Message = ("جاهز — " + $django.Message + " والواجهة مبنية. الخطوة التالية: «الإعداد الأول» لضبط قاعدة البيانات.")
    }
}
