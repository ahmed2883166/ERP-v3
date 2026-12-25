#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : المتطلبات والإعداد الأول
# لا أوامر يدوية: الأداة تنشئ دور قاعدة البيانات وقاعدتها، وتولّد المفاتيح،
# وتكتب .env، وتشغّل الترحيلات، وتنشئ حساب مدير — بضغطة واحدة.
# ============================================================================

$script:DownloadLinks = [ordered]@{
    Python     = "https://www.python.org/downloads/windows/"
    Node       = "https://nodejs.org/en/download"
    PostgreSQL = "https://www.enterprisedb.com/downloads/postgres-postgresql-downloads"
}

function Get-PrerequisiteReport {
    <# فحص كل ما يحتاجه البرنامج — برسائل عربية وروابط تنزيل #>
    $appRoot = $null
    try { $appRoot = Get-AppRoot } catch { }
    foreach ($required in @("Get-PythonRuntimeStatus", "Get-NodeRuntimeStatus", "Get-PostgresLocalStatus")) {
        if (-not (Get-Command $required -ErrorAction SilentlyContinue)) {
            throw "وحدة التثبيت التلقائي غير محمّلة (lib\Admrail-Installers.ps1) — شغّل الأداة من Start-Owner-Toolkit.cmd أو Owner-Toolkit-Console.cmd."
        }
    }
    $items = @()

    # بايثون (يُثبَّت تلقائيًا إن كان ناقصًا)
    $pythonStatus = Get-PythonRuntimeStatus -AppRoot $appRoot
    $pythonMinimum = $script:MinimumPythonVersion
    if ($pythonStatus.Found -and (Test-VersionAtLeast $pythonStatus.Version $pythonMinimum)) {
        if ($pythonStatus.PipOk) {
            $items += [pscustomobject]@{
                Name = "Python"; Status = "OK"
                Detail = ("بايثون " + $pythonStatus.Version + " — pip يعمل — " + $pythonStatus.Path)
                Hint = ""; Link = ""
            }
        } else {
            $items += [pscustomobject]@{
                Name = "Python"; Status = "WARN"
                Detail = ("بايثون " + $pythonStatus.Version + " موجود لكن pip لا يعمل.")
                Hint = "اضغط «إصلاح pip» أو «تثبيت Python تلقائيًا» — تُصلَح أداة pip بلا إعادة تثبيت."
                Link = ""
            }
        }
    } elseif ($pythonStatus.Found) {
        $items += [pscustomobject]@{
            Name = "Python"; Status = "FAIL"
            Detail = ("الموجود بايثون " + $pythonStatus.Version + " وهو أقدم من " + $pythonMinimum + ".")
            Hint = ("اضغط «تثبيت Python تلقائيًا»: ينزّل " + $script:PythonInstallerVersion + " ويثبّتها بصمت إلى جانب القديمة بلا صلاحيات مسؤول.")
            Link = ""
        }
    } else {
        $items += [pscustomobject]@{
            Name = "Python"; Status = "FAIL"
            Detail = "بايثون غير مثبت على هذا الجهاز."
            Hint = "اضغط «تثبيت Python تلقائيًا» — تنزيل وتثبيت صامت بلا أي خطوة يدوية."
            Link = $script:DownloadLinks.Python
        }
    }

    # حزم بايثون (Django) — لا معنى لفحصها بلا بايثون
    if ($pythonStatus.Found) {
        $djangoCheck = Invoke-Process -FilePath $pythonStatus.Path -Arguments @("-c", "import django;print(django.get_version())") -TimeoutSec 60
        if ($djangoCheck.ExitCode -eq 0) {
            $items += [pscustomobject]@{ Name = "حزم البرنامج"; Status = "OK"; Detail = ("Django " + ($djangoCheck.Output).Trim()); Hint = ""; Link = "" }
        } else {
            $items += [pscustomobject]@{
                Name = "حزم البرنامج"; Status = "FAIL"
                Detail = "حزم بايثون غير مثبتة (Django غير موجود)."
                Hint = "اضغط «تثبيت متطلبات بايثون»."
                Link = ""
            }
        }
    }

    # PostgreSQL — لا يُثبَّت تلقائيًا: يُستخدم الموجود أو يُضبط خادم آخر
    $postgres = Get-PostgresLocalStatus -AppRoot $appRoot
    if ($postgres.Decision.Action -eq "Remote") {
        $items += [pscustomobject]@{
            Name = "PostgreSQL"; Status = "OK"
            Detail = ("خادم آخر: " + $postgres.Target.HostName + ":" + $postgres.Target.Port + "/" + $postgres.Target.Database + " — لا تثبيت على هذا الجهاز.")
            Hint = ""
            Link = ""
        }
    } elseif ($postgres.Decision.Action -eq "Use") {
        $serviceText = "الخدمة متوقفة."
        if ($postgres.ServiceRunning) { $serviceText = "الخدمة تعمل: " + $postgres.ServiceName }
        $items += [pscustomobject]@{
            Name = "PostgreSQL"; Status = $(if ($postgres.ServiceRunning) { "OK" } else { "WARN" })
            Detail = ("PostgreSQL " + $postgres.Major + " — " + $serviceText + " — المنفذ " + $postgres.Port + " — " + $postgres.BinDir)
            Hint = $(if ($postgres.ServiceRunning) { "" } else { "اضغط «تشغيل خدمة PostgreSQL» في تبويب الحالة." })
            Link = ""
        }
    } else {
        $items += [pscustomobject]@{
            Name = "PostgreSQL"; Status = "FAIL"
            Detail = $postgres.Decision.Reason
            Hint = ("نزّل المباشر: " + $postgres.Download.DirectUrl + " — أو اضبط خادمًا آخر من تبويب «المتطلبات والتثبيت».")
            Link = $postgres.Download.PageUrl
        }
    }

    # Django فعليًا: استيراد حقيقي داخل بايثون البرنامج، لا مجرد وجود بايثون.
    if ($pythonStatus.Found -and $pythonStatus.PipOk -and $appRoot) {
        try {
            $djangoStatus = Get-DjangoImportStatus -AppRoot $appRoot
            if ($djangoStatus.Ok) {
                $items += [pscustomobject]@{ Name = "Django"; Status = "OK"; Detail = $djangoStatus.Message; Hint = ""; Link = "" }
            } else {
                $items += [pscustomobject]@{
                    Name = "Django"; Status = "FAIL"
                    Detail = $djangoStatus.Message
                    Hint = "اضغط «إعداد كامل بضغطة واحدة» — يثبّت مكتبات requirements.txt تلقائيًا ثم يتحقق مرة أخرى."
                    Link = ""
                }
            }
        } catch {
            $items += [pscustomobject]@{ Name = "Django"; Status = "WARN"; Detail = ("تعذّر فحص استيراد Django: " + $_.Exception.Message); Hint = "اضغط «إعداد كامل بضغطة واحدة»."; Link = "" }
        }
    }

    # Node.js (لبناء الواجهة فقط) — يُثبَّت تلقائيًا إن كان مطلوبًا وناقصًا
    $nodeStatus = Get-NodeRuntimeStatus
    $frontendBuilt = $false
    if ($appRoot) { $frontendBuilt = Test-FrontendBuilt -AppRoot $appRoot }
    if ($nodeStatus.Found -and (Test-VersionAtLeast $nodeStatus.Version $script:MinimumNodeVersion)) {
        $items += [pscustomobject]@{ Name = "Node.js"; Status = "OK"; Detail = ("Node.js " + $nodeStatus.Version + " — npm: " + $nodeStatus.NpmPath); Hint = ""; Link = "" }
    } elseif ($nodeStatus.Found) {
        $items += [pscustomobject]@{
            Name = "Node.js"; Status = $(if ($frontendBuilt) { "WARN" } else { "FAIL" })
            Detail = ("Node قديم (" + $nodeStatus.Version + ") — محتاج " + $script:MinimumNodeVersion + " أو أحدث.")
            Hint = $(if ($frontendBuilt) { "الواجهة مبنية بالفعل — لا حاجة إليه الآن، يُحدَّث فقط لإعادة البناء." } else { "اضغط «تثبيت Node.js تلقائيًا»، أو ضع مجلد frontend\dist جاهزًا وتخطَّ البناء كله." })
            Link = ""
        }
    } elseif ($frontendBuilt) {
        $items += [pscustomobject]@{ Name = "Node.js"; Status = "OK"; Detail = "غير مثبت، لكن الواجهة مبنية وجاهزة — لا حاجة إليه."; Hint = ""; Link = "" }
    } else {
        $items += [pscustomobject]@{
            Name = "Node.js"; Status = "FAIL"
            Detail = "غير مثبت والواجهة غير مبنية."
            Hint = "اضغط «تثبيت Node.js تلقائيًا» ثم «بناء الواجهة»."
            Link = $script:DownloadLinks.Node
        }
    }

    if ($appRoot) {
        $items += [pscustomobject]@{
            Name = "الواجهة المبنية"; Status = $(if ($frontendBuilt) { "OK" } else { "FAIL" })
            Detail = $(if ($frontendBuilt) { "الواجهة موجودة — تخطي البناء (frontend\dist\index.html)." } else { "frontend\dist غير موجود — البرنامج لا يفتح بلا بناء الواجهة." })
            Hint = $(if ($frontendBuilt) { "" } else { "ضع مجلد frontend\dist جاهزًا (بلا Node إطلاقًا)، أو اضغط «بناء الواجهة» بعد تثبيت Node " + $script:MinimumNodeVersion + " أو أحدث." })
            Link = ""
        }
        $envPath = Get-EnvFilePath -AppRoot $appRoot
        $envExists = Test-Path -LiteralPath $envPath -PathType Leaf
        $items += [pscustomobject]@{
            Name = "ملف الإعداد .env"; Status = $(if ($envExists) { "OK" } else { "WARN" })
            Detail = $(if ($envExists) { "موجود: " + $envPath } else { "غير موجود — لم يُنفّذ الإعداد الأول بعد." })
            Hint = $(if ($envExists) { "" } else { "شغّل «الإعداد الأول» من الأداة." })
            Link = ""
        }
    }

    return $items
}

