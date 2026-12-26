#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : الفحص الشامل (التشخيص)
# كل فحص يعيد: الاسم، الحالة (OK/WARN/FAIL)، التفصيل، وما يجب فعله.
# ============================================================================

function Get-ErpDoctorReport {
    param([scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text } }
    $results = @()
    function Add-Check([string]$Name, [string]$Status, [string]$Detail, [string]$Hint = "") {
        $script:__doctorResults += [pscustomobject]@{ Check = $Name; Status = $Status; Detail = $Detail; Hint = $Hint }
    }
    $script:__doctorResults = @()

    # 1) مجلد البرنامج
    try {
        $appRoot = Get-AppRoot
        Add-Check "مجلد البرنامج" "OK" $appRoot
    } catch {
        Add-Check "مجلد البرنامج" "FAIL" $_.Exception.Message "ضع مجلد tools\owner-toolkit داخل مجلد ERP-v3."
        return $script:__doctorResults
    }

    # 2) بايثون وحزمه
    $python = Get-PythonExe
    if (-not $python) {
        Add-Check "بايثون" "FAIL" "غير مثبت." ("ثبّت Python 3.12+ من " + $script:DownloadLinks.Python)
    } else {
        $version = Invoke-Process -FilePath $python -Arguments @("-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])") -TimeoutSec 30
        $django = Invoke-Process -FilePath $python -Arguments @("-c", "import django;print(django.get_version())") -TimeoutSec 60
        if ($django.ExitCode -eq 0) {
            Add-Check "بايثون" "OK" ("بايثون " + ($version.Output).Trim() + " — Django " + ($django.Output).Trim())
        } else {
            Add-Check "بايثون" "FAIL" ("بايثون " + ($version.Output).Trim() + " بلا حزم البرنامج (Django غير موجود).") "اضغط «تثبيت متطلبات بايثون»."
        }
    }

    # 3) PostgreSQL
    $tools = Get-PgTools
    $services = Get-PgService
    if (-not $tools) {
        Add-Check "PostgreSQL" "FAIL" "أدوات PostgreSQL غير موجودة." ("ثبّت PostgreSQL 19 من " + $script:DownloadLinks.PostgreSQL)
    } else {
        $running = @($services | Where-Object { $_.Status -eq "Running" })
        if ($running.Count -gt 0) {
            Add-Check "خدمة PostgreSQL" "OK" (($running | ForEach-Object { $_.Name }) -join ", ")
        } else {
            Add-Check "خدمة PostgreSQL" "FAIL" "لا خدمة تعمل." "اضغط «تشغيل خدمة PostgreSQL» أو ابدأها من services.msc."
        }
        Add-Check "أدوات PostgreSQL" "OK" ("psql من: " + $tools.BinDir + " (الإصدار " + $tools.Version + ")")
    }

    # 4) ملف الإعداد
    $envPath = Get-EnvFilePath -AppRoot $appRoot
    $envValues = Read-EnvFile -Path $envPath
    if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
        Add-Check "ملف الإعداد .env" "FAIL" "غير موجود." "شغّل «الإعداد الأول»."
    } else {
        Add-Check "ملف الإعداد .env" "OK" $envPath
        if (Test-PlaceholderSecret $envValues["SECRET_KEY"]) {
            Add-Check "SECRET_KEY" "FAIL" "قيمة ناقصة أو نائبة." "أعد الإعداد الأول أو ضع مفتاحًا عشوائيًا."
        } else {
            Add-Check "SECRET_KEY" "OK" ("مضبوط (" + $envValues["SECRET_KEY"].Length + " حرفًا)")
        }
        if (Test-PlaceholderSecret $envValues["BACKUP_ENCRYPTION_KEY"]) {
            Add-Check "مفتاح تشفير النسخ" "FAIL" "غير مضبوط — لا يمكن أخذ نسخة احتياطية." "أعد الإعداد الأول لتوليد المفتاح."
        } else {
            Add-Check "مفتاح تشفير النسخ" "OK" "مضبوط."
        }
        if ([string]::IsNullOrWhiteSpace($envValues["FIELD_ENCRYPTION_KEY"])) {
            Add-Check "مفتاح تشفير الحقول" "WARN" "غير مضبوط — سيُشتق من SECRET_KEY (تغييره لاحقًا يفقد قراءة البيانات المشفرة)." "أعد الإعداد الأول لتوليده مرة واحدة وثباته."
        } else {
            Add-Check "مفتاح تشفير الحقول" "OK" "مضبوط."
        }
        if ([string]::IsNullOrWhiteSpace($envValues["DATABASE_URL"])) {
            Add-Check "DATABASE_URL" "FAIL" "غير مضبوط." "أعد الإعداد الأول أو بدّل القاعدة من «قاعدة البيانات»."
        }
    }

    # 5) اتصال قاعدة البيانات
    $dbOk = $false
    $dbName = ""
    # بيانات الاتصال من مصدر واحد (Get-EnvDatabaseConnection): كلمة السر تحترم
    # تجاوز POSTGRES_PASSWORD/DB_PASSWORD مثل settings.py، فلا يفشل التشخيص
    # على تثبيت سليم كلمة سره فيها @ أو :
    $dbConnection = Get-EnvDatabaseConnection -AppRoot $appRoot
    if ($dbConnection.Name) {
        try {
            $dbName = $dbConnection.Name
            $check = Test-PgAppConnection -Database $dbConnection.Name -User $dbConnection.User -Password $dbConnection.Password -HostName $dbConnection.HostName -Port $dbConnection.Port
            if ($check.Ok) {
                $dbOk = $true
                Add-Check "اتصال قاعدة البيانات" "OK" ("قاعدة " + $check.Database + " — PostgreSQL " + $check.ServerVersion + " — " + $check.Size + " — " + $check.Tables + " جدولًا")
                $serverMajor = 0
                if ("$($check.ServerVersion)" -match '^(\d+)') { $serverMajor = [int]$Matches[1] }
                if ($serverMajor -gt 0 -and $serverMajor -lt 19) {
                    Add-Check "إصدار PostgreSQL" "FAIL" ("الخادم " + $check.ServerVersion + " والبرنامج يحتاج 19.") ("ثبّت PostgreSQL 19 من " + $script:DownloadLinks.PostgreSQL)
                } else {
                    Add-Check "إصدار PostgreSQL" "OK" ([string]$check.ServerVersion)
                }
                if (-not $check.HasMigrations) {
                    Add-Check "جداول البرنامج" "FAIL" "لا يوجد سجل ترحيلات — الجداول غير مجهزة." "شغّل «إصلاح/ترقية (migrate)»."
                }
            } else {
                Add-Check "اتصال قاعدة البيانات" "FAIL" $check.Error "تأكد أن القاعدة والدور موجودان، أو أعد الإعداد الأول."
            }
        } catch {
            Add-Check "اتصال قاعدة البيانات" "FAIL" $_.Exception.Message ""
        }
    }

    # 6) الترحيلات المعلّقة
    if ($dbOk -and $python) {
        $migrateCheck = Invoke-ErpManage -Arguments @("migrate", "--check", "--noinput") -TimeoutSec 180
        if ($migrateCheck.ExitCode -eq 0) {
            Add-Check "الترحيلات" "OK" "كل ترحيلات البرنامج مطبَّقة."
        } else {
            Add-Check "الترحيلات" "WARN" "توجد ترحيلات غير مطبَّقة." "شغّل «إصلاح/ترقية» (يأخذ نسخة احتياطية قبل الترقية)."
        }
    }

    # 7) تشفير النسخ
    $crypto = Test-BackupEncryptionKey
    if ($crypto.Ok) { Add-Check "تشفير النسخ الاحتياطي" "OK" $crypto.Detail }
    else { Add-Check "تشفير النسخ الاحتياطي" "FAIL" $crypto.Detail "تأكد من BACKUP_ENCRYPTION_KEY في .env." }

    # 8) الواجهة
    if (Test-FrontendBuilt -AppRoot $appRoot) {
        Add-Check "الواجهة المبنية" "OK" "frontend\dist جاهز."
    } else {
        Add-Check "الواجهة المبنية" "FAIL" "frontend\dist غير موجود." "اضغط «بناء الواجهة» (يحتاج Node.js)."
    }

    # 9) المنافذ
    $config = Get-ToolkitConfig
    $backendState = Get-ErpProcessState -Name "backend"
    $frontendState = Get-ErpProcessState -Name "frontend"
    $backendFree = Test-PortFree -Port $config.BackendPort -BindAddress "127.0.0.1"
    if ($backendState) { Add-Check ("منفذ الخلفية " + $config.BackendPort) "OK" "مستخدم بواسطة البرنامج (pid " + $backendState.pid + ")." }
    elseif ($backendFree) { Add-Check ("منفذ الخلفية " + $config.BackendPort) "OK" "حر." }
    else { Add-Check ("منفذ الخلفية " + $config.BackendPort) "FAIL" "مشغول بعملية أخرى." "أغلق العملية أو غيّر المنفذ من الإعدادات." }
    $frontendFree = Test-PortFree -Port $config.FrontendPort -BindAddress $config.BindAddress
    if ($frontendState) { Add-Check ("منفذ الواجهة " + $config.FrontendPort) "OK" "مستخدم بواسطة البرنامج (pid " + $frontendState.pid + ")." }
    elseif ($frontendFree) { Add-Check ("منفذ الواجهة " + $config.FrontendPort) "OK" "حر." }
    else { Add-Check ("منفذ الواجهة " + $config.FrontendPort) "FAIL" "مشغول بعملية أخرى." "أغلق العملية أو غيّر المنفذ من الإعدادات." }

    # 10) المساحة ومجلد النسخ
    try {
        $drive = New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($appRoot))
        $free = $drive.AvailableFreeSpace
        $status = if ($free -lt 2GB) { "WARN" } else { "OK" }
        Add-Check "مساحة القرص" $status (Format-FileSize $free + " متاحة على " + $drive.Name) $(if ($status -eq "WARN") { "المساحة قليلة لقاعدة بيانات ونسخ احتياطية." } else { "" })
    } catch {
        Add-Check "مساحة القرص" "WARN" ("تعذّر القراءة: " + $_.Exception.Message)
    }
    $backupDir = Get-BackupDirectory
    try {
        if (-not (Test-Path -LiteralPath $backupDir -PathType Container)) { New-Item -ItemType Directory -Force -Path $backupDir | Out-Null }
        $probe = Join-Path $backupDir (".write-test-" + [guid]::NewGuid().ToString("N"))
        Set-Content -LiteralPath $probe -Value "test" -Encoding UTF8
        Remove-Item -LiteralPath $probe -Force
        Add-Check "مجلد النسخ الاحتياطي" "OK" $backupDir
    } catch {
        Add-Check "مجلد النسخ الاحتياطي" "FAIL" ("غير قابل للكتابة: " + $backupDir + " — " + $_.Exception.Message) "اختر مجلدًا آخر من «النسخ الاحتياطي»."
    }

    # 11) حالة التشغيل
    $status = Get-ErpStatus
    if ($status.BackendRunning -and $status.FrontendRunning) {
        Add-Check "حالة التشغيل" "OK" ("البرنامج يعمل على " + $status.Url)
    } elseif ($status.BackendRunning -or $status.FrontendRunning) {
        Add-Check "حالة التشغيل" "WARN" "جزء من البرنامج يعمل فقط." "أوقف ثم شغّل من «الحالة والتشغيل»."
    } else {
        Add-Check "حالة التشغيل" "OK" "البرنامج متوقف الآن (طبيعي إن لم تكن تستخدمه)."
    }

    return $script:__doctorResults
}
