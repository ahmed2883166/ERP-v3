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
    [switch]$Force
)

$ErrorActionPreference = "Stop"

function Say([string]$Text) { Write-Host $Text }
function Fail([string]$Text) {
    Write-Host ""
    Write-Host ("توقف التثبيت: " + $Text) -ForegroundColor Red
    exit 1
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

    # ---------- 2) بايثون ----------
    $python = $null
    foreach ($name in @("python.exe", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source) { $python = $cmd.Source; break }
    }
    if (-not $python) {
        Fail "مفيش Python على الجهاز. ثبّت Python 3.12 أو أحدث ثم شغّل الملف ده تاني."
    }

    $envPath = Join-Path $AppRoot ".env"
    $envExists = Test-Path -LiteralPath $envPath -PathType Leaf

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
            "LICENSE_ENFORCEMENT=off"
        )
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllLines($envPath, $lines, $utf8)
        Say ("كُتب ملف الإعداد مرة واحدة: " + $envPath)
        Say "احفظ نسخة من BACKUP_ENCRYPTION_KEY خارج الجهاز — بدونه لا تُستعاد النسخ الاحتياطية."
    }

    # ---------- 4) الترحيلات (آمنة للتكرار) ----------
    $env:ENV_FILE = $envPath
    # على تثبيت قائم: نسخة قبل أي تغيير في المخطط — migrate لا رجوع فيه.
    if ($envExists) {
        $pending = & $python (Join-Path $AppRoot "backend\manage.py") migrate --check 2>&1
        if ($LASTEXITCODE -ne 0) {
            Say "يوجد تحديث للمخطط — نسخة احتياطية قبل التحديث ..."
            $backup = & $python (Join-Path $AppRoot "backend\manage.py") backup_now 2>&1
            if ($LASTEXITCODE -ne 0) {
                Fail ("تعذّر أخذ نسخة قبل تحديث المخطط — لم يُنفَّذ التحديث: " + ($backup | Select-Object -Last 3 | Out-String))
            }
            $backupLine = ($backup | Select-String "الملف:" | Select-Object -First 1)
            if ($backupLine) { Say ("نسخة قبل التحديث: " + ($backupLine -replace "^\s*الملف:\s*", "")) }
        }
    }
    $migrate = & $python (Join-Path $AppRoot "backend\manage.py") migrate --noinput 2>&1
    if ($LASTEXITCODE -ne 0) { Fail ("فشلت تهيئة قاعدة البيانات: " + ($migrate | Select-Object -Last 3 | Out-String)) }
    Say "جهّزنا جداول قاعدة البيانات."

    # ---------- 5) حساب المدير (مرة واحدة) ----------
    if (-not [string]::IsNullOrWhiteSpace($AdminPassword)) {
        $env:DJANGO_SUPERUSER_PASSWORD = $AdminPassword
        $existing = & $python (Join-Path $AppRoot "backend\manage.py") shell -c "from django.contrib.auth import get_user_model as g; print(g().objects.filter(username='$AdminUsername').count())" 2>&1
        $count = 0
        foreach ($line in @($existing)) { if ($line -match '^\s*(\d+)\s*$') { $count = [int]$Matches[1] } }
        if ($count -eq 0) {
            $created = & $python (Join-Path $AppRoot "backend\manage.py") createsuperuser --noinput --username $AdminUsername --email $AdminEmail 2>&1
            if ($LASTEXITCODE -ne 0) { Fail ("تعذّر إنشاء حساب المدير: " + ($created | Select-Object -Last 3 | Out-String)) }
            Say ("أُنشئ حساب المدير: " + $AdminUsername)
        } else {
            Say ("حساب المدير موجود بالفعل: " + $AdminUsername + " — لم يُغيَّر شيء")
        }
        Remove-Item Env:\DJANGO_SUPERUSER_PASSWORD -ErrorAction SilentlyContinue
    } else {
        Say "مفيش كلمة سر مدير في الإجابات — تخطّينا إنشاء الحساب. أنشئه من داخل البرنامج أو من الأداة."
    }

    # ————— النسخ الاحتياطي التلقائي: فحص كل ساعة (نسخة يومية ٢:٠٠ ص) —————
    # فشل التسجيل ما يفشّلش التثبيت: البرنامج شغال، بس العميل لازم يعرف بالعربي
    # إن النسخ التلقائي مش متظبط وإيه اللي يعمله — مش خطأ صامت.
    $scheduler = Join-Path $AppRoot "install-backup-scheduler.ps1"
    $schedulerManual = 'powershell -ExecutionPolicy Bypass -File "' + $scheduler + '"'
    $taskName = "ERP-v3 Scheduled Backups"
    $expectedWorkDir = Join-Path $AppRoot "backend"
    if (-not (Test-Path -LiteralPath $scheduler -PathType Leaf)) {
        Say "تنبيه: ملف تسجيل النسخ التلقائي مش موجود في الحزمة — النسخ التلقائي مش متظبط. أعد بناء الحزمة أو سجّله يدويًا."
    } else {
        $isAdmin = $false
        try {
            $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        } catch { $isAdmin = $false }
        if (-not $isAdmin) {
            Say "تنبيه: النسخ الاحتياطي التلقائي ما اتظبطش — التثبيت بيشتغل بصلاحية مستخدم عادي، وتسجيل مهمة فحص كل ساعة محتاج صلاحية مسؤول."
            Say ("سجّلها مرة واحدة من PowerShell مفتوح «كمسؤول»: " + $schedulerManual)
        } else {
            # مهمة قديمة من تثبيت سابق: بنسجّل فوقها بـ-Force، فممكن «تنجح» وهي
            # لسه شايلة مسار النسخة القديمة. المقارنة بمسار العمل هي اللي بتفرّق.
            $oldWorkDir = ""
            try {
                $oldTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
                if ($oldTask -and $oldTask.Actions -and $oldTask.Actions.Count -gt 0) { $oldWorkDir = [string]$oldTask.Actions[0].WorkingDirectory }
            } catch { $oldWorkDir = "" }
            if ($oldWorkDir -and $oldWorkDir -ne $expectedWorkDir) {
                Say ("تنبيه: فيه مهمة نسخ قديمة من مسار تاني (" + $oldWorkDir + ") — هنسجّل فوقها بمسار النسخة الحالية.")
            }
            Say "تسجيل فحص النسخ التلقائي (كل ساعة — النسخة اليومية ٢:٠٠ ص) ..."
            $psExe = "powershell.exe"
            try { $psExe = (Get-Process -Id $PID).Path } catch { }
            $outFile = Join-Path ([System.IO.Path]::GetTempPath()) ("admrail-scheduler-" + [guid]::NewGuid().ToString("N") + ".log")
            $timedOut = $false
            try {
                # مهلة صريحة: سكربت ابن بيستنى إدخال مش هيعلّق التثبيت
                $psi = New-Object System.Diagnostics.ProcessStartInfo
                $psi.FileName = $psExe
                $psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $scheduler + '"'
                $psi.UseShellExecute = $false
                $psi.RedirectStandardOutput = $true
                $psi.RedirectStandardError = $true
                $psi.CreateNoWindow = $true
                $proc = [System.Diagnostics.Process]::Start($psi)
                $stdout = $proc.StandardOutput.ReadToEndAsync()
                $stderr = $proc.StandardError.ReadToEndAsync()
                if (-not $proc.WaitForExit(300000)) {
                    $timedOut = $true
                    try { $proc.Kill() } catch { }
                }
                $logText = ""
                try { $logText = ((([string]$stdout.GetAwaiter().GetResult()) + " " + ([string]$stderr.GetAwaiter().GetResult())).Trim()) } catch { }
                if ($logText) { try { Set-Content -LiteralPath $outFile -Value $logText -Encoding UTF8 } catch { } }
            } catch {
                Say ("تنبيه: تعذّر تشغيل سكربت تسجيل النسخ التلقائي — " + $_.Exception.Message)
            }
            $registered = $false
            $newWorkDir = ""
            try {
                $newTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
                if ($newTask) {
                    $registered = $true
                    if ($newTask.Actions -and $newTask.Actions.Count -gt 0) { $newWorkDir = [string]$newTask.Actions[0].WorkingDirectory }
                }
            } catch { $registered = $false }
            # المهمة لازم تشاور على مسار النسخة دي، مش على تثبيت قديم
            if ($registered -and $newWorkDir -and ($newWorkDir -ne $expectedWorkDir)) { $registered = $false }
            if ($timedOut) {
                Say "تنبيه: تسجيل النسخ التلقائي أخد أكتر من ٥ دقايق واتوقف — النسخ التلقائي مش متظبط."
                # ممكن تكون اتسجلت فعلًا قبل ما نقفل العملية: نقول الحالة مش نفترضها
                $stateNote = if ($registered) { "موجودة وبمسار النسخة الحالية" } else { "غير مسجّلة أو بمسار نسخة قديمة" }
                Say ("حالة المهمة بعد التوقف: " + $stateNote)
                Say ("سجّلها بإيدك مرة واحدة من PowerShell «كمسؤول»: " + $schedulerManual)
            } elseif ($registered) {
                Say "النسخ الاحتياطي التلقائي: مهمة فحص كل ساعة مسجّلة (النسخة اليومية ٢:٠٠ ص)."
            } else {
                Say "تنبيه: النسخ الاحتياطي التلقائي ما اتظبطش — مهمة الفحص مش موجودة بمسار النسخة الحالية. البرنامج شغال عادي، بس مفيش فحص تلقائي للنسخ المجدولة."
                if ($newWorkDir -and ($newWorkDir -ne $expectedWorkDir)) {
                    Say ("المهمة الموجودة بتشاور على مسار تاني: " + $newWorkDir)
                }
                if (Test-Path -LiteralPath $outFile) {
                    $tail = @(Get-Content -LiteralPath $outFile -ErrorAction SilentlyContinue | Select-Object -Last 3)
                    if ($tail.Count -gt 0) { Say ("تفاصيل: " + ($tail -join " ")) }
                }
                Say ("سجّلها بإيدك مرة واحدة من PowerShell «كمسؤول»: " + $schedulerManual)
            }
            if (Test-Path -LiteralPath $outFile) { Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue }
        }
    }

    Say ""
    Say "تم. البرنامج جاهز للتشغيل."
    Say ("الرابط: http://127.0.0.1:" + $Port + "/")
    exit 0
} finally {
    Pop-Location
}