function Test-PlaceholderSecret {
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $true }
    return ($Value -in @("change-me-to-a-long-random-secret", "dev-only-insecure-key-change-me", "erp-secret"))
}

function Initialize-ErpInstallation {
    <#
      الإعداد الأول كاملًا: دور + قاعدة + مفاتيح + .env + ترحيلات (+ حساب مدير).
      لا يلمس قاعدة موجودة ولا يكتب فوق .env موجود.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$AdminPassword,
        [string]$AdminUser = "postgres",
        [string]$DatabaseName = "erp_v3",
        [string]$RoleName = "erp",
        [switch]$CreateSuperuser,
        [string]$SuperuserName = "owner",
        [string]$SuperuserEmail = "owner@localhost",
        [string]$SuperuserPassword,
        [switch]$BuildFrontend,
        [scriptblock]$OnLine
    )
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $appRoot = Get-AppRoot
    $envPath = Get-EnvFilePath -AppRoot $appRoot
    if (Test-Path -LiteralPath $envPath -PathType Leaf) {
        throw "هذا الجهاز مُعدّ بالفعل (.env موجود). استخدم «فحص» أو «إصلاح/ترقية» بدلًا من الإعداد الأول."
    }
    if (-not (Test-PgName $DatabaseName)) { throw "اسم قاعدة البيانات غير صالح: حروف إنجليزية وأرقام وشرطة سفلية، ويبدأ بحرف (3 أحرف على الأقل)." }
    if (-not (Test-PgName $RoleName)) { throw "اسم مستخدم قاعدة البيانات غير صالح." }

    Say "الخطوة 1 من 7: اكتشاف PostgreSQL على هذا الجهاز ..."
    # المنفذ من التثبيت الموجود فعليًا (قد لا يكون 5432) — الاكتشاف قبل اختبار كلمة السر،
    # وإلا رُفضت كلمة السر الصحيحة لمجرد أن الخادم على منفذ آخر.
    $localPostgres = Get-PostgresLocalStatus
    $pgPort = 5432
    if ($localPostgres.Port -gt 0) { $pgPort = $localPostgres.Port }
    Set-PgEndpoint -Port $pgPort
    Set-PgAdminCredential -Password $AdminPassword -User $AdminUser
    if (-not (Test-PgAdminCredential)) {
        Clear-PgAdminCredential
        $endpoint = Get-PgEndpoint
        throw ("كلمة سر مدير PostgreSQL غير صحيحة — جرّبنا المستخدم «" + $AdminUser + "» على " + $endpoint.HostName + ":" + $endpoint.Port + ". اكتب كلمة السر التي اخترتها وقت تثبيت PostgreSQL، لا كلمة سر ويندوز ولا كلمة سر مستخدم البرنامج. وإن كان مدير قاعدتك باسم آخر، غيّره في الإعدادات.")
    }
    $version = Assert-PgVersionSupported
    Say ("PostgreSQL " + $version + " جاهز على المنفذ " + $pgPort + ".")

    # 1) الدور
    $rolePassword = New-StrongPassword -Length 28
    $roleExists = Invoke-Psql -Sql ("SELECT 1 FROM pg_roles WHERE rolname = " + (Quote-PgLiteral $RoleName) + ";") -Quiet
    if ([string]::IsNullOrWhiteSpace($roleExists)) {
        $null = New-PgRole -Name $RoleName -Password $rolePassword -CanCreateDatabase
        Say ("أُنشئ مستخدم قاعدة البيانات: " + $RoleName)
    } else {
        Set-PgRolePassword -Name $RoleName -Password $rolePassword
        $null = Invoke-Psql -Sql ("ALTER ROLE " + (Quote-PgIdentifier $RoleName) + " CREATEDB LOGIN;")
        Say ("المستخدم " + $RoleName + " موجود من محاولة سابقة — حُدّثت كلمته.")
    }

    # 2) القاعدة
    $dbExists = Invoke-Psql -Sql ("SELECT 1 FROM pg_database WHERE datname = " + (Quote-PgLiteral $DatabaseName) + ";") -Quiet
    $databaseExisted = -not [string]::IsNullOrWhiteSpace($dbExists)
    if (-not $databaseExisted) {
        $null = New-PgDatabase -Name $DatabaseName -Owner $RoleName
        Say ("أُنشئت قاعدة البيانات: " + $DatabaseName)
    } else {
        Say ("قاعدة البيانات " + $DatabaseName + " موجودة — لن تُمسح بياناتها.")
    }

    # 3) المفاتيح وملف البيئة
    Say "الخطوة 3 من 7: توليد المفاتيح وكتابة .env ..."
    $secretKey = New-UrlSafeSecret -Bytes 50
    $fieldKey = New-FernetKey
    $backupKey = New-FernetKey
    while ($backupKey -eq $fieldKey -or $backupKey -eq $secretKey) { $backupKey = New-FernetKey }
    $values = [ordered]@{
        POSTGRES_USER                  = $RoleName
        POSTGRES_PASSWORD              = $rolePassword
        POSTGRES_DB                    = $DatabaseName
        POSTGRES_PORT                  = [string]$pgPort
        SECRET_KEY                     = $secretKey
        FIELD_ENCRYPTION_KEY           = $fieldKey
        BACKUP_ENCRYPTION_KEY          = $backupKey
        BACKUP_ENCRYPTION_KEY_PREVIOUS = ""
        BACKUP_SECONDARY_ROOT          = ""
        DEBUG                          = "true"
        # كوكي CSRF والجلسة: بلا SameSite=Lax يرفضها المتصفح لأن القيمة
        # الافتراضية مع CORS صريحة تصبح None، وNone بلا Secure لا تُخزَّن على HTTP.
        SESSION_COOKIE_SAMESITE        = "Lax"
        SECURE_COOKIES                 = "false"
        DATABASE_URL                   = (New-DatabaseUrl -User $RoleName -Password $rolePassword -Port $pgPort -Database $DatabaseName)
        ALLOWED_HOSTS                  = "localhost,127.0.0.1"
        CORS_ALLOWED_ORIGINS           = "http://localhost:5173"
        EMAIL_HOST                     = "smtp.gmail.com"
        EMAIL_PORT                     = "587"
        EMAIL_HOST_USER                = ""
        EMAIL_HOST_PASSWORD            = ""
        EMAIL_USE_TLS                  = "true"
        EMAIL_USE_SSL                  = "false"
        DEFAULT_FROM_EMAIL             = "erp@example.com"
    }
    $template = Join-Path $appRoot ".env.example"
    if (Test-Path -LiteralPath $template -PathType Leaf) {
        # نبدأ من القالب لتبقى التعليقات التوضيحية كما هي، ثم نضع القيم
        Copy-Item -LiteralPath $template -Destination $envPath -Force
        Set-EnvValues -Path $envPath -Values $values
    } else {
        Set-EnvValues -Path $envPath -Values $values
    }
    Protect-SecretFile -Path $envPath
    Say ("كُتب ملف الإعداد: " + $envPath)
    Say "احفظ نسخة من مفتاح النسخ الاحتياطي في مكان آمن خارج الجهاز (بدونه لا تُستعاد النسخ القديمة)."

    # 4) الترحيلات — نسخة أمان أولًا لو القاعدة كانت موجودة قبل هذا الإعداد
    if ($databaseExisted) {
        Say "قاعدة البيانات موجودة مسبقًا — نأخذ نسخة أمان قبل الترحيلات."
        $safetyCopy = New-ErpBackup -Database $DatabaseName -OnLine $OnLine
        Say ("نسخة الأمان محفوظة: " + $safetyCopy)
    }
    Say "تجهيز جداول قاعدة البيانات (migrate) ..."
    $migrate = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine $OnLine -TimeoutSec 3600
    if ($null -eq $migrate) {
        Say "لم يرجع أمر الترحيل أي نتيجة."
        throw "لم يرجع أمر الترحيل أي نتيجة. الملفات والمفاتيح محفوظة — راجع السجل وأعد المحاولة."
    }
    Say ("انتهى أمر الترحيل بكود " + $migrate.ExitCode + ".")
    if ($migrate.ExitCode -ne 0) {
        throw "فشل تجهيز الجداول. الملفات والمفاتيح محفوظة — أعد المحاولة بعد مراجعة السجل."
    }
    Say "جداول قاعدة البيانات جاهزة."

    # 5) حساب مدير (اختياري)
    if ($CreateSuperuser) {
        if ([string]::IsNullOrWhiteSpace($SuperuserPassword)) { throw "كلمة سر حساب المدير مطلوبة." }
        Say ("إنشاء حساب مدير النظام: " + $SuperuserName + " ...")
        $env = Get-ErpEnvironment
        $env["DJANGO_SUPERUSER_USERNAME"] = $SuperuserName
        $env["DJANGO_SUPERUSER_EMAIL"] = $SuperuserEmail
        $env["DJANGO_SUPERUSER_PASSWORD"] = $SuperuserPassword
        $appBackend = Join-Path $appRoot "backend"
        $python = Get-PythonExe
        $result = Invoke-Process -FilePath $python -Arguments @("manage.py", "createsuperuser", "--noinput") -WorkingDirectory $appBackend -Environment $env -TimeoutSec 300
        if ($null -eq $result) {
            Say "لم يرجع أمر إنشاء حساب المدير أي نتيجة — تخطّي الحساب."
            $result = [pscustomobject]@{ ExitCode = -1; Output = ""; Error = "لا نتيجة من الأمر." }
        }
        if ($result.ExitCode -ne 0) {
            $detail = ($result.Error + " " + $result.Output).Trim()
            if ($detail -match "already exists") {
                Say "حساب بهذا الاسم موجود بالفعل — لم يُنشأ حساب جديد."
            } else {
                Say ("تعذّر إنشاء حساب المدير: " + $detail)
            }
        } else {
            Say ("حساب المدير " + $SuperuserName + " جاهز (للدخول إلى /admin/ وإدارة النظام).")
        }
    }

    # 6) الواجهة
    if ($BuildFrontend) {
        if (-not (Test-FrontendBuilt -AppRoot $appRoot)) {
            Say "بناء الواجهة ..."
            Build-ErpFrontend -OnLine $OnLine
        }
    }

    # 7) فحص أخير
    Say "الخطوة 7 من 7: فحص الاتصال بقاعدة البيانات بالحساب الجديد ..."
    $check = Test-PgAppConnection -Database $DatabaseName -User $RoleName -Password $rolePassword
    if ($null -eq $check) { throw "لم يرجع فحص الاتصال بقاعدة البيانات أي نتيجة. الملفات والمفاتيح محفوظة — راجع السجل." }
    if (-not $check.Ok) { throw ("قاعدة البيانات أُنشئت لكن الاتصال بها فشل: " + $check.Error) }
    # نسخة تلقائية يومية: مفعّلة افتراضيًا، وقابلة للإلغاء من الأداة في أي وقت
    if ($env:OS -eq "Windows_NT") {
        try {
            $schedule = Install-ErpBackupSchedule -OnLine $OnLine
            if ($schedule.Ok) {
                Say "هيتم تثبيت نسخة احتياطية تلقائية كل يوم — تقدر تلغيها من هنا في أي وقت."
            } else {
                Say ("تنبيه: لم تُثبَّت النسخة التلقائية — " + $schedule.Message)
            }
        } catch {
            Say ("تنبيه: تعذّر تثبيت النسخة التلقائية — " + $_.Exception.Message)
        }
    } else {
        Say "النسخة التلقائية متاحة على ويندوز فقط — على هذا النظام خُد النسخ يدويًا."
    }
    Say "الإعداد الأول اكتمل بنجاح."
    return [pscustomobject]@{
        Database      = $DatabaseName
        Role          = $RoleName
        EnvPath       = $envPath
        BackupKey     = $backupKey
        ServerVersion = $check.ServerVersion
        Tables        = $check.Tables
    }
}

