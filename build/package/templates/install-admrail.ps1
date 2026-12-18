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
function Fail([string]$Text) {
    Write-Host ""
    Write-Host ("توقف التثبيت: " + $Text) -ForegroundColor Red
    exit 1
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
            $output = ($Password | & $script:Python (Join-Path $AppRoot "backend\manage.py") "check_password" 2>&1 | Out-String)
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
        foreach ($line in (Get-Content -LiteralPath $iniPath -Encoding UTF8)) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
                $answers[$Matches[1]] = $Matches[2].Trim()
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
    if ([string]::IsNullOrWhiteSpace($CompanyName)) { $CompanyName = "شركتي" }
    if ([string]::IsNullOrWhiteSpace($Activities) -and $answers.ContainsKey("Activities")) { $Activities = $answers["Activities"] }
    if ([string]::IsNullOrWhiteSpace($Activities)) { $Activities = "retail" }
    if ([string]::IsNullOrWhiteSpace($CurrencyCode) -and $answers.ContainsKey("CurrencyCode")) { $CurrencyCode = $answers["CurrencyCode"] }
    if ([string]::IsNullOrWhiteSpace($CurrencyCode)) { $CurrencyCode = "EGP" }
    if ([string]::IsNullOrWhiteSpace($Country) -and $answers.ContainsKey("Country")) { $Country = $answers["Country"] }
    if ([string]::IsNullOrWhiteSpace($Country)) { $Country = "EG" }
    if ([string]::IsNullOrWhiteSpace($LicenseKeyFile) -and $answers.ContainsKey("LicenseKeyFile")) { $LicenseKeyFile = $answers["LicenseKeyFile"] }
    if ($LicenseKeyFile -and -not [System.IO.Path]::IsPathRooted($LicenseKeyFile)) {
        $LicenseKeyFile = Join-Path $AppRoot $LicenseKeyFile
    }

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
    # الحزمة فيها erp-backend.exe: يشغّل migrate/backup_now/createsuperuser/
    # license_check بنفس كود Django المترجم. كان المثبّت يطلب Python ويشغّل
    # backend\manage.py — وهو ملف محظور في الحزمة، فكان التثبيت النظيف
    # مستحيلًا على جهاز عميل. Python يبقى بديلًا لشجرة تطوير بلا exe فقط.
    $script:AppExe = Join-Path $AppRoot "backend\erp-backend.exe"
    if (-not (Test-Path -LiteralPath $script:AppExe -PathType Leaf)) { $script:AppExe = Join-Path $AppRoot "backend\erp-backend" }
    if (-not (Test-Path -LiteralPath $script:AppExe -PathType Leaf)) { $script:AppExe = $null }
    $script:Python = $null
    if (-not $script:AppExe) {
        foreach ($name in @("python.exe", "python", "python3")) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($cmd -and $cmd.Source) { $script:Python = $cmd.Source; break }
        }
        if (-not $script:Python) {
            Fail "مفيش erp-backend.exe في مجلد backend ولا Python على الجهاز. الحزمة ناقصة — أعد نسخها كاملة."
        }
        Say "تنبيه: مفيش erp-backend.exe — سأستخدم Python على شجرة تطوير."
    }

    function Invoke-App {
        <# يشغّل أمر إدارة واحدًا بالملف التنفيذي (أو Python في شجرة تطوير) #>
        param([string[]]$Arguments)
        if ($script:AppExe) { return (& $script:AppExe @Arguments 2>&1) }
        return (& $script:Python (Join-Path $AppRoot "backend\manage.py") @Arguments 2>&1)
    }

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
    if ($envExists) {
        $pending = Invoke-App @("migrate", "--check")
        if ($LASTEXITCODE -ne 0) {
            Say "يوجد تحديث للمخطط — نسخة احتياطية قبل التحديث ..."
            $backup = Invoke-App @("backup_now")
            if ($LASTEXITCODE -ne 0) {
                Fail ("تعذّر أخذ نسخة قبل تحديث المخطط — لم يُنفَّذ التحديث: " + ($backup | Select-Object -Last 3 | Out-String))
            }
            $backupLine = ($backup | Select-String "الملف:" | Select-Object -First 1)
            if ($backupLine) { Say ("نسخة قبل التحديث: " + ($backupLine -replace "^\s*الملف:\s*", "")) }
        }
    }
    $migrate = Invoke-App @("migrate", "--noinput")
    if ($LASTEXITCODE -ne 0) { Fail ("فشلت تهيئة قاعدة البيانات: " + ($migrate | Select-Object -Last 3 | Out-String)) }
    Say "جهّزنا جداول قاعدة البيانات."

    # ---------- 5) حساب المدير (مرة واحدة) ----------
    if (-not [string]::IsNullOrWhiteSpace($AdminPassword)) {
        Test-AdminPassword $AdminPassword
        $env:DJANGO_SUPERUSER_PASSWORD = $AdminPassword
        $existing = Invoke-App @("shell", "-c", "from core.models import Company; print(Company.objects.count())")
        $count = 0
        foreach ($line in @($existing)) { if ($line -match '^\s*(\d+)\s*$') { $count = [int]$Matches[1] } }
        if ($count -eq 0) {
            # مدير شركة لا مشرف عام: الحدود تُفرض عليه من أول لحظة (نفس خدمات
            # مسار الإعداد في الويب). الترخيص الموقّع يُثبَّت مع الإنشاء.
            $cmdArgs = @(
                "create_company_admin",
                "--company-name", $CompanyName,
                "--currency-code", $CurrencyCode,
                "--country", $Country,
                "--activities", $Activities,
                "--admin-username", $AdminUsername,
                "--admin-email", $AdminEmail
            )
            if ($LicenseKeyFile) {
                if (-not (Test-Path -LiteralPath $LicenseKeyFile -PathType Leaf)) {
                    Fail ("ملف الترخيص غير موجود: " + $LicenseKeyFile)
                }
                $cmdArgs += @("--license-key-file", $LicenseKeyFile)
            }
            $created = ($AdminPassword | & $script:AppExe @cmdArgs 2>&1 | Out-String)
            if ($LASTEXITCODE -ne 0) {
                Fail ("تعذّر إنشاء الشركة ومديرها: " + ("$created").Trim())
            }
            Say ("أُنشئت الشركة: " + $CompanyName)
            Say ("مدير الشركة: " + $AdminUsername + " (مدير شركة، لا مشرف عام)")
        } else {
            Say "توجد شركة على هذا الجهاز بالفعل — لم يُنشأ حساب جديد ولم يُغيَّر شيء."
        }
    } else {
        Say "مفيش كلمة سر مدير في الإجابات — تخطّينا إنشاء الحساب. أنشئه من داخل البرنامج أو من الأداة."
    }

    # ---------- 5ب) حساب الدعم العام (اختياري، مقفول افتراضيًا) ----------
    if ($SupportAccount) {
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        $rawBytes = New-Object byte[] 24
        $rng.GetBytes($rawBytes)
        $supportPassword = ([Convert]::ToBase64String($rawBytes)).Replace("+", "-").Replace("/", "_").TrimEnd("=")
        $env:DJANGO_SUPERUSER_PASSWORD = $supportPassword
        $created = Invoke-App @("createsuperuser", "--noinput", "--username", $SupportUsername, "--email", "support@localhost")
        Remove-Item Env:\DJANGO_SUPERUSER_PASSWORD -ErrorAction SilentlyContinue
        if ($LASTEXITCODE -ne 0) {
            Say ("تنبيه: تعذّر إنشاء حساب الدعم: " + ($created | Select-Object -Last 2 | Out-String)) -ForegroundColor Yellow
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
