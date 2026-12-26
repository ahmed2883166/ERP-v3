#requires -Version 5.1
# ============================================================================
# Admrail ERP v3 - Owner Toolkit : الوظائف المشتركة
# مسارات، سجلات، قراءة وكتابة .env، أسرار، فحص منافذ، تشغيل أوامر.
# لا تلمس أي كود من التطبيق: كل ما هنا يعمل من خارج backend/ و frontend/.
# ============================================================================

$script:ToolkitRoot = Split-Path -Parent $PSScriptRoot
$script:AppRootCache = $null
$script:ToolkitConfigCache = $null

function Get-AppRoot {
    <# جذر البرنامج: أول مجلد أعلى الأداة يحتوي backend\manage.py #>
    param([string]$StartPath)
    if ($script:AppRootCache) { return $script:AppRootCache }
    $current = if ($StartPath) { Get-Item -LiteralPath $StartPath } else { Get-Item -LiteralPath $script:ToolkitRoot }
    while ($current) {
        if (Test-Path -LiteralPath (Join-Path $current.FullName "backend\manage.py") -PathType Leaf) {
            $script:AppRootCache = $current.FullName
            return $script:AppRootCache
        }
        # وضع العميل: حزمة مترجمة بلا backend\manage.py - الجذر هو مجلد client.json
        if ((Test-Path -LiteralPath (Join-Path $current.FullName "client.json") -PathType Leaf) -or
            (Test-Path -LiteralPath (Join-Path $current.FullName "erp-backend.exe") -PathType Leaf)) {
            $script:AppRootCache = $current.FullName
            return $script:AppRootCache
        }
        $current = $current.Parent
    }
    throw "لم يُعثر على مجلد البرنامج: ضع مجلد tools\owner-toolkit داخل مجلد ERP-v3 نفسه (بجوار backend)."
}

function Get-EnvFilePath {
    param([string]$AppRoot)
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    return (Join-Path $AppRoot ".env")
}

function Get-ToolkitStateRoot {
    $base = $env:LOCALAPPDATA
    if ([string]::IsNullOrWhiteSpace($base)) { $base = $env:APPDATA }
    if ([string]::IsNullOrWhiteSpace($base)) { $base = [System.IO.Path]::GetTempPath() }
    $root = Join-Path $base "Admrail ERP v3\OwnerToolkit"
    $logs = Join-Path $root "logs"
    foreach ($p in @($root, $logs)) {
        if (-not (Test-Path -LiteralPath $p -PathType Container)) {
            New-Item -ItemType Directory -Force -Path $p | Out-Null
        }
    }
    return $root
}

function Get-ToolkitLogPath {
    $root = Get-ToolkitStateRoot
    return (Join-Path (Join-Path $root "logs") ("owner-toolkit-" + (Get-Date -Format "yyyyMMdd") + ".log"))
}

function Hide-Secret {
    <# أي سر يظهر في السجل يُقنَّع: أول 4 حروف وبعدها نجوم. لا يُكتب سر كامل في أي لوج. #>
    param([string]$Value, [int]$Keep = 4)
    if ([string]::IsNullOrEmpty($Value)) { return "" }
    if ($Value.Length -le $Keep) { return ("*" * $Value.Length) }
    return ($Value.Substring(0, $Keep) + ("*" * [Math]::Min(12, ($Value.Length - $Keep))))
}

function Remove-SecretsFromLogs {
    <#
      تنظيف السجلات القديمة: أي سطر فيه كلمة سر أو مفتاح صريح يُقنَّع في الملف نفسه.
      يعمل مرة عند بدء التشغيل، وبصمت لو فشل (لا يوقف الأداة).
    #>
    param([string]$Directory)
    try {
        if (-not $Directory) { $Directory = Split-Path -Parent (Get-ToolkitLogPath) }
        if (-not (Test-Path -LiteralPath $Directory -PathType Container)) { return }
        $patterns = @(
            '(كلمة سر[^:]*:\s*)([^\s]+)',
            '((?:password|PASSWORD|SECRET_KEY|BACKUP_ENCRYPTION_KEY|FIELD_ENCRYPTION_KEY)\s*=\s*)([^\s]+)'
        )
        foreach ($file in (Get-ChildItem -LiteralPath $Directory -Filter "*.log" -File -ErrorAction SilentlyContinue)) {
            $content = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
            if ([string]::IsNullOrEmpty($content)) { continue }
            $updated = $content
            foreach ($pattern in $patterns) {
                $updated = [regex]::Replace($updated, $pattern, { param($m) $m.Groups[1].Value + "****" })
            }
            if ($updated -ne $content) { Set-Content -LiteralPath $file.FullName -Value $updated -Encoding UTF8 -NoNewline }
        }
    } catch { }
}

