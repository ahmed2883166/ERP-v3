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
        backup_args    = @("backup_now")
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
    # كلمة سر القاعدة لا تُشحن مع الحزمة: تُقرأ من .env الموجود، وإلا تُولَّد
    # هنا مرة واحدة في هذا التشغيل (وتُكتب في .env المقفول). نسخة قديمة من
    # الحزمة فيها كلمة سر تُتجاهل لصالح التوليد المحلي.
    if ([string]::IsNullOrWhiteSpace([string]$defaults["db_password"])) {
        $defaults["db_password"] = Get-ClientDatabasePasswordFromEnv -Root $Root
    }
    if ([string]::IsNullOrWhiteSpace([string]$defaults["db_password"])) {
        $defaults["db_password"] = New-UrlSafeSecret -Bytes 24
        Write-ToolkitLog "وُلدت كلمة سر قاعدة بيانات جديدة لهذا الجهاز (لا تُطبع ولا تُخزَّن إلا في .env)." "INFO"
    }
    return [pscustomobject]$defaults
}

function Get-ClientDatabasePasswordFromEnv {
    <# كلمة سر القاعدة من DATABASE_URL في .env الموجود (نص فارغ لو لا يوجد). #>
    param([string]$Root)
    $envPath = Get-EnvFilePath -AppRoot $Root
    if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) { return "" }
    foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
        $text = $line.Trim()
        if (-not $text.StartsWith("DATABASE_URL=")) { continue }
        $match = [regex]::Match($text, '^DATABASE_URL=postgres(?:ql)?://[^:]+:(?<password>[^@]*)@')
        if ($match.Success) { return [uri]::UnescapeDataString($match.Groups["password"].Value) }
    }
    return ""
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
    # مفتاح تشفير النسخ: لو الحزمة جاية بمفتاح عميل (وُلّد وقت البناء) فهو
    # المرجع — وإلا كان كل تنصيب يولّد مفتاحًا جديدًا ويفقد نسخ العميل
    # القديمة عند إعادة التثبيت. المفتاح يبقى في ملفه داخل الحزمة (لا يُكتب
    # في .env نصًّا صريحًا)، والبصمة تُسجَّل عند المالك.
    $packageKeyFile = Join-Path $Root "system\keys\backup_encryption.key"
    $packageBackupKey = ""
    if (Test-Path -LiteralPath $packageKeyFile -PathType Leaf) {
        try { $packageBackupKey = (Get-Content -LiteralPath $packageKeyFile -Raw -Encoding UTF8).Trim() } catch { $packageBackupKey = "" }
    }
    $backupKey = ""
    if (-not [string]::IsNullOrWhiteSpace($packageBackupKey)) {
        $backupKey = $packageBackupKey
        Say ("مفتاح تشفير النسخ: من الحزمة (" + $packageKeyFile + ") — نسخ العميل تُفتح بهذا المفتاح.")
    } else {
        $backupKey = New-FernetKey
        while ($backupKey -eq $fieldKey) { $backupKey = New-FernetKey }
        Say "تنبيه: الحزمة بلا مفتاح نسخ — وُلّد مفتاح لهذا الجهاز. صدّره من أداة العميل وسجّله عند المالك."
    }
    $port = [int]$Config.port
    $origin = "http://127.0.0.1:" + $port
    $values = [ordered]@{
        DEBUG                          = "false"
        # بوابة الترخيص مفعّلة: الترخيص المنتهي أو الناقص لا يمنع الفتح —
        # البرنامج يفتح بوضع القراءة فقط (قراءة + نسخ واسترجاع، بلا كتابة).
        LICENSE_ENFORCEMENT            = "on"
        SECRET_KEY                     = $secretKey
        FIELD_ENCRYPTION_KEY           = $fieldKey
        # المفتاح في ملف داخل الحزمة (system\keys) أو في .env — واحد فقط:
        # كتابة الاثنين تجعل مصدر المفتاح غامضًا عند التدوير.
        BACKUP_ENCRYPTION_KEY          = $(if ([string]::IsNullOrWhiteSpace($packageBackupKey)) { $backupKey } else { "" })
        BACKUP_ENCRYPTION_KEY_FILE     = $(if ([string]::IsNullOrWhiteSpace($packageBackupKey)) { "" } else { $packageKeyFile })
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
    <#
      فحص الترخيص قبل التشغيل — والحكم فيه للبرنامج نفسه، لا لنسخة ثانية هنا.

      قرار أحمد (١٧ ديسمبر ٢٠٢٦): **بيانات العميل لا تُحبس مقابل فلوس.**
      الترخيص المنتهي أو الناقص أو التالف لا يمنع التشغيل: البرنامج يفتح
      بوضع القراءة فقط (كل الشاشات تعمل، والنسخ الاحتياطي والاسترجاع يعملان،
      والحفظ وحده يتوقف). فمنع التشغيل هنا كان يحبس البيانات.

      وكان هنا تحليل ثانٍ للملف بـPowerShell: يبحث عن تاريخ الانتهاء في حقول
      علوية بينما البرنامج يضعه داخل `payload` الموقّع — فكان **أي ملف يمرّ**،
      ومع ذلك يمنع التشغيل عند تاريخ قديم مقروء. الآن: نداء واحد إلى
      `erp-backend.exe license_check`، وهو نفس الكود الذي يحكم داخل البرنامج.
    #>
    param([string]$Root, $Config)
    if (-not $Config.license_check) {
        Write-ToolkitLog "فحص الترخيص متوقف في client.json (نسخة اختبار)." "WARN"
        return $true
    }
    # المسار الذي تقرأه البوابة نفسها، فلا يختلف حكم الأداة عن حكم البرنامج.
    $env:ERP_LICENSE_FILE = Join-Path (Join-Path $Root "license") "license.json"
    $result = $null
    try { $result = Invoke-ErpManage -Arguments @("license_check") -TimeoutSec 180 }
    catch { $result = $null }
    if (-not $result) {
        Write-ToolkitLog "تعذّر فحص الترخيص — البرنامج سيفتح بوضع القراءة فقط." "WARN"
        return $true
    }
    $text = (([string]$result.Output) + " " + ([string]$result.Error)).Trim()
    if ($result.ExitCode -ne 0) {
        Write-ToolkitLog ("تعذّر فحص الترخيص — البرنامج سيفتح بوضع القراءة فقط. " + $text) "WARN"
        return $true
    }
    Write-ToolkitLog ("حالة الترخيص: " + $text)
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

    foreach ($folder in @("license", "data\media", "logs")) {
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
    try { $null = New-ClientEnvironment -Root $root -Config $config -OnLine { param($line) Say $line } }
    catch { throw (New-ClientError "Config" $_.Exception.Message) }
    Say "فحص الترخيص ..."
    try { $null = Test-ClientLicense -Root $root -Config $config }
    catch { throw (New-ClientError "License" $_.Exception.Message) }
    Say "فحص قاعدة البيانات ..."
    try { $null = Test-ClientDatabase -Config $config }
    catch { throw (New-ClientError "Database" $_.Exception.Message) }

    $hosts = $null
    try { $hosts = Update-ClientHosts -Root $root -Config $config } catch { $hosts = $null }
    if ($hosts) { Say ("عناوين الشبكة: " + ($hosts.Addresses -join "، ")) }

    if ($config.run_migrations) {
        # نسخة قبل أي تغيير في المخطط: migrate لا رجوع فيه، والنسخة هي شبكة الأمان.
        $pending = Invoke-ErpManage -Arguments (@($config.migrate_args) + @("--check")) -TimeoutSec 600
        if ($pending -and $pending.ExitCode -ne 0) {
            Say "يوجد تحديث للمخطط — نسخة احتياطية قبل التحديث ..."
            $backupArgs = if ($config.PSObject.Properties.Name -contains "backup_args" -and $config.backup_args) { @($config.backup_args) } else { @("backup_now") }
            $backup = Invoke-ErpManage -Arguments $backupArgs -TimeoutSec 1800
            if (-not $backup -or $backup.ExitCode -ne 0) {
                $detail = if ($backup) { (($backup.Error + " " + $backup.Output).Trim()) } else { "لا نتيجة" }
                throw (New-ClientError "Migrate" ("تعذّر أخذ نسخة احتياطية قبل تحديث المخطط — لم يُنفَّذ التحديث.`n" + $detail))
            }
            $backupLine = (($backup.Output -split "`r?`n") | Where-Object { $_ -match "الملف:" } | Select-Object -First 1)
            if ($backupLine) { Say ("نسخة قبل التحديث: " + ($backupLine -replace "^\s*الملف:\s*", "")) }
        }
        Say "تحديث قاعدة البيانات ..."
        $migrate = Invoke-ErpManage -Arguments @($config.migrate_args) -TimeoutSec 1800
        if ($migrate.ExitCode -ne 0) {
            throw (New-ClientError "Migrate" ("فشل تحديث قاعدة البيانات (migrate).`n" + (($migrate.Error + " " + $migrate.Output).Trim())))
        }
    }

    $firewall = "skipped"
    if ($hosts -and $hosts.Addresses.Count -gt 0) {
        $firewall = Enable-ClientFirewall -Port ([int]$config.port) -NoElevate:$Silent -OnLine { param($line) Say $line }
    }

    Say "تشغيل البرنامج ..."
    try { Start-ErpBackend -OnLine { param($line) Say $line } }
    catch { throw (New-ClientError "Server" $_.Exception.Message) }

    $url = Get-ClientUrl -Config $config
    Say ("البرنامج يعمل على هذا الجهاز: " + $url)
    if ($hosts -and $hosts.Addresses.Count -gt 0 -and @("already", "added") -contains $firewall) {
        $lanUrl = "http://" + $hosts.Addresses[0] + ":" + [int]$config.port + "/"
        $null = Write-ClientAddressFiles -Root $root -Port ([int]$config.port) -Addresses $hosts.Addresses
        Say ("للموظفين على الشبكة: " + $lanUrl)
    } elseif ($hosts -and $hosts.Addresses.Count -gt 0) {
        Say "الشبكة المحلية مقفولة: ويندوز لم يسمح بفتح المنفذ. البرنامج يعمل على هذا الجهاز فقط."
        Say "لفتحها: شغّل الملف مرة أخرى ووافق على رسالة صلاحية المسؤول مرة واحدة."
    }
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

# ============================ الشبكة المحلية وجدار الحماية ============================

function Get-ClientLanAddresses {
    <# عناوين الشبكة المحلية: واجهة المسار الافتراضي أولًا، وبلا محولات وهمية #>
    $virtualPattern = "Hyper-V|VMware|VirtualBox|Docker|WSL|vEthernet|TAP-|Loopback|Bluetooth|Npcap|WireGuard|Tailscale|ZeroTier"
    $addresses = @()
    try {
        $all = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.InterfaceAlias -notmatch $virtualPattern -and
                $_.AddressState -ne "Tentative"
            })
        $primaryIndex = $null
        try {
            $route = Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction Stop |
                Sort-Object RouteMetric | Select-Object -First 1
            if ($route) { $primaryIndex = $route.InterfaceIndex }
        } catch { }
        $primary = @($all | Where-Object { $_.InterfaceIndex -eq $primaryIndex } | Select-Object -ExpandProperty IPAddress)
        $others = @($all | Where-Object { $_.InterfaceIndex -ne $primaryIndex } | Select-Object -ExpandProperty IPAddress)
        $addresses = @(($primary + $others) | Select-Object -Unique)
    } catch {
        try {
            $addresses = @([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
                Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork } |
                ForEach-Object { $_.ToString() } |
                Where-Object { $_ -notlike "127.*" -and $_ -notlike "169.254.*" } |
                Select-Object -Unique)
        } catch { $addresses = @() }
    }
    return @($addresses | Where-Object { $_ })
}

