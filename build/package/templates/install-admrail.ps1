#requires -Version 5.1
<#
  تثبيت Admrail ERP v3 — بلا أسئلة.

  الفكرة:
    * لا يسأل أي سؤال. كل ما يحتاجه من install-answer.ini أو من معاملات سطر الأوامر.
    * لا يلمس .env موجودًا أبدًا. التشغيل الثاني لا يغيّر شيئًا (idempotent).
    * لو .env غير موجود: يكتبه مرة واحدة بمفاتيح ثابتة (SECRET_KEY، FIELD_ENCRYPTION_KEY،
      BACKUP_ENCRYPTION_KEY) — ولو انقطعت العملية بعد الكتابة، التشغيل التالي يستخدم نفس
      الملف ولا يولّد مفاتيح جديدة، فلا تفقد الحقول المشفّرة ولا النسخ القديمة.

  الاستخدام:
    powershell -NoProfile -ExecutionPolicy Bypass -File install-admrail.ps1
    powershell ... -File install-admrail.ps1 -DatabaseUrl "postgresql://erp:pass@127.0.0.1:5432/erp_v3" -AdminPassword "..."

  الخرج: رسالة عربية واحدة في كل خطوة، وكود خروج 0 عند النجاح.
#>
param(
    [string]$AppRoot = "",
    [string]$DatabaseUrl = "",
    [string]$AdminUsername = "",
    [string]$AdminPassword = "",
    [string]$AdminEmail = "owner@localhost",
    [int]$Port = 8000,
    # بيانات الشركة التي تُنشأ مع حساب مديرها (مرة واحدة، على جهاز فاضي)
    [string]$CompanyName = "",
    [string]$Activities = "",
    [string]$CurrencyCode = "",
    [string]$Country = "",
    [string]$LicenseKeyFile = "",
    # حساب دعم عام اختياري بكلمة سر مولّدة منفصلة. افتراضيًا مقفول:
    # الحساب الافتراضي هو مدير شركة، والحدود تُفرض عليه.
    [switch]$SupportAccount,
    [string]$SupportUsername = "support",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

# ترميز الطرفية: كل رسائل التثبيت عربية. بدون ضبط Console.OutputEncoding يكتب
# .NET بترميز صفحة الترميز وقت الإقلاع فتظهر الرسائل مبعوجة عند العميل.
try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch { }

# حزمة عميل: البوابة واجبة دائمًا مهما كان في .env. هذا الملف يعمل على جهاز
# العميل، و.env ملكه، فلا يجوز أن يفتح التطبيق بلا ترخيص بتعديل سطر فيه.
$env:ERP_CLIENT_PACKAGE = "1"

function Say([string]$Text) { Write-Host $Text }

# كل استدعاء لبايثون يمرّ من هنا: 2>&1 مع ErrorActionPreference=Stop بيحوّل أي
# سطر على stderr (ترايسيبك، تحذير) إلى خطأ بيكسر السكربت قبل ما نطبع السبب.
# بنخفّض التفضيل حول الاستدعاء ونرجّعه بعده، ونرجّع الخرج وكود الخروج مع بعض.
function Invoke-Python([string]$Exe, [string[]]$Arguments, [string]$StandardInput = "") {
    $previous = $ErrorActionPreference
    $previousEncoding = $OutputEncoding
    # أنابيب Windows PowerShell 5.1 بتستخدم $OutputEncoding: لو ASCII الكلمة غير
    # الإنجليزية بتوصل "?"، ولو Unicode بتوصل بNUL بين الحروف. التثبيت هنا مرة
    # واحدة يغطّي أي نداء جديد بدل ما يتنسى عند النداء الجاي.
    $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $ErrorActionPreference = "Continue"
    try {
        if ($StandardInput) {
            $output = ($StandardInput | & $Exe @Arguments 2>&1 | Out-String)
        } else {
            $output = (& $Exe @Arguments 2>&1 | Out-String)
        }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
        $OutputEncoding = $previousEncoding
    }
    return [pscustomobject]@{ Output = $output; Code = $code }
}
function Fail([string]$Text) {
    Write-Host ""
    Write-Host ("توقف التثبيت: " + $Text) -ForegroundColor Red
    exit 1
}


function ConvertTo-AnswerValue {
    <# قيمة إجابة نظيفة: بلا BOM، بلا مسافات طرفية، وبلا تنصيص حوالين القيمة.
       المسافة داخل النص بتفضل زي ما هي — كلمة سر فيها مسافة نصّية ما تتقصّش. #>
    param([string]$Value)
    $clean = ([string]$Value).TrimStart([char]0xFEFF).Trim()
    while ($clean.Length -ge 2) {
        $first = $clean.Substring(0, 1)
        $last = $clean.Substring($clean.Length - 1, 1)
        if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
            # BOM جوه التنصيص بيفضل بعد الفك، فبيتنضّف تاني هنا.
            $clean = $clean.Substring(1, $clean.Length - 2).TrimStart([char]0xFEFF).Trim()
        } else {
            break
        }
    }
    return $clean
}

function Get-PasswordFingerprint {
    <# بصمة تشخيصية بأعلام لا بأحرف: الطول + هل فيها BOM/CR/LF/NUL/تنصيص/مسافة
       طرفية. مفيها أي جزء من الكلمة، وبتتعرض على الشاشة في وضع التشخيص فقط —
       ما تتكتبش في لوج بيتسيب على جهاز العميل. #>
    param([string]$Value)
    $text = [string]$Value
    if ($text.Length -eq 0) { return "طول 0 · فاضية" }
    $flags = @()
    if ($text.IndexOf([char]0xFEFF) -ge 0) { $flags += "BOM" }
    if ($text.IndexOf([char]0x000D) -ge 0) { $flags += "CR" }
    if ($text.IndexOf([char]0x000A) -ge 0) { $flags += "LF" }
    if ($text.IndexOf([char]0x0000) -ge 0) { $flags += "NUL" }
    if ($text.IndexOf('"') -ge 0 -or $text.IndexOf("'") -ge 0) { $flags += "تنصيص" }
    if ($text -ne $text.Trim()) { $flags += "مسافة طرفية" }
    if ($flags.Count -eq 0) { $flags += "عادي" }
    return ("طول " + $text.Length + " · " + ($flags -join " "))
}