function Write-ToolkitLog {
    <# يكتب في مسار البداية، ثم المسار الافتراضي، ثم TEMP — فلا يضيع الأثر. #>
    param([string]$Message, [string]$Level = "INFO")
    $line = "[{0}] {1} {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Level, $Message
    $targets = @()
    if ($script:ToolkitLogPath) { $targets += $script:ToolkitLogPath }
    try { $targets += (Get-ToolkitLogPath) } catch { }
    foreach ($target in $targets) {
        try { Add-Content -LiteralPath $target -Value $line -Encoding UTF8; return } catch { }
    }
    try {
        $fallback = Join-Path $env:TEMP ("owner-toolkit-" + (Get-Date -Format "yyyyMMdd") + ".log")
        Add-Content -LiteralPath $fallback -Value $line -Encoding UTF8
    } catch { }
}

function Get-ToolkitConfig {
    <# إعدادات الأداة (منافذ، مجلد النسخ) - ملف JSON في مجلد حالة المستخدم #>
    if ($script:ToolkitConfigCache) { return $script:ToolkitConfigCache }
    $defaults = [ordered]@{
        BackendPort   = 8000
        FrontendPort  = 80
        # الواجهة تُخدَم على هذا الجهاز فقط. من يحتاج فتحها على الشبكة
        # يغيّرها صراحةً في إعدادات الأداة.
        BindAddress   = "127.0.0.1"
        BackupDir     = ""
        KeyDir        = ""
        CompanyName   = ""
        FrontendBuilt = $false
    }
    $path = Join-Path (Get-ToolkitStateRoot) "toolkit-config.json"
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        try {
            $stored = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($name in @($defaults.Keys)) {
                if ($null -ne $stored.$name -and "$($stored.$name)" -ne "") { $defaults[$name] = $stored.$name }
            }
        } catch {
            Write-ToolkitLog "تعذّرت قراءة إعدادات الأداة، سيتم استخدام القيم الافتراضية: $($_.Exception.Message)" "WARN"
        }
    }
    # إعداد قديم محفوظ على 0.0.0.0 كان يفتح الواجهة على الشبكة كلها؛
    # يُصحَّح مرة واحدة ويُسجَّل التغيير بدل تركه مفتوحًا بصمت.
    if ("$($defaults.BindAddress)" -eq "0.0.0.0") {
        $defaults.BindAddress = "127.0.0.1"
        Write-ToolkitLog "كان إعداد الواجهة يفتحها على كل الشبكة (0.0.0.0) — صُحّح إلى 127.0.0.1." "WARN"
    }
    $script:ToolkitConfigCache = [pscustomobject]$defaults
    return $script:ToolkitConfigCache
}