function Get-ClientHostValues {
    <# قيم ALLOWED_HOSTS والأصول من قائمة عناوين (دالة نقية قابلة للاختبار) #>
    param([string[]]$Addresses, [int]$Port, [string]$ComputerName = $env:COMPUTERNAME)
    $hosts = @("127.0.0.1", "localhost")
    if ($ComputerName) { $hosts += $ComputerName.ToLower() }
    foreach ($address in @($Addresses)) { if ($address) { $hosts += $address } }
    $hosts = @($hosts | Select-Object -Unique)
    $origins = @("http://127.0.0.1:" + $Port)
    foreach ($address in @($Addresses)) { if ($address) { $origins += ("http://" + $address + ":" + $Port) } }
    if ($ComputerName) { $origins += ("http://" + $ComputerName.ToLower() + ":" + $Port) }
    $origins = @($origins | Select-Object -Unique)
    return [pscustomobject]@{
        Hosts     = ($hosts -join ",")
        Origins   = ($origins -join ",")
        Addresses = @($Addresses)
    }
}

function Update-ClientHosts {
    <# يحدّث المضيفين والأصول في .env كل تشغيل، فلو تغيّر عنوان DHCP يتصلح لوحده #>
    param([string]$Root, $Config)
    $addresses = @(Get-ClientLanAddresses)
    $values = Get-ClientHostValues -Addresses $addresses -Port ([int]$Config.port)
    $envPath = Get-ClientEnvPath -Root $Root
    if (Test-Path -LiteralPath $envPath -PathType Leaf) {
        Set-EnvValues -Path $envPath -Values ([ordered]@{
                ALLOWED_HOSTS        = $values.Hosts
                CORS_ALLOWED_ORIGINS = $values.Origins
                CSRF_TRUSTED_ORIGINS = $values.Origins
            })
    }
    return $values
}

