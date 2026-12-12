#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : وضع العميل (الحزمة المترجمة بلا سورس)
#
# هذا الملف يُستخدم في اتجاهين:
#   1) داخل الأداة: يُحمَّل بـdot-sourcing مثل بقية lib\ ، فيعطي المالك
#      القدرة على تجربة الحزمة وفحصها.
#   2) داخل الحزمة نفسها: هو نقطة تشغيل البرنامج عند العميل. يُنفَّذ مباشرة
#      من «تشغيل البرنامج.cmd» في system\lib\ ، فيشغّل الملف التنفيذي المترجم
#      على 127.0.0.1 ويفتح المتصفح، بلا بايثون وبلا سورس.
#
# القاعدة: كل ما هو موجود في Common/Postgres/Server يُستخدم كما هو. لا نسخة
# ثانية من منطق .env أو قاعدة البيانات أو المفاتيح هنا.
# ============================================================================

if (-not (Get-Command Get-AppRoot -ErrorAction SilentlyContinue)) {
    $script:ClientLibDir = $PSScriptRoot
    foreach ($name in @("Admrail-Common.ps1", "Admrail-Postgres.ps1", "Admrail-Server.ps1")) {
        $path = Join-Path $script:ClientLibDir $name
        if (Test-Path -LiteralPath $path -PathType Leaf) { . $path }
    }
}

function Get-ClientConfigPath {
    param([string]$Root)
    return (Join-Path $Root "client.json")
}

function Get-ClientConfig {
    <# إعدادات الحزمة: اسم الملف التنفيذي، المنفذ، أوامر التشغيل، الترخيص #>
    param([string]$Root)
    $defaults = [ordered]@{
        exe            = "erp-backend.exe"
        port           = 8000
        serve_args     = @("serve", "--host", "0.0.0.0", "--port", "{port}")
        migrate_args   = @("migrate", "--noinput")
        run_migrations = $true
        license_check  = $true
        db_host        = "127.0.0.1"
        db_port        = 5432
        db_name        = "erp_v3"
        db_user        = "erp"
        db_password    = ""
        pg_bin         = ""
        customer       = ""
    }
    $path = Get-ClientConfigPath -Root $Root
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $stored = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($name in @($defaults.Keys)) {
            $value = $stored.$name
            if ($null -ne $value -and "$value" -ne "") { $defaults[$name] = $value }
        }
    }
    return [pscustomobject]$defaults
}

function Get-ClientEnvPath {
    param([string]$Root)
    return (Get-EnvFilePath -AppRoot $Root)
}

function New-ClientEnvironment {
    <# يكتب .env مرة واحدة عند أول تشغيل: مفاتيح عشوائية + اتصال القاعدة + مسارات #>
    param([string]$Root, $Config, [scriptblock]$OnLine)
    function Say([string]$Text) { if ($OnLine) { & $OnLine $Text }; Write-ToolkitLog $Text }
    $envPath = Get-ClientEnvPath -Root $Root
    if (Test-Path -LiteralPath $envPath -PathType Leaf) { return $envPath }

    $secretKey = New-UrlSafeSecret -Bytes 50
    $fieldKey = New-FernetKey
    $backupKey = New-FernetKey
    while ($backupKey -eq $fieldKey) { $backupKey = New-FernetKey }
    $port = [int]$Config.port
    $origin = "http://127.0.0.1:" + $port
    $values = [ordered]@{
        DEBUG                          = "false"
        SECRET_KEY                     = $secretKey
        FIELD_ENCRYPTION_KEY           = $fieldKey
        BACKUP_ENCRYPTION_KEY          = $backupKey
        BACKUP_ENCRYPTION_KEY_PREVIOUS = ""
        BACKUP_SECONDARY_ROOT          = ""
        DATABASE_URL                   = (New-DatabaseUrl -User $Config.db_user -Password $Config.db_password -Port ([int]$Config.db_port) -Database $Config.db_name)
        ALLOWED_HOSTS                  = "127.0.0.1,localhost"
        CORS_ALLOWED_ORIGINS           = $origin
        CSRF_TRUSTED_ORIGINS           = $origin
        # شبكة المكتب على HTTP: الكوكيز لا تُعلَّم Secure وإلا لا يعمل الدخول.
        # الثمن: الكوكيز تسافر نصًّا صريحًا داخل الشبكة. بلا شهادة TLS لا بديل.
        SECURE_COOKIES                 = "false"
        PG_BIN_DIR                     = [string]$Config.pg_bin
    }
    $template = Join-Path $Root ".env.example"
    if (Test-Path -LiteralPath $template -PathType Leaf) {
        Copy-Item -LiteralPath $template -Destination $envPath -Force
        Set-EnvValues -Path $envPath -Values $values
    } else {
        Set-EnvValues -Path $envPath -Values $values
    }
    Protect-SecretFile -Path $envPath
    $configPath = Get-ClientConfigPath -Root $Root
    if (Test-Path -LiteralPath $configPath -PathType Leaf) { Protect-SecretFile -Path $configPath }
    Say ("كُتب ملف الإعداد: " + $envPath)
    return $envPath
}