function Enter-ToolkitSingleInstance {
    <#
      قفل نسخة واحدة: ملف حصري في مجلد الحالة. نسختان متوازيتان على نفس
      التثبيت تعني عمليتين على نفس قاعدة البيانات.
    #>
    param([string]$Name = "owner-toolkit")
    $root = Get-ToolkitStateRoot
    if (-not (Test-Path -LiteralPath $root -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $root | Out-Null
    }
    $path = Join-Path $root ($Name + ".lock")
    try {
        $stream = [System.IO.File]::Open($path, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
        return [pscustomobject]@{ Path = $path; Stream = $stream }
    } catch {
        return $null
    }
}

function Exit-ToolkitSingleInstance {
    param($Lock)
    if (-not $Lock) { return }
    try { $Lock.Stream.Dispose() } catch { }
    try { if (Test-Path -LiteralPath $Lock.Path) { Remove-Item -LiteralPath $Lock.Path -Force -ErrorAction SilentlyContinue } } catch { }
}

function Get-HeadlessExitCode {
    <# رمز خروج صادق: 0 نجاح، 1 فشل — كان يخرج 0 حتى بعد فشل التشغيل #>
    param([bool]$Failed)
    if ($Failed) { return 1 }
    return 0
}

function Write-FileAtomic {
    <#
      كتابة ملف يحتوي أسرارًا أو إعدادًا بشكل ذرّي:
      ملف مؤقت في نفس المجلد => تفريغ للقرص => نسخة احتياطية من القديم =>
      استبدال ذرّي => قراءة تحقق. أي فشل = استرجاع القديم ورفع الخطأ،
      فلا يبقى ملف مقصوص أو فاضي بعد انقطاع كهرباء أو قتل عملية.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [AllowEmptyString()][AllowEmptyCollection()][string[]]$Lines,
        [AllowEmptyString()][string]$Text,
        [scriptblock]$Verify,
        [switch]$NoBackup
    )
    $full = [System.IO.Path]::GetFullPath($Path)
    $dir = Split-Path -Parent $full
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $leaf = Split-Path -Leaf $full
    $temp = Join-Path $dir ("." + $leaf + "." + [guid]::NewGuid().ToString("N") + ".tmp")
    $backup = $full + ".bak"
    $hadOriginal = Test-Path -LiteralPath $full -PathType Leaf
    try {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $content = if ($PSBoundParameters.ContainsKey("Text")) { $Text } else { (@($Lines) -join "`r`n") }
        if ($content -and -not $content.EndsWith("`n")) { $content += "`r`n" }
        # WriteAllText يكتب النص كاملًا بلا أي إعادة تنسيق للأسطر
        [System.IO.File]::WriteAllText($temp, $content, $utf8)
        if ($env:ERP_ATOMIC_FAIL_BEFORE_REPLACE) { throw "فشل مقصود قبل الاستبدال (محاكاة انقطاع)" }
        if ($hadOriginal -and -not $NoBackup) {
            Copy-Item -LiteralPath $full -Destination $backup -Force
        }
        if ($hadOriginal) {
            try {
                # استبدال ذرّي (NTFS). الوسيط الثالث null صريح: نتحفظ النسخة بأنفسنا.
                [System.IO.File]::Replace($temp, $full, [NullString]::Value)
            } catch {
                # بديل على أنظمة لا تدعم Replace: نقل فوق الموجود
                Move-Item -LiteralPath $temp -Destination $full -Force
            }
        } else {
            [System.IO.File]::Move($temp, $full)
        }
        $written = [System.IO.File]::ReadAllText($full, [System.Text.Encoding]::UTF8)
        if ($Verify -and -not [bool](& $Verify $written)) {
            throw ("التحقق بعد الكتابة فشل: " + $full)
        }
        return $full
    } catch {
        $failure = $_
        try {
            if ($hadOriginal -and (Test-Path -LiteralPath $backup -PathType Leaf)) {
                Copy-Item -LiteralPath $backup -Destination $full -Force
            } elseif (-not $hadOriginal -and (Test-Path -LiteralPath $full -PathType Leaf)) {
                Remove-Item -LiteralPath $full -Force -ErrorAction SilentlyContinue
            }
        } catch { }
        throw $failure
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
    }
}

function Save-ToolkitConfig {
    param($Config)
    $script:ToolkitConfigCache = $null
    $path = Join-Path (Get-ToolkitStateRoot) "toolkit-config.json"
    # إعداد فيه مجلد المفاتيح ومجلد النسخ: كتابة ذرّية بلا ملف مقصوص
    $null = Write-FileAtomic -Path $path -Text ($Config | ConvertTo-Json) -Verify {
        param($text)
        try { $null = $text | ConvertFrom-Json; return $true } catch { return $false }
    }
    $script:ToolkitConfigCache = $Config
}

# ----------------------------------------------------------------------------
# ملف البيئة .env  (جذر البرنامج - نفس الملف الذي يقرأه docker compose)
# ----------------------------------------------------------------------------

function Read-EnvFile {
    param([string]$Path)
    $map = [ordered]@{}
    if (-not $Path) { $Path = Get-EnvFilePath }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $map }
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $value = $Matches[2]
            if ($value.Length -ge 2) {
                $first = $value.Substring(0, 1)
                if (($first -eq '"' -or $first -eq "'") -and $value.EndsWith($first)) {
                    $value = $value.Substring(1, $value.Length - 2)
                }
            }
            $map[$Matches[1]] = $value
        }
    }
    return $map
}

function Set-EnvValues {
    <# يحدّث مفاتيح داخل .env ويحافظ على التعليقات والترتيب وبقية المفاتيح #>
    param(
        [Parameter(Mandatory = $true)][System.Collections.IDictionary]$Values,
        [string]$Path
    )
    if (-not $Path) { $Path = Get-EnvFilePath }
    $lines = @()
    if (Test-Path -LiteralPath $Path -PathType Leaf) { $lines = @(Get-Content -LiteralPath $Path -Encoding UTF8) }
    $pending = [ordered]@{}
    foreach ($key in $Values.Keys) { $pending[$key] = $Values[$key] }
    $out = New-Object 'System.Collections.Generic.List[string]'
    foreach ($line in $lines) {
        $replaced = $false
        foreach ($key in @($pending.Keys)) {
            if ($line -match ('^\s*' + [regex]::Escape($key) + '\s*=')) {
                $out.Add(("{0}={1}" -f $key, $pending[$key]))
                $pending.Remove($key)
                $replaced = $true
                break
            }
        }
        if (-not $replaced) { $out.Add($line) }
    }
    foreach ($key in @($pending.Keys)) { $out.Add(("{0}={1}" -f $key, $pending[$key])) }

    # .env فيه كل أسرار التثبيت: كتابة ذرّية بقراءة تحقق — ملف مقصوص = تثبيت ميت
    $null = Write-FileAtomic -Path $Path -Text ($out -join "`r`n") -Verify {
        param($text)
        foreach ($line in ($text -split "`r?`n")) {
            $trimmed = $line.Trim()
            if ($trimmed -and -not $trimmed.StartsWith("#") -and -not $trimmed.Contains("=")) { return $false }
        }
        return $true
    }
    Protect-SecretFile -Path $Path
}