function Get-ClientFirewallRuleName {
    param([int]$Port)
    return ("ERP-v3 (TCP " + $Port + ")")
}

function Test-ClientFirewallRule {
    param([int]$Port)
    $name = Get-ClientFirewallRuleName -Port $Port
    $netsh = Join-Path $env:SystemRoot "System32\netsh.exe"
    $result = Invoke-Process -FilePath $netsh -Arguments @("advfirewall", "firewall", "show", "rule", ("name=" + $name))
    return ($result.ExitCode -eq 0)
}

function Enable-ClientFirewall {
    <# قاعدة دخول للمنفذ على الشبكات الخاصة فقط. ترجع: already | added | denied | failed #>
    param([int]$Port, [switch]$NoElevate, [scriptblock]$OnLine)
    if (Test-ClientFirewallRule -Port $Port) { return "already" }
    $name = Get-ClientFirewallRuleName -Port $Port
    $netsh = Join-Path $env:SystemRoot "System32\netsh.exe"
    $arguments = @(
        "advfirewall", "firewall", "add", "rule", ("name=" + $name),
        "dir=in", "action=allow", "protocol=TCP", ("localport=" + $Port), "profile=private,domain"
    )
    if (Test-IsAdministrator) {
        $result = Invoke-Process -FilePath $netsh -Arguments $arguments
        if ($result.ExitCode -eq 0) { return "added" }
        Write-ToolkitLog ("فشل إضافة قاعدة جدار الحماية: " + $result.Error) "WARN"
        return "failed"
    }
    if ($NoElevate) { return "denied" }
    if ($OnLine) { & $OnLine ("مطلوب موافقة ويندوز مرة واحدة لفتح المنفذ " + $Port + " لأجهزة الشبكة (بروفايل private فقط).") }
    $quoted = @($arguments | ForEach-Object { "'" + $_ + "'" }) -join " "
    $inner = "& '" + $netsh + "' " + $quoted + "; if (`$LASTEXITCODE -eq 0) { exit 0 } else { exit 1 }"
    try {
        $process = Start-Process -FilePath "powershell.exe" -Verb RunAs -PassThru -Wait -ErrorAction Stop -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", $inner
        )
        if ($process.ExitCode -eq 0) { return "added" }
        return "failed"
    } catch {
        Write-ToolkitLog ("رُفض رفع الصلاحية لفتح المنفذ: " + $_.Exception.Message) "WARN"
        return "denied"
    }
}