function Test-ClientLicense {
    <# فحص الترخيص قبل التشغيل: وجود الملف ثم تاريخ الانتهاء (ISO أو Unix) #>
    param([string]$Root, $Config)
    if (-not $Config.license_check) {
        Write-ToolkitLog "فحص الترخيص متوقف في client.json (نسخة اختبار)." "WARN"
        return $true
    }
    $licenseDir = Join-Path $Root "license"
    $files = @()
    if (Test-Path -LiteralPath $licenseDir -PathType Container) {
        $files = @(Get-ChildItem -LiteralPath $licenseDir -File -ErrorAction SilentlyContinue |
            Where-Object { @(".lic", ".license", ".licence", ".json", ".key") -contains $_.Extension.ToLower() })
    }
    if ($files.Count -eq 0) {
        throw "ملف الترخيص غير موجود في مجلد license. ضع ملف الترخيص الذي وصلك ثم شغّل البرنامج مرة أخرى."
    }
    $expiry = $null
    foreach ($file in $files) {
        try { $json = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        foreach ($name in @("expires_at", "expiry", "expires", "exp", "valid_until", "end_date", "not_after")) {
            if ($json.PSObject.Properties.Name -contains $name -and $json.$name) { $expiry = $json.$name; break }
        }
        if ($expiry) { break }
    }
    if (-not $expiry) {
        Write-ToolkitLog "لم يُقرأ تاريخ انتهاء الترخيص - التحقق النهائي داخل البرنامج." "WARN"
        return $true
    }
    $date = $null
    if ($expiry -is [datetime]) {
        $date = $expiry
    } elseif ("$expiry" -match '^\d{10,13}$') {
        $seconds = [int64]"$expiry"
        if ($seconds -gt 99999999999) { $seconds = [int64]($seconds / 1000) }
        $date = [System.DateTimeOffset]::FromUnixTimeSeconds($seconds).LocalDateTime
    } else {
        try { $date = [datetime]::Parse("$expiry", [System.Globalization.CultureInfo]::InvariantCulture) } catch { $date = $null }
    }
    if (-not $date) { return $true }
    if ($date -lt (Get-Date)) {
        throw ("الترخيص منتهي. آخر يوم كان " + $date.ToString("yyyy-MM-dd") + ". اطلب ترخيصًا جديدًا وضعه في مجلد license.")
    }
    Write-ToolkitLog ("الترخيص ساري حتى " + $date.ToString("yyyy-MM-dd"))
    return $true
}

function Test-ClientDatabase {
    <# اتصال حقيقي بقاعدة البيانات بالحساب المخصص (لا مجرد فحص منفذ) #>
    param($Config)
    Set-PgEndpoint -HostName ([string]$Config.db_host) -Port ([int]$Config.db_port)
    $result = Test-PgAppConnection -Database ([string]$Config.db_name) -User ([string]$Config.db_user) -Password ([string]$Config.db_password)
    if (-not $result.Ok) {
        $detail = [string]$result.Error
        throw ("تعذّر الاتصال بقاعدة البيانات " + $Config.db_host + ":" + $Config.db_port + " - " + $detail + "`n" +
            "تأكد أن PostgreSQL مثبت ويعمل على هذا الجهاز، وأن كلمة السر في client.json صحيحة.`n" +
            "التنزيل الرسمي: https://www.enterprisedb.com/downloads/postgres-postgresql-downloads")
    }
    return $result
}

function Get-ClientUrl {
    param($Config)
    return ("http://127.0.0.1:" + [int]$Config.port + "/")
}

function Start-ErpClient {
    <# تشغيل الحزمة: إعداد، ترخيص، قاعدة بيانات، ترحيلات، خادم، متصفح #>
    param([switch]$Silent, [switch]$NoBrowser, [int]$Port = 0)
    function Say([string]$Text) {
        if (-not $Silent) { Write-Host $Text }
        Write-ToolkitLog $Text
    }
    $root = Get-AppRoot
    if (-not (Test-Path -LiteralPath (Get-ClientConfigPath -Root $root) -PathType Leaf)) {
        throw ("هذا ليس مجلد حزمة عميل (لا يوجد client.json في " + $root + ").")
    }
    $config = Get-ClientConfig -Root $root
    if ($Port -gt 0) { $config.port = $Port }

    foreach ($folder in @("license", "backups", "data\media", "logs")) {
        $path = Join-Path $root $folder
        if (-not (Test-Path -LiteralPath $path -PathType Container)) { New-Item -ItemType Directory -Force -Path $path | Out-Null }
    }

    $existing = Get-ErpProcessState -Name "backend"
    if ($existing) {
        Say ("البرنامج يعمل بالفعل (pid " + $existing.pid + ") على " + (Get-ClientUrl -Config $config))
        if (-not $NoBrowser -and -not $Silent) { Open-ErpBrowser -Url (Get-ClientUrl -Config $config) | Out-Null }
        return
    }

    Say "فحص الإعدادات ..."
    $null = New-ClientEnvironment -Root $root -Config $config -OnLine { param($line) Say $line }
    Say "فحص الترخيص ..."
    $null = Test-ClientLicense -Root $root -Config $config
    Say "فحص قاعدة البيانات ..."
    $null = Test-ClientDatabase -Config $config

    if ($config.run_migrations) {
        Say "تحديث قاعدة البيانات ..."
        $migrate = Invoke-ErpManage -Arguments @($config.migrate_args) -TimeoutSec 1800
        if ($migrate.ExitCode -ne 0) {
            throw ("فشل تحديث قاعدة البيانات (migrate).`n" + (($migrate.Error + " " + $migrate.Output).Trim()))
        }
    }

    Say "تشغيل البرنامج ..."
    Start-ErpBackend -OnLine { param($line) Say $line }
    $url = Get-ClientUrl -Config $config
    Say ("البرنامج يعمل: " + $url)
    if (-not $NoBrowser -and -not $Silent) { Open-ErpBrowser -Url $url | Out-Null }
}

function Stop-ErpClient {
    param([scriptblock]$OnLine)
    Stop-ErpServer -OnLine $OnLine
}

function Get-ClientStatus {
    param([string]$Root)
    if (-not $Root) { $Root = Get-AppRoot }
    $config = Get-ClientConfig -Root $Root
    $envPath = Get-ClientEnvPath -Root $Root
    $state = Get-ErpProcessState -Name "backend"
    $licenseDir = Join-Path $Root "license"
    $licenseFiles = @()
    if (Test-Path -LiteralPath $licenseDir -PathType Container) {
        $licenseFiles = @(Get-ChildItem -LiteralPath $licenseDir -File -ErrorAction SilentlyContinue)
    }
    return [pscustomobject]@{
        Root        = $Root
        Exe         = (Join-Path $Root $config.exe)
        ExeExists   = (Test-Path -LiteralPath (Join-Path $Root $config.exe) -PathType Leaf)
        EnvFile     = (Test-Path -LiteralPath $envPath -PathType Leaf)
        License     = ($licenseFiles.Count -gt 0)
        Running     = [bool]$state
        Pid         = if ($state) { $state.pid } else { $null }
        Url         = (Get-ClientUrl -Config $config)
        Port        = [int]$config.port
        Customer    = [string]$config.customer
    }
}

# ============================ نقطة الدخول عند العميل ============================
if ($MyInvocation.InvocationName -ne ".") {
    $ErrorActionPreference = "Stop"
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    $silent = ($args -contains "/silent") -or ($args -contains "-silent")
    try {
        Start-ErpClient -Silent:$silent -NoBrowser:($args -contains "/nobrowser")
        if (-not $silent) {
            Write-Host ""
            Write-Host "البرنامج يعمل. النافذة دي يمكن إغلاقها، والبرنامج يبقى شغال." -ForegroundColor Green
            Write-Host "للإيقاف: شغّل الملف نفسه مرة أخرى، أو أقفل العملية من مدير المهام." -ForegroundColor DarkGray
            Start-Sleep -Seconds 3
        }
        exit 0
    } catch {
        Write-Host ""
        Write-Host ("تعذّر تشغيل البرنامج: " + $_.Exception.Message) -ForegroundColor Red
        Write-Host ("السجل: " + (Get-ToolkitLogPath)) -ForegroundColor DarkGray
        if (-not $silent) { [void](Read-Host "اضغط Enter للإغلاق") }
        exit 1
    }
}