function Protect-SecretFile {
    <# يقصر صلاحيات ملف الأسرار على مستخدم ويندوز الحالي وSYSTEM #>
    param([string]$Path)
    if ($env:OS -ne "Windows_NT") { return }
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        $icacls = Join-Path $env:SystemRoot "System32\icacls.exe"
        & $icacls $Path /inheritance:r /grant:r "$($identity):(R,W)" "SYSTEM:(R,W)" | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-ToolkitLog "تعذّر تقييد صلاحيات الملف: $Path" "WARN" }
    } catch {
        Write-ToolkitLog "تعذّر تقييد صلاحيات الملف: $Path - $($_.Exception.Message)" "WARN"
    }
}

function Get-EnvValue {
    param([string]$Key, [string]$Default = "", [string]$Path)
    $map = Read-EnvFile -Path $Path
    if ($map.Contains($Key) -and -not [string]::IsNullOrWhiteSpace($map[$Key])) { return $map[$Key] }
    return $Default
}

function Get-DatabaseUrlParts {
    <# يفك DATABASE_URL إلى مكوّناته: postgres://user:pass@host:port/db #>
    param([string]$Url)
    if ([string]::IsNullOrWhiteSpace($Url)) { throw "DATABASE_URL غير مضبوط في .env" }
    $m = [regex]::Match($Url, '^postgres(?:ql)?://(?<user>[^:@/]+):(?<pass>[^@]*)@(?<host>[^:/]+)(?::(?<port>\d+))?/(?<db>[^?]+)')
    if (-not $m.Success) { throw "صيغة DATABASE_URL غير مفهومة: $Url" }
    return [pscustomobject]@{
        User     = [System.Uri]::UnescapeDataString($m.Groups['user'].Value)
        Password = [System.Uri]::UnescapeDataString($m.Groups['pass'].Value)
        Host     = $m.Groups['host'].Value
        Port     = if ($m.Groups['port'].Success) { [int]$m.Groups['port'].Value } else { 5432 }
        Database = $m.Groups['db'].Value
    }
}

function New-DatabaseUrl {
    param([string]$User, [string]$Password, [string]$HostName = "127.0.0.1", [int]$Port = 5432, [string]$Database)
    $u = [System.Uri]::EscapeDataString($User)
    $p = [System.Uri]::EscapeDataString($Password)
    return "postgres://${u}:${p}@${HostName}:${Port}/${Database}"
}

