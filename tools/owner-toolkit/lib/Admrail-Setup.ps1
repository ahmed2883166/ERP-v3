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
    $items = @()

    # بايثون
    $python = Get-PythonExe
    if ($python) {
        $versionResult = Invoke-Process -FilePath $python -Arguments @("-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])") -TimeoutSec 30
        $version = ($versionResult.Output).Trim()
        $djangoCheck = Invoke-Process -FilePath $python -Arguments @("-c", "import django;print(django.get_version())") -TimeoutSec 60
        if ($djangoCheck.ExitCode -eq 0) {
            $items += [pscustomobject]@{
                Name = "Python"; Status = "OK"
                Detail = ("بايثون " + $version + " — Django " + ($djangoCheck.Output).Trim())
                Hint = ""; Link = ""
            }
        } else {
            $items += [pscustomobject]@{
                Name = "Python"; Status = "FAIL"
                Detail = ("بايثون " + $version + " موجود لكن حزم البرنامج غير مثبتة (Django غير موجود).")
                Hint = "نفّذ تثبيت المتطلبات من الأداة (زر «تثبيت متطلبات بايثون»)."
                Link = ""
            }
        }
    } else {
        $items += [pscustomobject]@{
            Name = "Python"; Status = "FAIL"
            Detail = "بايثون غير مثبت على هذا الجهاز."
            Hint = "ثبّت Python 3.12 أو أحدث (علّم على Add python.exe to PATH أثناء التثبيت)."
            Link = $script:DownloadLinks.Python
        }
    }

    # PostgreSQL
    $installs = Get-PostgresInstalls
    $tools = Get-PgTools
    $services = Get-PgService
    if ($installs.Count -eq 0 -and -not $tools) {
        $items += [pscustomobject]@{
            Name = "PostgreSQL"; Status = "FAIL"
            Detail = "PostgreSQL غير مثبت (لا يوجد psql)."
            Hint = "ثبّت PostgreSQL 19 مع Command Line Tools."
            Link = $script:DownloadLinks.PostgreSQL
        }
    } else {
        $names = ($installs | ForEach-Object { $_.Name }) -join ", "
        if (-not $names) { $names = "من PATH" }
        $running = @($services | Where-Object { $_.Status -eq "Running" })
        $serviceText = if ($running.Count -gt 0) { "الخدمة تعمل: " + (($running | ForEach-Object { $_.Name }) -join ", ") } else { "لا توجد خدمة PostgreSQL تعمل." }
        $items += [pscustomobject]@{
            Name = "PostgreSQL"; Status = $(if ($running.Count -gt 0) { "OK" } else { "WARN" })
            Detail = ("مثبّت: " + $names + " — " + $serviceText)
            Hint = $(if ($running.Count -gt 0) { "" } else { "شغّل خدمة PostgreSQL من الأداة أو من services.msc." })
            Link = ""
        }
    }

    # Node.js (لبناء الواجهة فقط)
    $npm = Get-Command "npm.cmd" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npm) { $npm = Get-Command "npm" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    $frontendBuilt = $false
    if ($appRoot) { $frontendBuilt = Test-FrontendBuilt -AppRoot $appRoot }
    if ($npm) {
        $items += [pscustomobject]@{ Name = "Node.js"; Status = "OK"; Detail = "npm موجود — يمكن بناء الواجهة من الأداة."; Hint = ""; Link = "" }
    } elseif ($frontendBuilt) {
        $items += [pscustomobject]@{ Name = "Node.js"; Status = "OK"; Detail = "npm غير مثبت، لكن الواجهة مبنية وجاهزة — لا حاجة إليه."; Hint = ""; Link = "" }
    } else {
        $items += [pscustomobject]@{
            Name = "Node.js"; Status = "FAIL"
            Detail = "npm غير مثبت والواجهة غير مبنية."
            Hint = "ثبّت Node.js LTS ثم اضغط «بناء الواجهة»."
            Link = $script:DownloadLinks.Node
        }
    }

    if ($appRoot) {
        $items += [pscustomobject]@{
            Name = "الواجهة المبنية"; Status = $(if ($frontendBuilt) { "OK" } else { "FAIL" })
            Detail = $(if ($frontendBuilt) { "frontend\dist\index.html موجود." } else { "frontend\dist غير موجود — البرنامج لا يفتح بلا بناء الواجهة." })
            Hint = $(if ($frontendBuilt) { "" } else { "اضغط «بناء الواجهة» (يحتاج Node.js)." })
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

    Say "التحقق من PostgreSQL ..."
    Set-PgAdminCredential -Password $AdminPassword
    if (-not (Test-PgAdminCredential)) {
        Clear-PgAdminCredential
        throw "كلمة سر مدير PostgreSQL غير صحيحة (المستخدم postgres). جرّب مرة أخرى."
    }
    $version = Assert-PgVersionSupported
    Say ("PostgreSQL " + $version + " جاهز.")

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
    if ([string]::IsNullOrWhiteSpace($dbExists)) {
        $null = New-PgDatabase -Name $DatabaseName -Owner $RoleName
        Say ("أُنشئت قاعدة البيانات: " + $DatabaseName)
    } else {
        Say ("قاعدة البيانات " + $DatabaseName + " موجودة — لن تُمسح بياناتها.")
    }

    # 3) المفاتيح وملف البيئة
    Say "توليد المفاتيح وكتابة .env ..."
    $secretKey = New-UrlSafeSecret -Bytes 50
    $fieldKey = New-FernetKey
    $backupKey = New-FernetKey
    while ($backupKey -eq $fieldKey -or $backupKey -eq $secretKey) { $backupKey = New-FernetKey }
    $values = [ordered]@{
        POSTGRES_USER                  = $RoleName
        POSTGRES_PASSWORD              = $rolePassword
        POSTGRES_DB                    = $DatabaseName
        POSTGRES_PORT                  = "5432"
        SECRET_KEY                     = $secretKey
        FIELD_ENCRYPTION_KEY           = $fieldKey
        BACKUP_ENCRYPTION_KEY          = $backupKey
        BACKUP_ENCRYPTION_KEY_PREVIOUS = ""
        BACKUP_SECONDARY_ROOT          = ""
        DEBUG                          = "true"
        DATABASE_URL                   = (New-DatabaseUrl -User $RoleName -Password $rolePassword -Database $DatabaseName)
        ALLOWED_HOSTS                  = "*"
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

    # 4) الترحيلات
    Say "تجهيز جداول قاعدة البيانات (migrate) ..."
    $migrate = Invoke-ErpManage -Arguments @("migrate", "--noinput") -OnLine $OnLine -TimeoutSec 3600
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
    Say "فحص الاتصال بقاعدة البيانات بالحساب الجديد ..."
    $check = Test-PgAppConnection -Database $DatabaseName -User $RoleName -Password $rolePassword
    if (-not $check.Ok) { throw ("قاعدة البيانات أُنشئت لكن الاتصال بها فشل: " + $check.Error) }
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