function Get-PortOwner([int]$PortNumber) {
    <# اسم البرنامج الذي يحتل المنفذ، أو "" لو حر. "System" تعني IIS/HTTP.sys. #>
    $conn = $null
    try { $conn = Get-NetTCPConnection -LocalPort $PortNumber -State Listen -ErrorAction Stop | Select-Object -First 1 } catch { }
    if (-not $conn) { return "" }
    $proc = $null
    try { $proc = Get-Process -Id $conn.OwningProcess -ErrorAction Stop } catch { }
    if (-not $proc) { return ("PID " + $conn.OwningProcess) }
    return [string]$proc.ProcessName
}

function Test-TcpPort([string]$Computer, [int]$PortNumber) {
    <# هل المنفذ مفتوح ويستجيب؟ مهلة قصيرة، بلا Test-NetConnection البطيء. #>
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $task = $client.ConnectAsync($Computer, $PortNumber)
        if (-not $task.Wait(2500)) { return $false }
        return [bool]$client.Connected
    } catch {
        return $false
    } finally {
        if ($client) { try { $client.Close() } catch { } }
    }
}

function Get-DatabaseEndpoint([string]$Url) {
    <# يستخرج المضيف والمنفذ من DATABASE_URL. يرجع $null لو الصيغة غير معروفة. #>
    if ([string]::IsNullOrWhiteSpace($Url)) { return $null }
    $m = [regex]::Match($Url, '^postgres(?:ql)?://[^/]*@(?<host>[^:/?]+)(?::(?<port>\d+))?/')
    if (-not $m.Success) { return $null }
    $port = 5432
    if ($m.Groups["port"].Success) { $port = [int]$m.Groups["port"].Value }
    return @{ Host = $m.Groups["host"].Value; Port = $port }
}

function Protect-SecretFile([string]$Path) {
    <#
      يمنع قراءة ملف الأسرار إلا لصاحب الجهاز والنظام والمديرين — نفس ما تفعله
      أدوات المالك. .env فيه SECRET_KEY ومفاتيح التشفير والنسخ وكلمة سر القاعدة.
    #>
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return }
    $icacls = Join-Path $env:SystemRoot "System32\icacls.exe"
    if (-not (Test-Path -LiteralPath $icacls)) { return }
    $account = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $icaclsArgs = @($Path, "/inheritance:r", "/grant:r", "SYSTEM:(F)", "Administrators:(F)", ($account + ":(F)"))
    try {
        $output = & $icacls @icaclsArgs 2>&1
        if ($LASTEXITCODE -ne 0) {
            Say ("تنبيه: لم أستطع تقييد صلاحيات " + (Split-Path -Leaf $Path) + " — شغّل المثبّت كمسؤول.") -ForegroundColor Yellow
        } else {
            Say ("قُيّدت صلاحيات الملف السري: " + (Split-Path -Leaf $Path))
        }
    } catch {
        Say ("تنبيه: تعذّر تقييد صلاحيات " + (Split-Path -Leaf $Path)) -ForegroundColor Yellow
    }
}

function Test-AdminPassword([string]$Password) {
    <#
      نفس قواعد شاشة الويب (الأمر check_password في الخلفية). لا يمنع التثبيت لو
      تعذّر الفحص نفسه (نسخة قديمة بلا الأمر) — يمنعه فقط عند رفض صريح.
    #>
    if ([string]::IsNullOrWhiteSpace($Password)) { return }
    $output = ""
    try {
        if ($script:AppExe) {
            $output = ($Password | & $script:AppExe "check_password" 2>&1 | Out-String)
        } elseif ($script:Python) {
            # نفس مسار المطوّر: Python + manage.py، بلا مسار مكتوب مرتين.
            $checkArgs = @($script:RunnerArgs + @("check_password"))
            $output = ($Password | & $script:Python @checkArgs 2>&1 | Out-String)
        } else {
            return
        }
    } catch {
        Say "تنبيه: تعذّر فحص قوة كلمة سر المدير — سأكمل." -ForegroundColor Yellow
        return
    }
    if ($LASTEXITCODE -eq 0) { return }
    $text = ("$output").Trim()
    if ($text -match "Unknown command|unknown command|not a valid") {
        Say "تنبيه: نسخة الخلفية لا تدعم فحص كلمة السر — سأكمل بلا فحص." -ForegroundColor Yellow
        return
    }
    Fail ("كلمة سر المدير مرفوضة: " + $text + " — ضع كلمة سر أقوى في install-answer.ini ثم أعد التثبيت.")
}

function Test-Preflight([int]$AppPort, [string]$DatabaseUrl, [switch]$AllowBusyPort) {
    <#
      فحص مبكر قبل أي تغيير على الجهاز: المنفذ المطلوب وقاعدة البيانات.
      فشل التثبيت هنا برسالة تشرح السبب أرخص من تثبيت ينتهي ببرنامج لا يفتح.
    #>
    # (أ) منفذ البرنامج
    $owner = Get-PortOwner $AppPort
    if ($owner -and $AllowBusyPort) {
        # إعادة تثبيت فوق نسخة مثبّتة تعمل الآن: المنفذ مشغول بالبرنامج نفسه.
        Say ("تنبيه: المنفذ " + $AppPort + " مشغول الآن بواسطة " + $owner + " — طبيعي لو البرنامج شغال. سأكمل التثبيت.")
        $owner = ""
    }
    if ($owner -eq "System") {
        Fail ("المنفذ " + $AppPort + " محتجز بواسطة النظام — عادة IIS أو خدمة HTTP.sys (مواقع ويندوز). " +
              "أوقف الموقع الذي يستخدم هذا المنفذ من IIS Manager، أو غيّر Port في install-answer.ini إلى 8080 ثم أعد التثبيت.")
    }
    if ($owner) {
        Fail ("المنفذ " + $AppPort + " مستخدم بالفعل بواسطة " + $owner + ". " +
              "أغلق هذا البرنامج، أو غيّر Port في install-answer.ini إلى منفذ آخر (مثل 8080) ثم أعد التثبيت.")
    }

    # (ب) قاعدة البيانات
    $endpoint = Get-DatabaseEndpoint $DatabaseUrl
    if (-not $endpoint) {
        Say ("تنبيه: لم أفهم صيغة DATABASE_URL — تخطّيت فحص اتصال قاعدة البيانات. الصيغة: postgresql://user:pass@host:port/db")
        return
    }
    if (-not (Test-TcpPort $endpoint.Host $endpoint.Port)) {
        Fail ("قاعدة البيانات لا تستجيب على " + $endpoint.Host + ":" + $endpoint.Port + ". " +
              "تأكد أن خدمة PostgreSQL تعمل (Services ← postgresql-x64-17)، وأن المنفذ في DATABASE_URL صحيح، وأن جدار الحماية لا يحجبه.")
    }
    Say ("فحص مسبق سليم: المنفذ " + $AppPort + " حر، وقاعدة البيانات تستجيب على " + $endpoint.Host + ":" + $endpoint.Port)
}