function Get-EnvDatabaseConnection {
    <#
      بيانات اتصال قاعدة البرنامج الشغالة، مقروءة من .env — مصدر واحد للحقيقة
      تستخدمه الأداة كلها (فحص الاتصال، شريط الحالة، تبويب قاعدة البيانات، التشخيص).

      الترتيب نفس ترتيب backend/erp_v3/settings.py بالحرف:
        * الاسم والخادم والبورت والمستخدم من DATABASE_URL (إلزامي في البرنامج).
        * كلمة السر من POSTGRES_PASSWORD ثم DB_PASSWORD لو موجودة: تتجاوز
          المكتوبة داخل الرابط، لأن محرفًا مثل @ أو : يقطع الرابط فيُقرأ جزء
          من كلمة السر فقط، فيفشل الاتصال بخطأ مصادقة لا يشرح السبب. تجاهل
          هذا التجاوز هو ما يجعل الأداة تقول «غير متصلة» والبرنامج شغال.
        * بلا DATABASE_URL: DB_NAME ثم POSTGRES_DB، مع POSTGRES_HOST/PORT/USER.

      لا ترمي استثناء: ملف ناقص أو رابط مكسور حالة تُوصف في Error.
    #>
    param([string]$AppRoot)
    $envPath = Get-EnvFilePath -AppRoot $AppRoot
    $connection = [pscustomobject]@{
        EnvPath      = $envPath
        EnvExists    = (Test-Path -LiteralPath $envPath -PathType Leaf)
        Source       = ""
        Name         = ""
        HostName     = ""
        Port         = 0
        User         = ""
        Password     = ""
        PasswordFrom = ""
        HasUrl       = $false
        Error        = ""
    }
    if (-not $connection.EnvExists) {
        $connection.Error = "ملف الإعداد .env غير موجود — لم يُنفّذ الإعداد الأول بعد."
        return $connection
    }
    $values = Read-EnvFile -Path $envPath
    $url = ""
    if ($values.Contains("DATABASE_URL")) { $url = [string]$values["DATABASE_URL"] }
    if (-not [string]::IsNullOrWhiteSpace($url)) {
        try {
            $parts = Get-DatabaseUrlParts -Url $url
            $connection.Name = [string]$parts.Database
            $connection.HostName = [string]$parts.Host
            $connection.Port = [int]$parts.Port
            $connection.User = [string]$parts.User
            $connection.Password = [string]$parts.Password
            $connection.PasswordFrom = "DATABASE_URL"
            $connection.HasUrl = $true
            $connection.Source = "DATABASE_URL"
        } catch {
            $connection.Error = ("تعذّر تحليل DATABASE_URL في .env: " + $_.Exception.Message)
        }
    }
    # الرابط غائب أو مكسور: نقرأ الاسم من المفاتيح المفردة — والبرنامج نفسه
    # يرفض التشغيل بلا DATABASE_URL، وهذا ما يقوله Error للمالك.
    if (-not $connection.HasUrl) {
        foreach ($key in @("DB_NAME", "POSTGRES_DB")) {
            if ($values.Contains($key) -and -not [string]::IsNullOrWhiteSpace([string]$values[$key])) {
                if (-not $connection.Name) { $connection.Name = [string]$values[$key] }
                if (-not $connection.Source) { $connection.Source = $key }
                break
            }
        }
        if ($values.Contains("POSTGRES_HOST") -and $values["POSTGRES_HOST"]) { $connection.HostName = [string]$values["POSTGRES_HOST"] }
        if ($values.Contains("POSTGRES_PORT") -and $values["POSTGRES_PORT"]) {
            try { $connection.Port = [int]$values["POSTGRES_PORT"] } catch { $connection.Port = 5432 }
        }
        if ($values.Contains("POSTGRES_USER") -and $values["POSTGRES_USER"]) { $connection.User = [string]$values["POSTGRES_USER"] }
        if (-not $connection.HostName) { $connection.HostName = "127.0.0.1" }
        if ($connection.Port -le 0) { $connection.Port = 5432 }
    }
    # كلمة السر: نفس ترتيب settings.py — المتغير الصريح يتجاوز الرابط
    foreach ($key in @("POSTGRES_PASSWORD", "DB_PASSWORD")) {
        if ($values.Contains($key) -and -not [string]::IsNullOrWhiteSpace([string]$values[$key])) {
            $connection.Password = [string]$values[$key]
            $connection.PasswordFrom = $key
            break
        }
    }
    return $connection
}

# ----------------------------------------------------------------------------
# أسرار
# ----------------------------------------------------------------------------

function New-RandomBytes {
    param([int]$Count)
    $bytes = New-Object byte[] $Count
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return $bytes
}

function New-UrlSafeSecret {
    <# مفتاح عشوائي لـSECRET_KEY (بلا حشو) #>
    param([int]$Bytes = 50)
    $b64 = [Convert]::ToBase64String((New-RandomBytes -Count $Bytes))
    return $b64.Replace('+', '-').Replace('/', '_').TrimEnd('=')
}

function New-FernetKey {
    <# مفتاح 32 بايت بصيغة Fernet/base64url بالحشو — يقبله crypto.py و Fernet #>
    $b64 = [Convert]::ToBase64String((New-RandomBytes -Count 32))
    return $b64.Replace('+', '-').Replace('/', '_')
}

function New-StrongPassword {
    <# كلمة سر دور PostgreSQL: حروف وأرقام فقط حتى لا تحتاج ترميزًا في DATABASE_URL #>
    param([int]$Length = 28)
    $alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $bytes = New-RandomBytes -Count $Length
    $sb = New-Object System.Text.StringBuilder
    foreach ($b in $bytes) { [void]$sb.Append($alphabet[$b % $alphabet.Length]) }
    return $sb.ToString()
}

# ----------------------------------------------------------------------------
# تشغيل أوامر خارجية
# ----------------------------------------------------------------------------