function Install-ErpPythonRequirements {
    <# تثبيت حزم بايثون المطلوبة (requirements.txt) داخل بيئة البرنامج #>
    param([scriptblock]$OnLine, [int]$TimeoutSec = 3600)
    $appRoot = Get-AppRoot
    $python = Get-PythonExe
    if (-not $python) { throw "بايثون غير مثبت — ثبّته أولًا من " + $script:DownloadLinks.Python }
    $requirements = Join-Path $appRoot "requirements.txt"
    if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) { throw "ملف requirements.txt غير موجود في مجلد البرنامج." }
    if ($OnLine) { & $OnLine "تثبيت حزم بايثون ..." }
    $result = Invoke-ProcessLive -FilePath $python -Arguments @("-m", "pip", "install", "--upgrade", "pip") -OnLine $OnLine -TimeoutSec $TimeoutSec
    $result = Invoke-ProcessLive -FilePath $python -Arguments @("-m", "pip", "install", "-r", $requirements) -WorkingDirectory $appRoot -OnLine $OnLine -TimeoutSec $TimeoutSec
    if ($result.ExitCode -ne 0) { throw "فشل تثبيت الحزم — راجع السجل أعلاه." }
    if ($OnLine) { & $OnLine "تم تثبيت حزم بايثون." }
    Write-ToolkitLog "ثُبّتت حزم بايثون من requirements.txt"
}