if ([string]::IsNullOrWhiteSpace($AppRoot)) {
    if ($PSScriptRoot) { $AppRoot = $PSScriptRoot } else { $AppRoot = (Get-Location).Path }
}
if (-not (Test-Path -LiteralPath (Join-Path $AppRoot "backend") -PathType Container)) {
    Fail ("مجلد البرنامج غير صحيح — لازم يكون فيه مجلد backend. المسار: " + $AppRoot)
}
Push-Location $AppRoot
try {
    # ---------- 1) الإجابات: المعاملات أولًا، ثم install-answer.ini، ثم متغيرات البيئة ----------
    $answers = @{}
    $iniPath = Join-Path $AppRoot "install-answer.ini"
    if (Test-Path -LiteralPath $iniPath -PathType Leaf) {
        # ReadAllText + شيل BOM صريح: أي محرر بيكتب الملف بـBOM بيسيب أول قيمة
        # (وغالبًا كلمة السر) مختلفة بحرف مخفي عن اللي العميل كتبه.
        $iniText = [System.IO.File]::ReadAllText($iniPath)
        $iniText = $iniText.TrimStart([char]0xFEFF)
        foreach ($line in ($iniText -split "\r?\n")) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
                $answers[$Matches[1]] = (ConvertTo-AnswerValue $Matches[2])
            }
        }
    }
    if ([string]::IsNullOrWhiteSpace($DatabaseUrl) -and $answers.ContainsKey("DatabaseUrl")) { $DatabaseUrl = $answers["DatabaseUrl"] }
    if ([string]::IsNullOrWhiteSpace($DatabaseUrl) -and $env:ADMRAIL_DATABASE_URL) { $DatabaseUrl = $env:ADMRAIL_DATABASE_URL }
    if ([string]::IsNullOrWhiteSpace($AdminUsername) -and $answers.ContainsKey("AdminUsername")) { $AdminUsername = $answers["AdminUsername"] }
    if ([string]::IsNullOrWhiteSpace($AdminUsername)) { $AdminUsername = "owner" }
    if ([string]::IsNullOrWhiteSpace($AdminPassword) -and $answers.ContainsKey("AdminPassword")) { $AdminPassword = $answers["AdminPassword"] }
    if ($answers.ContainsKey("Port") -and [int]$answers["Port"] -gt 0) { $Port = [int]$answers["Port"] }
    if ([string]::IsNullOrWhiteSpace($CompanyName) -and $answers.ContainsKey("CompanyName")) { $CompanyName = $answers["CompanyName"] }
    if ([string]::IsNullOrWhiteSpace($LicenseKeyFile) -and $answers.ContainsKey("LicenseKeyFile")) { $LicenseKeyFile = $answers["LicenseKeyFile"] }
    if ($LicenseKeyFile -and -not [System.IO.Path]::IsPathRooted($LicenseKeyFile)) {
        $LicenseKeyFile = Join-Path $AppRoot $LicenseKeyFile
    }
    if ([string]::IsNullOrWhiteSpace($Activities) -and $answers.ContainsKey("Activities")) { $Activities = $answers["Activities"] }
    if ([string]::IsNullOrWhiteSpace($CurrencyCode) -and $answers.ContainsKey("CurrencyCode")) { $CurrencyCode = $answers["CurrencyCode"] }
    if ([string]::IsNullOrWhiteSpace($Country) -and $answers.ContainsKey("Country")) { $Country = $answers["Country"] }
    # اعتماد المنشئ لمستنده: التثبيت بينشئ **مستخدم واحد** (مدير الشركة)، فمنع
    # الاعتماد الذاتي كان بيوقف أول فاتورة بيع عند عميل بشخص واحد. الافتراضي هنا
    # «مسموح»، والمالك يقدر يمنعه من إعدادات الشركة بعد إنشاء مستخدم ثانٍ.
    $allowSelfApproval = $true
    if ($answers.ContainsKey("AllowSelfApproval")) {
        $allowSelfApproval = ((ConvertTo-AnswerValue $answers["AllowSelfApproval"]).ToLower() -notin @("false", "0", "no", "off", "لا"))
    }
    # كل قيمة (من المعامل أو من الملف) بتتنضّف بنفس القاعدة: BOM، مسافات طرفية،
    # وتنصيص حوالين القيمة. كلمة السر بتتنضّف هنا كمان — المعامل ممكن يوصل
    # محاطًا بتنصيص من ملف إجابات قديم.
    $DatabaseUrl = ConvertTo-AnswerValue $DatabaseUrl
    $AdminUsername = ConvertTo-AnswerValue $AdminUsername
    # البصمة الخام قبل التنضيف: هي اللي بتكشف BOM/تنصيص/سطر زيادة. بصمة بعد
    # التنضيف لوحدها بتشيل الأثر اللي بندوّر عليه أصلًا.
    $AdminPasswordRaw = [string]$AdminPassword
    $AdminPassword = ConvertTo-AnswerValue $AdminPassword
    # المقارنة Ordinal إجبارية — لا تبسّطها إلى -ne. مقارنة PowerShell الثقافية
    # بتعتبر U+FEFF حرفًا مُهمَلًا، فـ"X" -ne "\uFEFFX" بترجع False، وحالة الـBOM
    # بالظبط هي اللي بنطاردها من أول الليل: كانت هتعدّي بصمت.
    $passwordDiffers = -not [string]::Equals($AdminPasswordRaw, $AdminPassword, [System.StringComparison]::Ordinal)
    # البصمة على الشاشة فقط وفي وضع التشخيص، ومش بتتكتب في أي لوج بيتسيب على
    # جهاز العميل: العميل اللي يفتح اللوج ويلاقي كلام عن كلمة سره بيتخض ويبعته.
    # بنشغّلها في فحص CI بـERP_INSTALL_DIAGNOSTICS=1.
    if ($env:ERP_INSTALL_DIAGNOSTICS -eq "1") {
        Say ("كلمة السر — قبل التنضيف: " + (Get-PasswordFingerprint $AdminPasswordRaw))
        Say ("كلمة السر — بعد التنضيف: " + (Get-PasswordFingerprint $AdminPassword))
        if ($passwordDiffers) { Say "تنبيه: التنضيف غيّر كلمة السر — راجع الأعلام فوق." }
        # بصمة SHA-256 مختصرة (١٦ حرفًا) للكلمة اللي في المتغيّر. بتتقارن مع
        # البصمة اللي بايثون بيطبعها للكلمة اللي وصلته على stdin: لو اختلفوا،
        # الأنبوب هو اللي بيغيّر الكلمة مش الإعداد. تشخيص فقط، ومش سر عملي.
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($AdminPassword)
            $hash = ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join ""
            Say ("بصمة الكلمة في المتغيّر: " + $hash.Substring(0, 16))
        } finally { $sha.Dispose() }
    } elseif ($passwordDiffers) {
        # بلا أعلام ولا طول: العميل لازم يعرف إن كلمة السر اتغيّرت، وبس.
        Say "تنبيه: تنظيف الإجابة غيّر كلمة السر اللي كتبتها — راجع كلمة السر قبل ما تكمل."
    }
    $AdminEmail = ConvertTo-AnswerValue $AdminEmail
    $CompanyName = ConvertTo-AnswerValue $CompanyName
    $Activities = ConvertTo-AnswerValue $Activities
    $CurrencyCode = ConvertTo-AnswerValue $CurrencyCode
    $Country = ConvertTo-AnswerValue $Country

    $envPath = Join-Path $AppRoot ".env"
    $envExists = Test-Path -LiteralPath $envPath -PathType Leaf

    # قيم المثال كما هي = الحزمة تُثبَّت بكلمة سر معروفة للجميع.
    if ($DatabaseUrl -match "CHANGE_ME") {
        Fail "DATABASE_URL فيه CHANGE_ME كما في المثال — ضع كلمة سر قاعدة البيانات الحقيقية في install-answer.ini."
    }
    if ($AdminPassword -match "CHANGE_ME") {
        Fail "AdminPassword فيه CHANGE_ME كما في المثال — ضع كلمة سر مدير حقيقية في install-answer.ini."
    }

    # ---------- 1ب) فحص الشبكة والمنافذ قبل أي تغيير ----------
    # تعارض المنفذ وقاعدة بيانات لا تعمل هما أكثر سببين لتثبيت ينتهي ببرنامج
    # لا يفتح. نكتشفهما هنا، برسالة تقول من يحتل المنفذ وكيف يُحل.
    Test-Preflight -AppPort $Port -DatabaseUrl $DatabaseUrl -AllowBusyPort:$envExists

    # ---------- 2) مشغّل أوامر البرنامج ----------
    # جهاز العميل عنده ويندوز وبس: بلا Python ولا backend\manage.py (كل ملفات
    # .py محظورة في الحزمة). كل أمر — migrate، backup_now، create_company_admin،
    # check_password — بيمشي على backend\erp-backend.exe، وهو نفس كود Django
    # المترجم. طلب Python هنا كان بيوقف التثبيت النظيف في أول خطوة، وحتى لو
    # اتنصب Python كان بيفشل عند manage.py الغائب.
    # Python + manage.py بديل لشجرة تطوير بلا exe، ومش شرط للتثبيت.
    $script:AppExe = Join-Path $AppRoot "backend\erp-backend.exe"
    if (-not (Test-Path -LiteralPath $script:AppExe -PathType Leaf)) { $script:AppExe = Join-Path $AppRoot "backend\erp-backend" }
    if (-not (Test-Path -LiteralPath $script:AppExe -PathType Leaf)) { $script:AppExe = $null }
    $script:Python = $null
    $runnerArgs = @()
    if (-not $script:AppExe) {
        foreach ($name in @("python.exe", "python", "python3")) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($cmd -and $cmd.Source) { $script:Python = $cmd.Source; break }
        }
        $manageFallback = Join-Path $AppRoot "backend\manage.py"
        if (-not $script:Python -or -not (Test-Path -LiteralPath $manageFallback -PathType Leaf)) {
            Fail ("مفيش erp-backend.exe في مجلد backend، ولا Python + backend\manage.py. " +
                  "الحزمة ناقصة أو منسوخة ناقصة — انسخ مجلد البرنامج كامل تاني، والمترجم erp-backend.exe لازم يكون جوه مجلد backend.")
        }
        $runnerArgs = @($manageFallback)
        Say "تنبيه: مفيش erp-backend.exe — سأستخدم Python على شجرة تطوير."
    }
    # كل نداء أمر بيتجمّع من (البرنامج + بادئته): exe بلا بادئة، أو python + manage.py.
    $runnerExe = if ($script:AppExe) { $script:AppExe } else { $script:Python }
    $script:RunnerArgs = $runnerArgs

    # ---------- 3) ملف الإعداد: لا يُلمس لو موجود ----------
    if ($envExists -and -not $Force) {
        Say ".env موجود — أُبقي كما هو (لم يُلمس، ولم تُولَّد مفاتيح جديدة)"
    } else {
        if ([string]::IsNullOrWhiteSpace($DatabaseUrl)) {
            Fail "لازم عنوان قاعدة البيانات. ضعه في install-answer.ini (DatabaseUrl=...) أو مرّره -DatabaseUrl."
        }
        # مفاتيح تُولَّد مرة واحدة فقط، في هذا الموضع الوحيد في الملف.
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        function New-Bytes([int]$n) { $b = New-Object byte[] $n; $rng.GetBytes($b); return $b }
        function New-UrlSafe([int]$n) { return [Convert]::ToBase64String((New-Bytes $n)).Replace("+", "-").Replace("/", "_").TrimEnd("=") }
        function New-FernetKey { return [Convert]::ToBase64String((New-Bytes 32)).Replace("+", "-").Replace("/", "_") }

        $secretKey = New-UrlSafe 50
        $fieldKey = New-FernetKey
        $backupKey = New-FernetKey
        while ($backupKey -eq $fieldKey) { $backupKey = New-FernetKey }

        $lines = @(
            "# ============================================================",
            "# إعدادات Admrail ERP v3 — أُنشئت مرة واحدة بواسطة المثبّت",
            "# لا تشاركه ولا ترفعه على الإنترنت: فيه مفاتيح تشفير البيانات والنسخ.",
            "# لا تُغيّر FIELD_ENCRYPTION_KEY بعد أول تشغيل: الحقول المشفّرة تبقى غير مقروءة.",
            "# ============================================================",
            ("DATABASE_URL=" + $DatabaseUrl),
            ("SECRET_KEY=" + $secretKey),
            ("FIELD_ENCRYPTION_KEY=" + $fieldKey),
            ("BACKUP_ENCRYPTION_KEY=" + $backupKey),
            "BACKUP_ENCRYPTION_KEY_PREVIOUS=",
            "BACKUP_SECONDARY_ROOT=",
            "DEBUG=false",
            "ALLOWED_HOSTS=127.0.0.1,localhost",
            ("CORS_ALLOWED_ORIGINS=http://127.0.0.1:" + $Port),
            "SECURE_COOKIES=false",
            "SESSION_COOKIE_SAMESITE=Lax",
            ("PORT=" + $Port),
            "LICENSE_ENFORCEMENT=on"
        )
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllLines($envPath, $lines, $utf8)
        Say ("كُتب ملف الإعداد مرة واحدة: " + $envPath)
        Say "احفظ نسخة من BACKUP_ENCRYPTION_KEY خارج الجهاز — بدونه لا تُستعاد النسخ الاحتياطية."
        Protect-SecretFile $envPath
    }

    # ---------- 4) الترحيلات (آمنة للتكرار) ----------
    $env:ENV_FILE = $envPath
    # على تثبيت قائم: نسخة قبل أي تغيير في المخطط — migrate لا رجوع فيه.
    # ده المسار اللي بيمشيه كل عميل عنده تثبيت قائم وقت أي تحديث.
    if ($envExists) {
        $pendingRun = Invoke-Python $runnerExe ($runnerArgs + @("migrate", "--check"))
        if ($pendingRun.Code -ne 0) {
            Say "يوجد تحديث للمخطط — نسخة احتياطية قبل التحديث ..."
            $backupRun = Invoke-Python $runnerExe ($runnerArgs + @("backup_now"))
            if ($backupRun.Code -ne 0) {
                Fail ("تعذّر أخذ نسخة قبل تحديث المخطط — لم يُنفَّذ التحديث: " + ($backupRun.Output | Select-Object -Last 3 | Out-String))
            }
            $backupLine = ($backupRun.Output | Select-String "الملف:" | Select-Object -First 1)
            if ($backupLine) { Say ("نسخة قبل التحديث: " + ($backupLine -replace "^\s*الملف:\s*", "")) }
        }
    }
    $migrateRun = Invoke-Python $runnerExe ($runnerArgs + @("migrate", "--noinput"))
    if ($migrateRun.Code -ne 0) { Fail ("فشلت تهيئة قاعدة البيانات: " + ($migrateRun.Output | Select-Object -Last 3 | Out-String)) }
    Say "جهّزنا جداول قاعدة البيانات."

    # ---------- 5) حساب المدير (مرة واحدة) ----------
    # مدير شركة (is_superuser=False) بنفس خدمات مسار الإعداد في الويب، لا مشرف
    # عام: الحدود تُفرض عليه من أول لحظة، والدخول بكلمة السر يعطي رمز جلسة
    # فعليًا (المشرف العام بلا جهاز لا يحصل إلا على رمز تسجيل MFA).
    # جهاز فيه شركة = ترقية: لا حساب جديد ولا كلمة سر مطلوبة.
    # جهاز فاضي = لازم إجابات كاملة، وأي نقص يفشل التثبيت: تثبيت بلا مدير يعني
    # تثبيت بلا دخول، وفي وضع الدوسة الواحدة مفيش حد هيقرأ اللوج.
    $existingRun = Invoke-Python $runnerExe ($runnerArgs + @("shell", "-c", "from core.models import Company; print(Company.objects.count())"))
    $count = 0
    foreach ($line in @($existingRun.Output)) { if ($line -match '^\s*(\d+)\s*$') { $count = [int]$Matches[1] } }
    if ($count -eq 0) {
        if ([string]::IsNullOrWhiteSpace($AdminPassword)) {
            Fail "مفيش كلمة سر مدير، والجهاز مفيهوش شركة — التثبيت مش هيكمل. ضع AdminPassword=... في install-answer.ini أو مرّر -AdminPassword."
        }
        # نفس قواعد شاشة الويب (الأمر check_password): كلمة سر مرفوضة هنا
        # مرفوضة هناك، فلا يصل العميل إلى شاشة دخول بكلمة سر لا تُقبل.
        Test-AdminPassword $AdminPassword
        if ($AdminPassword.Trim() -eq "CHANGE_ME") {
            Fail "كلمة سر المدير لسه القيمة الافتراضية CHANGE_ME — غيّرها في install-answer.ini قبل التثبيت."
        }
        if ([string]::IsNullOrWhiteSpace($CompanyName)) {
            Fail "لازم اسم الشركة. ضعه في install-answer.ini (CompanyName=...) أو مرّره -CompanyName."
        }
        $companyArgs = @("--company-name", $CompanyName, "--admin-username", $AdminUsername)
        # الترخيص الموقّع يُثبَّت مع إنشاء الشركة: ملف مفتاح صريح، أو الملف الذي
        # نسخه العميل إلى مجلد license. البوابة لا تفتح الشركة بلا مفتاح.
        if ([string]::IsNullOrWhiteSpace($LicenseKeyFile)) {
            $candidate = Join-Path $AppRoot "license\license.json"
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $LicenseKeyFile = $candidate }
        }
        if ($LicenseKeyFile) {
            if (-not (Test-Path -LiteralPath $LicenseKeyFile -PathType Leaf)) {
                Fail ("ملف الترخيص غير موجود: " + $LicenseKeyFile)
            }
            $companyArgs += @("--license-key-file", $LicenseKeyFile)
        }
        if (-not [string]::IsNullOrWhiteSpace($AdminEmail)) { $companyArgs += @("--admin-email", $AdminEmail) }
        if (-not [string]::IsNullOrWhiteSpace($CurrencyCode)) { $companyArgs += @("--currency-code", $CurrencyCode) }
        if (-not [string]::IsNullOrWhiteSpace($Country)) { $companyArgs += @("--country", $Country) }
        if (-not [string]::IsNullOrWhiteSpace($Activities)) { $companyArgs += @("--activities", $Activities) }
        if ($allowSelfApproval) {
            $companyArgs += @("--no-self-approval-block")
        }
        # كلمة السر تمرّ في ملف مؤقت بترميز UTF-8 بلا BOM، لا على سطر الأوامر ولا
        # على الأنبوب. رن 50456213002 أثبت إن الهاش المخزَّن طابق اللي وصل على
        # stdin ومطابقش اللي في متغيّر البيئة — يعني الأنبوب بيغيّر البايتات.
        # الملف بيتكتب من نفس المتغيّر بترميز صريح، فمفيش طبقة تانية تغيّر حاجة،
        # وبيتحذف في finally مهما حصل.
        if ([string]::IsNullOrWhiteSpace($AdminUsername)) {
            Fail "اسم مدير الشركة فاضي — التثبيت مش هيكمل. ضع AdminUsername=... في install-answer.ini."
        }
        # كود التحقق بلا أي تنصيص مزدوج: PowerShell على ويندوز بتمرّر وسائط
        # الأوامر الخارجية بقواعد تنصيص خاصة، والتنصيص المزدوج جوّه وسيط -c
        # بيوصل مشوّه فيقع بايثون بـSyntaxError. الاسم والمسار في متغيّرات بيئة.
        $verifyCode = @'