function ConvertTo-CommandLine {
    <# بناء سطر وسائط صحيح: كل وسيط فيه مسافة أو علامة تنصيص يُغلَّف #>
    param([string[]]$Arguments)
    $parts = @()
    foreach ($argument in $Arguments) {
        $text = [string]$argument
        if ($text -eq "") { $parts += '""'; continue }
        if ($text -match '[\s"]') {
            $escaped = $text.Replace('"', '\"')
            $parts += '"' + $escaped + '"'
        } else {
            $parts += $text
        }
    }
    return ($parts -join ' ')
}

function New-ProcessStartInfo {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [System.Collections.IDictionary]$Environment
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    if ($Arguments -and $Arguments.Count -gt 0) { $psi.Arguments = (ConvertTo-CommandLine -Arguments $Arguments) }
    if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    if ($Environment) {
        foreach ($key in $Environment.Keys) { $psi.EnvironmentVariables[$key] = [string]$Environment[$key] }
    }
    return $psi
}

function Invoke-Process {
    <# يشغّل عملية ويعيد {ExitCode, Output, Error} كاملين بعد انتهائها #>
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$WorkingDirectory,
        [System.Collections.IDictionary]$Environment,
        [string]$StandardInput,
        [int]$TimeoutSec = 0
    )
    $psi = New-ProcessStartInfo -FilePath $FilePath -Arguments $Arguments -WorkingDirectory $WorkingDirectory -Environment $Environment
    if ($PSBoundParameters.ContainsKey('StandardInput')) { $psi.RedirectStandardInput = $true }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    try {
        [void]$process.Start()
    } catch {
        return [pscustomobject]@{ ExitCode = -1; Output = ""; Error = $_.Exception.Message }
    }
    if ($psi.RedirectStandardInput) {
        try { $process.StandardInput.Write($StandardInput); $process.StandardInput.Close() } catch { }
    }
    $outTask = $process.StandardOutput.ReadToEndAsync()
    $errTask = $process.StandardError.ReadToEndAsync()
    if ($TimeoutSec -gt 0) {
        if (-not $process.WaitForExit($TimeoutSec * 1000)) {
            try { $process.Kill() } catch { }
            return [pscustomobject]@{ ExitCode = -2; Output = ""; Error = "انتهت المهلة ($TimeoutSec ثانية) قبل انتهاء الأمر." }
        }
    } else {
        $process.WaitForExit()
    }
    $output = ""
    $errorText = ""
    try { $output = $outTask.GetAwaiter().GetResult() } catch { }
    try { $errorText = $errTask.GetAwaiter().GetResult() } catch { }
    return [pscustomobject]@{ ExitCode = $process.ExitCode; Output = $output; Error = $errorText }
}