function Write-ClientAddressFiles {
    <# عنوان الموظفين في ملف داخل الحزمة وعلى سطح المكتب #>
    param([string]$Root, [int]$Port, [string[]]$Addresses)
    $primary = $null
    if ($Addresses -and $Addresses.Count -gt 0) { $primary = $Addresses[0] }
    $lines = @("ERP-v3", ("من هذا الجهاز: http://127.0.0.1:" + $Port + "/"))
    if ($primary) {
        $lines += ("للموظفين على الشبكة: http://" + $primary + ":" + $Port + "/")
        foreach ($extra in @($Addresses | Select-Object -Skip 1)) { $lines += ("عنوان آخر: http://" + $extra + ":" + $Port + "/") }
    }
    $lines | Set-Content -LiteralPath (Join-Path $Root "lan-address.txt") -Encoding UTF8
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        if ($desktop) { $lines | Set-Content -LiteralPath (Join-Path $desktop "عنوان البرنامج.txt") -Encoding UTF8 }
    } catch { }
    return $primary
}

function New-ClientError {
    <# خطأ مصنّف: الفئة تحدد كود الخروج في الوضع الصامت #>
    param([string]$Category, [string]$Message)
    $exception = New-Object System.Exception($Message)
    $exception.Data["Category"] = $Category
    return $exception
}