import os
from django.contrib.auth import get_user_model
with open(os.environ.get('ERP_VERIFY_PWFILE', ''), encoding='utf-8') as handle:
    text = handle.read()
password = text.splitlines()[0] if text.splitlines() else ''
username = os.environ.get('ERP_VERIFY_USERNAME', '')
user = get_user_model().objects.filter(username=username).first()
print('PASSWORD-CHECK:' + ('OK' if (user is not None and user.check_password(password)) else 'FAIL'))
print('PW-HASH:' + __import__('hashlib').sha256(password.encode()).hexdigest()[:16])
'@
        $pwFile = Join-Path ([System.IO.Path]::GetTempPath()) ("erp-admin-pw-" + [guid]::NewGuid().ToString("N") + ".txt")
        try {
            [System.IO.File]::WriteAllText($pwFile, $AdminPassword, (New-Object System.Text.UTF8Encoding($false)))
            $createArgs = $runnerArgs + @("create_company_admin") + $companyArgs + @("--admin-password-file", $pwFile)
            $createRun = Invoke-Python $runnerExe $createArgs
            if ($createRun.Code -ne 0) {
                Fail ("تعذّر إنشاء الشركة ومديرها (exit " + $createRun.Code + "): " + $createRun.Output.Trim())
            }
            # تحقق من الهاش نفسه: اللي اتخزن لازم يطابق كلمة السر اللي عندنا. من غير
            # الفحص ده، حساب بكلمة سر مختلفة بيعدّي التثبيت ويظهر كفشل دخول عند العميل.
            $env:ERP_VERIFY_USERNAME = $AdminUsername
            $env:ERP_VERIFY_PWFILE = $pwFile
            try {
                $verifyRun = Invoke-Python $runnerExe ($runnerArgs + @("shell", "-c", $verifyCode))
            } finally {
                Remove-Item Env:\ERP_VERIFY_USERNAME -ErrorAction SilentlyContinue
                Remove-Item Env:\ERP_VERIFY_PWFILE -ErrorAction SilentlyContinue
            }
        } finally {
            Remove-Item -LiteralPath $pwFile -Force -ErrorAction SilentlyContinue
        }
        if ($env:ERP_INSTALL_DIAGNOSTICS -eq "1") { Say ("خرج التحقق: " + $verifyRun.Output.Trim()) }
        if ($verifyRun.Code -ne 0) {
            Fail ("تعذّر التحقق من كلمة سر المدير (exit " + $verifyRun.Code + "): " + $verifyRun.Output.Trim())
        }
        if ($verifyRun.Output -notmatch 'PASSWORD-CHECK:OK') {
            Fail ("كلمة السر المخزّنة لمدير الشركة " + $AdminUsername + " لا تطابق كلمة السر المكتوبة — التثبيت مش هيكمل. نتيجة الفحص: " + $verifyRun.Output.Trim() + " — صوّر الرسائل اللي على الشاشة وابعتلنا آخر ٢٠ سطر منها.")
        }
        Say "تحقّق الهاش: PASSWORD-CHECK:OK"
        Say ("أُنشئت الشركة: " + $CompanyName)
        Say ("مدير الشركة: " + $AdminUsername + " (مدير شركة، لا مشرف عام)")
        # كلمة السر ما تفضلش على القرص بعد نجاح الإنشاء
        if (Test-Path -LiteralPath $iniPath -PathType Leaf) {
            Remove-Item -LiteralPath $iniPath -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $iniPath -PathType Leaf) {
                Write-Host "تنبيه: install-answer.ini لسه موجود وفيه كلمة سر المدير — احذفه بنفسك بعد ما تحفظ كلمة السر في مكان آمن." -ForegroundColor Red
            } else {
                Say "حُذف install-answer.ini لأنه كان فيه كلمة سر المدير — احفظ كلمة السر في مكان آمن الآن."
            }
        }
    } else {
        Say "توجد شركة على هذا الجهاز بالفعل — لم يُنشأ حساب جديد ولم يُغيَّر شيء."
    }

    # ————— مهام المجدول: نسخ (فحص كل ساعة) + فواتير الخدمات (٣:٠٠) + أحداث التأمين (٣:٣٠) —————
    # ثلاث مهام مستقلة، كل واحدة على أمر لوحدها: إيقاف أو فشل واحدة ما يوقفش التانية.
    # فشل التسجيل ما يفشّلش التثبيت: البرنامج شغال، بس العميل لازم يعرف بالعربي
    # إن المهام مش متظبطة وإيه اللي يعمله — مش خطأ صامت.
    $scheduler = Join-Path $AppRoot "install-backup-scheduler.ps1"
    $schedulerManual = 'powershell -ExecutionPolicy Bypass -File "' + $scheduler + '"'
    # المهمة بتستدعي سكربت المجدول من جذر البرنامج (مش exe مباشرة)، فده مسارها.
    $expectedWorkDir = $AppRoot
    $expectations = @(
        @{ Name = "ERP-v3 Scheduled Backups";    Label = "فحص النسخ (كل ساعة — النسخة اليومية ٢:٠٠ ص)" },
        @{ Name = "ERP-v3 Due Service Invoices"; Label = "فواتير الخدمات المستحقة (يومي ٣:٠٠ ص)" },
        @{ Name = "ERP-v3 Due Insurance Events"; Label = "أحداث التأمين المستحقة (يومي ٣:٣٠ ص)" }
    )
    if (-not (Test-Path -LiteralPath $scheduler -PathType Leaf)) {
        Say "تنبيه: ملف تسجيل مهام المجدول مش موجود في الحزمة — المهام مش متظبطة. أعد بناء الحزمة أو سجّلها يدويًا."
    } else {
        $isAdmin = $false
        try {
            $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        } catch { $isAdmin = $false }
        if (-not $isAdmin) {
            Say "تنبيه: مهام المجدول ما اتظبطتش — التثبيت بيشتغل بصلاحية مستخدم عادي، وتسجيل مهام يومية محتاج صلاحية مسؤول."
            Say ("سجّلها مرة واحدة من PowerShell مفتوح «كمسؤول»: " + $schedulerManual)
        } else {
            Say "تسجيل مهام المجدول (نسخ كل ساعة، فواتير الخدمات ٣:٠٠، أحداث التأمين ٣:٣٠ لو الأمر موجود) ..."
            $psExe = "powershell.exe"
            try { $psExe = (Get-Process -Id $PID).Path } catch { }
            $outFile = Join-Path ([System.IO.Path]::GetTempPath()) ("admrail-scheduler-" + [guid]::NewGuid().ToString("N") + ".log")
            $timedOut = $false
            $schedulerExit = $null
            $schedulerSeconds = $null
            try {
                # مهلة صريحة: سكربت ابن بيستنى إدخال مش هيعلّق التثبيت
                $psi = New-Object System.Diagnostics.ProcessStartInfo
                $psi.FileName = $psExe
                $psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $scheduler + '"'
                $psi.UseShellExecute = $false
                $psi.RedirectStandardOutput = $true
                $psi.RedirectStandardError = $true
                $psi.CreateNoWindow = $true
                # قياس الزمن: أول رن حقيقي بيقول إذا كانت المهلة (300 ثانية) مريحة
                # على جهاز بطيء أو محتاجة تزيد — بدل ما نخمّن.
                $schedulerWatch = [System.Diagnostics.Stopwatch]::StartNew()
                $proc = [System.Diagnostics.Process]::Start($psi)
                $stdout = $proc.StandardOutput.ReadToEndAsync()
                $stderr = $proc.StandardError.ReadToEndAsync()
                if (-not $proc.WaitForExit(300000)) {
                    $timedOut = $true
                    try { $proc.Kill() } catch { }
                } else {
                    try { $schedulerExit = $proc.ExitCode } catch { $schedulerExit = $null }
                }
                try { $schedulerSeconds = [math]::Round($schedulerWatch.Elapsed.TotalSeconds, 1) } catch { $schedulerSeconds = $null }
                $logText = ""
                try { $logText = ((([string]$stdout.GetAwaiter().GetResult()) + " " + ([string]$stderr.GetAwaiter().GetResult())).Trim()) } catch { }
                if ($logText) { try { Set-Content -LiteralPath $outFile -Value $logText -Encoding UTF8 } catch { } }
            } catch {
                Say ("تنبيه: تعذّر تشغيل سكربت تسجيل مهام المجدول — " + $_.Exception.Message)
            }
            if ($timedOut) {
                Say "تنبيه: تسجيل مهام المجدول أخد أكتر من ٥ دقايق واتوقف — الحالة تحت بتقول إيه اللي اتسجل."
            } elseif ($null -ne $schedulerSeconds) {
                Say ("تسجيل المهام خد " + $schedulerSeconds + " ثانية (المهلة 300).")
            }
            # فحص كل مهمة على حدة: مسجّلة؟ وعلى مسار النسخة دي؟
            # وجود الأمر نفسه ما يتفحصش هنا: الحزمة المترجمة مفيهاش ملفات .py،
            # وسكربت المجدول هو اللي بيسأل الأمر على المشغّل ويرجع بكود فشل لو
            # أمر إجباري ناقص — والكود ده بيتقرأ تحت. تكرار الفحص هنا كان بيرفض
            # كل أمر في حزمة مترجمة ويقول للعميل «أعد بناء الحزمة».
            $okList = @()
            $problems = @()
            foreach ($exp in $expectations) {
                $task = $null
                try { $task = Get-ScheduledTask -TaskName $exp.Name -ErrorAction SilentlyContinue } catch { $task = $null }
                if (-not $task) {
                    $problems += ($exp.Label + ": المهمة " + $exp.Name + " مش مسجّلة")
                    continue
                }
                $workDir = ""
                if ($task.Actions -and $task.Actions.Count -gt 0) { $workDir = [string]$task.Actions[0].WorkingDirectory }
                if ($workDir -and ($workDir -ne $expectedWorkDir)) {
                    $problems += ($exp.Label + ": مسجّلة على مسار قديم (" + $workDir + ")")
                    continue
                }
                $okList += $exp.Label
            }
            if ($okList.Count -gt 0) { Say ("مسجّل: " + ($okList -join " · ")) }
            # كود خروج سكربت التسجيل: أمر إجباري ناقص أو مكسور أو تعذّر تسجيل = مشكلة، مش تحذير بيتعدّى
            if (($null -ne $schedulerExit) -and ($schedulerExit -ne 0)) {
                $problems += ("سكربت تسجيل المهام رجع كود " + $schedulerExit + " — راجع التحذيرات فوق")
            }
            # تحذيرات سكربت التسجيل نفسه (أمر موجود بس مش بيتحمّل) بتتعرض دايمًا، مش بس عند الفشل
            if ($logText) {
                $warnLines = @($logText -split "`r?`n" | Where-Object { $_.Trim().StartsWith([string][char]0x26A0) })
                foreach ($warnLine in $warnLines) { Say ("  " + $warnLine.Trim()) }
            }
            if ($problems.Count -gt 0) {
                Say "تنبيه: مهام المجدول ما اتظبطتش كلها — البرنامج شغال عادي، بس دي مش متسجلة:"
                foreach ($problem in $problems) { Say ("  - " + $problem) }
                if (Test-Path -LiteralPath $outFile) {
                    $tail = @(Get-Content -LiteralPath $outFile -ErrorAction SilentlyContinue | Select-Object -Last 3)
                    if ($tail.Count -gt 0) { Say ("تفاصيل: " + ($tail -join " ")) }
                }
                Say ("سجّلها بإيدك مرة واحدة من PowerShell «كمسؤول»: " + $schedulerManual)
            }
            if (Test-Path -LiteralPath $outFile) { Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue }
        }
    }

    # ---------- 5ب) حساب الدعم العام (اختياري، مقفول افتراضيًا) ----------
    if ($SupportAccount) {
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        $rawBytes = New-Object byte[] 24
        $rng.GetBytes($rawBytes)
        $supportPassword = ([Convert]::ToBase64String($rawBytes)).Replace("+", "-").Replace("/", "_").TrimEnd("=")
        $env:DJANGO_SUPERUSER_PASSWORD = $supportPassword
        # نفس مسار main: Invoke-Python على مشغّل الأوامر، لا Invoke-App القديم.
        $createdRun = Invoke-Python $runnerExe ($runnerArgs + @("createsuperuser", "--noinput", "--username", $SupportUsername, "--email", "support@localhost"))
        Remove-Item Env:\DJANGO_SUPERUSER_PASSWORD -ErrorAction SilentlyContinue
        if ($createdRun.Code -ne 0) {
            Say ("تنبيه: تعذّر إنشاء حساب الدعم: " + ($createdRun.Output | Select-Object -Last 2 | Out-String)) -ForegroundColor Yellow
        } else {
            $supportFile = Join-Path $AppRoot "support-password.txt"
            $utf8Support = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllLines($supportFile, @(
                ("اسم المستخدم: " + $SupportUsername),
                ("كلمة السر: " + $supportPassword),
                "هذا حساب دعم عام يتخطى حدود الشركة. لا تستخدمه للعمل اليومي."
            ), $utf8Support)
            Protect-SecretFile $supportFile
            Say ("أُنشئ حساب الدعم العام: " + $SupportUsername)
            Say ("كلمة السر في: " + $supportFile + " — انقلها في مكان آمن واحذف الملف بعد الحفظ.")
        }
    }

    # ---------- 6) المنفذ: فحص مسبق بدل خطأ غامض عند أول تشغيل ----------
    $portBusy = $false
    try {
        $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($listener) { $portBusy = $true }
    } catch {
        try { $portBusy = [bool](Test-NetConnection -ComputerName 127.0.0.1 -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue) } catch { }
    }
    if ($portBusy) {
        Say ""
        $lateOwner = Get-PortOwner $Port
        if ($lateOwner) { Say ("تنبيه: المنفذ " + $Port + " صار مشغولًا بواسطة " + $lateOwner + " بعد بدء التثبيت — أغلق البرنامج قبل أول تشغيل.") -ForegroundColor Yellow }
        Say "غيّر PORT في ملف .env إلى منفذ فاضي (مثل 8010) قبل تشغيل البرنامج."
    }

    # ملف الإجابات فيه كلمة سر قاعدة البيانات وكلمة سر المدير بلا تشفير.
    # بعد نجاح التثبيت لا حاجة له، وبقاؤه يعني سرًا مكشوفًا في مجلد البرنامج.
    if (Test-Path -LiteralPath $iniPath -PathType Leaf) {
        try {
            Remove-Item -LiteralPath $iniPath -Force -ErrorAction Stop
            Say "حُذف install-answer.ini (كان فيه كلمات السر). لإعادة التثبيت أنشئه من المثال مرة أخرى."
        } catch {
            Say ("تنبيه: تعذّر حذف install-answer.ini — احذفه يدويًا: " + $iniPath) -ForegroundColor Yellow
        }
    }

    Say ""
    Say "تم. البرنامج جاهز للتشغيل."
    Say ("الرابط: http://127.0.0.1:" + $Port + "/")
    Say "ملاحظة: هذه الحزمة تعمل على هذا الجهاز وحده (127.0.0.1) — لا تُفتح من الإنترنت."
    exit 0
} finally {
    Pop-Location
}