function Invoke-ProcessLive {
    <#
      يشغّل عملية ويبثّ سطورها أولًا بأول إلى الواجهة (لبناء الواجهة والترحيلات)،
      ويرجّع الخرج الكامل (stdout + stderr) وكود الخروج كمان.

      البثّ المباشر وحده مش كفاية: لما خطوة تفشل، اللي بيفشل بيسيب نص الخطأ،
      وكان بيضيع — فشل migrate كان بيظهر في اللوج باسم الخطوة بس، بلا أي
      traceback ولا سبب، والتشخيص كله بيقف على السطر ده.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$WorkingDirectory,
        [System.Collections.IDictionary]$Environment,
        [scriptblock]$OnLine,
        [string]$StandardInput,
        [int]$TimeoutSec = 0
    )
    $psi = New-ProcessStartInfo -FilePath $FilePath -Arguments $Arguments -WorkingDirectory $WorkingDirectory -Environment $Environment
    if ($PSBoundParameters.ContainsKey('StandardInput')) { $psi.RedirectStandardInput = $true }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    $outLines = New-Object System.Collections.ArrayList
    $errLines = New-Object System.Collections.ArrayList
    function Add-ErpProcessLine([System.Collections.ArrayList]$Target, [string]$Line) {
        if ([string]::IsNullOrWhiteSpace($Line)) { return }
        $null = $Target.Add($Line)
        if ($OnLine) { & $OnLine $Line }
    }
    try {
        [void]$process.Start()
        if ($psi.RedirectStandardInput) {
            try { $process.StandardInput.Write($StandardInput); $process.StandardInput.Close() } catch { }
        }
        # قراءة سطرية غير متزامنة من الخرج والخطأ معًا: لا تعتمد على أحداث .NET
        $outTask = $process.StandardOutput.ReadLineAsync()
        $errTask = $process.StandardError.ReadLineAsync()
        $deadline = $null
        if ($TimeoutSec -gt 0) { $deadline = (Get-Date).AddSeconds($TimeoutSec) }
        while ($true) {
            $progress = $false
            if ($null -ne $outTask -and $outTask.IsCompleted) {
                $line = $null
                try { $line = $outTask.Result } catch { $line = $null }
                if ($null -eq $line) { $outTask = $null }
                else {
                    Add-ErpProcessLine $outLines $line
                    $outTask = $process.StandardOutput.ReadLineAsync()
                }
                $progress = $true
            }
            if ($null -ne $errTask -and $errTask.IsCompleted) {
                $line = $null
                try { $line = $errTask.Result } catch { $line = $null }
                if ($null -eq $line) { $errTask = $null }
                else {
                    Add-ErpProcessLine $errLines $line
                    $errTask = $process.StandardError.ReadLineAsync()
                }
                $progress = $true
            }
            if ($null -eq $outTask -and $null -eq $errTask) { break }
            if ($deadline -and (Get-Date) -gt $deadline) {
                try { $process.Kill() } catch { }
                try { $null = $process.WaitForExit(2000) } catch { }
                $null = $errLines.Add("انتهت المهلة ($TimeoutSec ثانية) قبل انتهاء الأمر.")
                return [pscustomobject]@{ ExitCode = -2; Output = ($outLines -join "`n"); Error = ($errLines -join "`n") }
            }
            if (-not $progress) { Start-Sleep -Milliseconds 40 }
        }
        $process.WaitForExit()
        # اللي فاضل من الخرج: سطر أخير بلا newline، أو نص اتحبس في المخزن ومساب
        # من القراءة المتقطّعة (stderr في PS 5.1). يُقرأ كامل هنا فيُحفظ في اللوج.
        try {
            $tail = $process.StandardOutput.ReadToEnd()
            if (-not [string]::IsNullOrEmpty($tail)) {
                foreach ($line in ($tail -split "\r?\n")) { Add-ErpProcessLine $outLines $line }
            }
        } catch { }
        try {
            $tailError = $process.StandardError.ReadToEnd()
            if (-not [string]::IsNullOrEmpty($tailError)) {
                foreach ($line in ($tailError -split "\r?\n")) { Add-ErpProcessLine $errLines $line }
            }
        } catch { }
        return [pscustomobject]@{ ExitCode = $process.ExitCode; Output = ($outLines -join "`n"); Error = ($errLines -join "`n") }
    } finally {
        # الحماية هنا مقصودة: HasExited يرمي استثناءً لو العملية لم تبدأ أصلًا،
        # وكان ذلك يظهر كخطأ «null» غامض بدل رسالة واضحة.
        try { if ($process -and -not $process.HasExited) { $process.Kill() } } catch { }
        try { if ($process) { $process.Dispose() } } catch { }
    }
}