function Get-ClientExitCode {
    <# 0 نجاح، 1 إعدادات، 2 ترخيص، 3 قاعدة بيانات، 4 ترحيلات، 5 خادم، 9 غير معروف #>
    param($ErrorRecord)
    $category = "Unknown"
    try {
        if ($ErrorRecord -and $ErrorRecord.Exception -and $ErrorRecord.Exception.Data.Contains("Category")) {
            $category = [string]$ErrorRecord.Exception.Data["Category"]
        }
    } catch { }
    switch ($category) {
        "Config" { return 1 }
        "License" { return 2 }
        "Database" { return 3 }
        "Migrate" { return 4 }
        "Server" { return 5 }
        default { return 9 }
    }
}

# ============================ نقطة الدخول عند العميل ============================
if ($MyInvocation.InvocationName -ne ".") {
    $ErrorActionPreference = "Stop"
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    $silent = ($args -contains "/silent") -or ($args -contains "-silent")
    # قفل النسخة الواحدة: دوسة مزدوجة تفتح عمليتين في اللحظة نفسها، فتعدّان
    # «لا خادم يعمل» معًا وتشغّلان ترحيلين وخادمين. القفل هنا فقط في التنفيذ
    # المباشر (لا عند التحميل بـdot-sourcing)، فلا يتكرر حارس الكونسول الخارجي.
    $instanceMutex = New-Object System.Threading.Mutex($false, "Local\AdmrailERP-Client-Launcher")
    $instanceHeld = $false
    try { $instanceHeld = $instanceMutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $instanceHeld = $true }
    if (-not $instanceHeld) {
        if (-not $silent) {
            Write-Host ""
            Write-Host "البرنامج بيتشغّل بالفعل في نافذة تانية — استنى لحد ما يفتح." -ForegroundColor Yellow
            Start-Sleep -Seconds 2
        }
        exit 0
    }
    try {
        Start-ErpClient -Silent:$silent -NoBrowser:(($args -contains "/nobrowser") -or $silent)
        if (-not $silent) {
            Write-Host ""
            Write-Host "البرنامج يعمل. النافذة دي يمكن إغلاقها، والبرنامج يبقى شغال." -ForegroundColor Green
            Write-Host "للإيقاف: شغّل الملف نفسه مرة أخرى، أو أقفل العملية من مدير المهام." -ForegroundColor DarkGray
            Start-Sleep -Seconds 3
        }
        exit 0
    } catch {
        $code = Get-ClientExitCode -ErrorRecord $_
        Write-ToolkitLog ("فشل التشغيل (" + $code + "): " + $_.Exception.Message) "ERROR"
        if (-not $silent) {
            Write-Host ""
            Write-Host ("تعذّر تشغيل البرنامج: " + $_.Exception.Message) -ForegroundColor Red
            Write-Host ("السجل: " + (Get-ToolkitLogPath)) -ForegroundColor DarkGray
            [void](Read-Host "اضغط Enter للإغلاق")
        }
        exit $code
    } finally {
        if ($instanceHeld) { try { $instanceMutex.ReleaseMutex() } catch { } }
        try { $instanceMutex.Dispose() } catch { }
    }
}