function Format-ErpStepFailure {
    <#
      نص فشل خطوة من نتيجة عملية: كود الخروج + آخر TailLines سطر من الخرج
      (stderr ثم stdout). الخرج الكامل أصلًا بيتكتب في اللوج سطرًا سطرًا وقت
      التشغيل، فالنص ده بيوري السبب فورًا بلا ما يغرق التقرير.
      مابيرجعش فاضي أبدًا: خطوة فاشلة بلا سبب مكتوب = خطوة مش قابلة للتشخيص،
      وده كان حال migrate بالظبط.
    #>
    param([string]$Step, $Result, [int]$TailLines = 40)
    if ($null -eq $Result) { return ($Step + ": لا نتيجة من الأمر.") }
    $lines = @()
    if (-not [string]::IsNullOrWhiteSpace([string]$Result.Error)) {
        $lines += "— stderr:"
        $lines += @([string]$Result.Error -split "\r?\n")
    }
    if (-not [string]::IsNullOrWhiteSpace([string]$Result.Output)) {
        $lines += "— stdout:"
        $lines += @([string]$Result.Output -split "\r?\n")
    }
    $lines = @($lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $code = 0
    try { $code = [int]$Result.ExitCode } catch { $code = -1 }
    if ($lines.Count -eq 0) {
        return ($Step + ": العملية خرجت بكود " + $code + " بدون أي مخرجات.")
    }
    $total = $lines.Count
    $tail = $lines
    if ($TailLines -gt 0 -and $total -gt $TailLines) { $tail = @($lines[($total - $TailLines)..($total - 1)]) }
    $header = $Step + ": العملية خرجت بكود " + $code + "."
    if ($tail.Count -lt $total) {
        $header += (" (آخر " + $tail.Count + " سطر من " + $total + " — الخرج الكامل في اللوج فوق)")
    }
    return ($header + "`n" + ($tail -join "`n"))
}

function Complete-ErpProcessResult {
    <#
      عقد واحد لنتيجة أي عملية: ExitCode وOutput وError موجودين دائمًا.
      الأداة كانت بترجع أشكالًا مختلفة حسب المسار (Invoke-Process /
      Invoke-ProcessLive / Invoke-ErpManage)، فأي كود بيقرأ Output كان بياخد
      $null ويطلّع رسالة فشل فاضية.
    #>
    param($Result)
    if ($null -eq $Result) {
        return [pscustomobject]@{
            ExitCode = -3
            Output   = ""
            Error    = "لم يرجع الأمر أي نتيجة — تحقق من مسار بايثون ومن مجلد المشروع."
        }
    }
    if ($null -eq $Result.PSObject.Properties["ExitCode"]) { $Result | Add-Member -NotePropertyName ExitCode -NotePropertyValue -3 -Force }
    if ($null -eq $Result.PSObject.Properties["Output"]) { $Result | Add-Member -NotePropertyName Output -NotePropertyValue "" -Force }
    if ($null -eq $Result.PSObject.Properties["Error"]) { $Result | Add-Member -NotePropertyName Error -NotePropertyValue "" -Force }
    return $Result
}

function Get-PythonExe {
    <# بايثون البرنامج: venv ثم backend\.venv ثم python في PATH #>
    param([string]$AppRoot)
    if (-not $AppRoot) { $AppRoot = Get-AppRoot }
    # وضع العميل: "بايثون" هو الملف التنفيذي المترجم نفسه (لا بايثون على جهاز العميل)
    $clientExe = Join-Path $AppRoot "erp-backend.exe"
    if (Test-Path -LiteralPath $clientExe -PathType Leaf) { return $clientExe }
    $candidates = @(
        (Join-Path $AppRoot ".venv\Scripts\python.exe"),
        (Join-Path $AppRoot "backend\.venv\Scripts\python.exe"),
        (Join-Path $AppRoot "runtime\python.exe")
    )
    # تثبيت بايثون التلقائي (للمستخدم الحالي) لا يضيفه إلى PATH دائمًا في هذه الجلسة
    if ($env:LOCALAPPDATA) {
        $programsPython = Join-Path $env:LOCALAPPDATA "Programs\Python"
        if (Test-Path -LiteralPath $programsPython -PathType Container) {
            $dirs = @(Get-ChildItem -LiteralPath $programsPython -Directory -Filter "Python3*" -ErrorAction SilentlyContinue | Sort-Object -Property Name -Descending)
            foreach ($dir in $dirs) { $candidates += (Join-Path $dir.FullName "python.exe") }
        }
    }
    if ($env:ProgramFiles) {
        $machinePython = Join-Path $env:ProgramFiles "Python312"
        $candidates += (Join-Path $machinePython "python.exe")
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    foreach ($name in @("python.exe", "python", "python3")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command -and $command.Source) { return $command.Source }
    }
    return $null
}

function Test-PortFree {
    param([int]$Port, [string]$BindAddress = "0.0.0.0")
    $listener = $null
    try {
        $address = [System.Net.IPAddress]::Any
        if ($BindAddress -and $BindAddress -ne "0.0.0.0") {
            $parsed = $null
            if ([System.Net.IPAddress]::TryParse($BindAddress, [ref]$parsed)) { $address = $parsed }
        }
        $listener = New-Object System.Net.Sockets.TcpListener($address, $Port)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { try { $listener.Stop() } catch { } }
    }
}

function Invoke-HttpProbe {
    param([string]$Url, [int]$TimeoutSec = 3)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return [pscustomobject]@{ Ok = $true; Status = [int]$response.StatusCode; Error = "" }
    } catch {
        return [pscustomobject]@{ Ok = $false; Status = 0; Error = $_.Exception.Message }
    }
}

function Wait-HttpReady {
    <# ينتظر حتى يرد العنوان بنجاح (أو ينتهي الوقت) #>
    param([string]$Url, [int]$TimeoutSec = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $probe = Invoke-HttpProbe -Url $Url -TimeoutSec 3
        if ($probe.Ok -and $probe.Status -ge 200 -and $probe.Status -lt 500) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Get-LocalIPv4 {
    <# عناوين الجهاز على الشبكة المحلية لعرض روابط الاستخدام #>
    $addresses = @()
    try {
        $addresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
            Select-Object -ExpandProperty IPAddress -Unique)
    } catch {
        try {
            $addresses = @([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
                Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork } |
                ForEach-Object { $_.ToString() })
        } catch { }
    }
    return $addresses
}

function Format-FileSize {
    param([double]$Bytes)
    if ($Bytes -ge 1GB) { return ("{0:N1} جيجابايت" -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ("{0:N1} ميجابايت" -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ("{0:N0} كيلوبايت" -f ($Bytes / 1KB)) }
    return ("{0:N0} بايت" -f $Bytes)
}

function Test-IsAdministrator {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}
