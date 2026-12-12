<#
.SYNOPSIS
    مشغّل ERP-v3 للعميل - دوسة واحدة تشغّل البرنامج وتفتح المتصفح.

.DESCRIPTION
    يشتغل من جذر حزمة العميل (نفس مجلد «تشغيل البرنامج.cmd»):

      1. تجهيز المجلدات: config / license / backups / data / logs.
      2. قراءة config\.env - ولو مش موجود ينشئه بمفاتيح عشوائية ويطلب ملء قاعدة البيانات.
      3. التأكد من الترخيص (تاريخ الانتهاء) قبل التشغيل.
      4. التأكد من الوصول لقاعدة البيانات.
      5. تحديث قاعدة البيانات (migrate).
      6. تشغيل الخلفية المترجمة على 127.0.0.1 - وهي نفسها تخدم الواجهة.
      7. فتح المتصفح.

    كل الرسائل بالعربي، وكل خطوة تُسجَّل في logs\launcher-*.log.

.PARAMETER Stop
    يوقف البرنامج الشغّال بدل تشغيله.

.PARAMETER Port
    منفذ مختلف عن المنفذ في launcher.json (اختياري).

.EXAMPLE
    .\launcher.ps1
    .\launcher.ps1 -Stop
#>
[CmdletBinding()]
param(
    [switch]$Stop,
    [int]$Port = 0,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$AppDir     = Join-Path $Root "app"
$WebDir     = Join-Path $Root "web"
$CfgDir     = Join-Path $Root "config"
$EnvFile    = Join-Path $CfgDir ".env"
$EnvExample = Join-Path $CfgDir ".env.example"
$LicenseDir = Join-Path $Root "license"
$BackupsDir = Join-Path $Root "backups"
$DataDir    = Join-Path $Root "data"
$MediaDir   = Join-Path $DataDir "media"
$StaticDir  = Join-Path $Root "static"
$LogsDir    = Join-Path $Root "logs"
$PidFile    = Join-Path $DataDir "server.pid"
$CfgPath    = Join-Path $Root "launcher.json"
$Stamp      = Get-Date -Format "yyyyMMdd"
$LauncherLog = Join-Path $LogsDir ("launcher-" + $Stamp + ".log")
$ServerOut   = Join-Path $LogsDir ("server-" + $Stamp + ".out.log")
$ServerErr   = Join-Path $LogsDir ("server-" + $Stamp + ".err.log")
$MigrateLog  = Join-Path $LogsDir ("migrate-" + $Stamp + ".log")

foreach ($dir in @($CfgDir, $LicenseDir, $BackupsDir, $DataDir, $MediaDir, $LogsDir)) {
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
}

function Write-Line {
    param([string]$Text = "", [string]$Color = "Gray")
    Write-Host $Text -ForegroundColor $Color
    try { Add-Content -Path $LauncherLog -Value ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Text) -Encoding UTF8 } catch { }
}

function Write-Step {
    param([string]$Number, [string]$Text)
    Write-Line ""
    Write-Line ("[" + $Number + "] " + $Text) "Cyan"
}

function Write-Ok { param([string]$Text) Write-Line ("      " + $Text) "Green" }
function Write-Note { param([string]$Text) Write-Line ("      " + $Text) "Yellow" }

function Stop-WithError {
    param([string]$Message, [string[]]$Hints = @())
    Write-Line ""
    Write-Line ("[خطأ] " + $Message) "Red"
    foreach ($hint in $Hints) { Write-Line ("      - " + $hint) "Yellow" }
    Write-Line ""
    Write-Line ("      سجل التشغيل: " + $LauncherLog) "DarkGray"
    Write-Line ""
    try { Read-Host "اضغط Enter للإغلاق" | Out-Null } catch { }
    exit 1
}

function New-RandomText {
    param([int]$Bytes = 48)
    $buffer = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    return ([Convert]::ToBase64String($buffer)).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function New-FernetKey {
    # مفتاح تشفير النسخ الاحتياطية: 32 بايت بترميز urlsafe base64 (شكل Fernet).
    $buffer = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    return ([Convert]::ToBase64String($buffer)).Replace("+", "-").Replace("/", "_")
}

function Read-EnvMap {
    param([string]$Path)
    $map = @{}
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        $text = $line.Trim()
        if (-not $text -or $text.StartsWith("#") -or -not $text.Contains("=")) { continue }
        if ($text.StartsWith("export ")) { $text = $text.Substring(7).Trim() }
        $index = $text.IndexOf("=")
        $key = $text.Substring(0, $index).Trim()
        $value = $text.Substring($index + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value.Substring(0, 1)
            $last = $value.Substring($value.Length - 1, 1)
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        if ($value.Contains(" #")) { $value = $value.Split(" #")[0].TrimEnd() }
        if ($key) { $map[$key] = $value }
    }
    return $map
}

function Set-EnvValue {
    param([string]$Path, [string]$Key, [string]$Value)
    $pattern = "^\s*#?\s*" + [regex]::Escape($Key) + "\s*="
    $lines = @(Get-Content -LiteralPath $Path -Encoding UTF8)
    $found = $false
    $out = foreach ($line in $lines) {
        if ($line -match $pattern) { $found = $true; "$Key=$Value" } else { $line }
    }
    if (-not $found) { $out = @($out) + "$Key=$Value" }
    Set-Content -LiteralPath $Path -Value $out -Encoding UTF8
}

function Get-LauncherConfig {
    $config = @{
        exe            = ""
        port           = 8000
        serve_args     = @("serve", "--host", "0.0.0.0", "--port", "{port}")
        migrate_args   = @("migrate", "--noinput")
        run_migrations = $true
        license_check  = $true
        open_browser   = $true
    }
    if (Test-Path -LiteralPath $CfgPath) {
        try {
            $raw = Get-Content -LiteralPath $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($name in $raw.PSObject.Properties.Name) { $config[$name] = $raw.$name }
        } catch {
            Write-Note "launcher.json غير صالح - هستخدم الإعدادات الافتراضية."
        }
    }
    return $config
}

function Resolve-Executable {
    param($Config)
    if ($Config.exe) {
        $candidate = Join-Path $AppDir $Config.exe
        if (-not (Test-Path -LiteralPath $candidate)) {
            Stop-WithError ("الملف التنفيذي " + $Config.exe + " مش موجود في مجلد app.") @(
                "الحزمة ناقصة أو الملف اتحرك من مكانه.",
                "راجع مجلد app - لازم يكون فيه الملف التنفيذي ومكتباته."
            )
        }
        return $candidate
    }
    $found = @(Get-ChildItem -LiteralPath $AppDir -Filter *.exe -File -ErrorAction SilentlyContinue)
    if ($found.Count -eq 0) {
        Stop-WithError "مفيش ملف تنفيذي في مجلد app." @("الحزمة مش مكتملة - اطلب نسخة جديدة.")
    }
    if ($found.Count -gt 1) {
        Stop-WithError ("فيه أكتر من ملف تنفيذي في app: " + (($found | ForEach-Object Name) -join ", ")) @(
            "افتح launcher.json وحدّد اسم الملف الصح في السطر exe."
        )
    }
    return $found[0].FullName
}

function Get-RunningProcess {
    if (Test-Path -LiteralPath $PidFile) {
        $raw = (Get-Content -LiteralPath $PidFile -Raw).Trim()
        if ($raw -match '^\d+$') {
            $proc = Get-Process -Id ([int]$raw) -ErrorAction SilentlyContinue
            if ($proc -and -not $proc.HasExited) { return $proc }
        }
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    }
    $fallback = @(Get-Process -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            if ($_.Path -and $_.Path.StartsWith($AppDir, [System.StringComparison]::OrdinalIgnoreCase)) { $_ }
        } catch { }
    })
    if ($fallback.Count -gt 0) { return $fallback[0] }
    return $null
}

function Stop-Erp {
    $proc = Get-RunningProcess
    if (-not $proc) {
        Write-Line "البرنامج مش شغّال أصلًا - مفيش حاجة تتقفل." "Yellow"
        return
    }
    Write-Line ("بإقفال البرنامج (رقم العملية " + $proc.Id + ") ...") "Yellow"
    try {
        Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        Write-Line "تم إقفال البرنامج." "Green"
    } catch {
        Stop-WithError "مقدرتش أقفل البرنامج." @(
            "افتح Task Manager واقفل العملية يدويًا.",
            "أو أعد تشغيل الجهاز."
        )
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}

function Test-PortFree {
    param([int]$Candidate)
    try {
        $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Candidate)
        $listener.Start()
        $listener.Stop()
        return $true
    } catch {
        return $false
    }
}

function Test-ServerUp {
    param([int]$Candidate)
    try {
        $response = Invoke-WebRequest -Uri ("http://127.0.0.1:" + $Candidate + "/") -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        return ($response.StatusCode -ge 200)
    } catch {
        $webResponse = $_.Exception.Response
        if ($webResponse -and $webResponse.StatusCode) { return $true }
        return $false
    }
}

function Get-LogTail {
    param([string[]]$Paths, [int]$Lines = 12)
    $chunks = @()
    foreach ($path in $Paths) {
        if (Test-Path -LiteralPath $path) {
            $chunks += @(Get-Content -LiteralPath $path -Tail $Lines -ErrorAction SilentlyContinue)
        }
    }
    return $chunks
}

function Test-License {
    param($Config)
    if (-not $Config.license_check) {
        Write-Note "فحص الترخيص متوقف في launcher.json (نسخة تجربة/اختبار)."
        return
    }
    $files = @(Get-ChildItem -LiteralPath $LicenseDir -File -ErrorAction SilentlyContinue |
        Where-Object { @(".lic", ".license", ".licence", ".json", ".key") -contains $_.Extension.ToLower() })
    if ($files.Count -eq 0) {
        Stop-WithError "ملف الترخيص مش موجود في مجلد license." @(
            "حط ملف الترخيص اللي وصلك في مجلد license ثم شغّل الملف تاني.",
            "لو دي نسخة اختبار عندك: افتح launcher.json وخلي license_check = false."
        )
    }
    $expiry = $null
    foreach ($file in $files) {
        try {
            $json = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        } catch {
            continue
        }
        foreach ($name in @("expires_at", "expiry", "expires", "exp", "valid_until", "end_date", "not_after")) {
            if ($json.PSObject.Properties.Name -contains $name -and $json.$name) { $expiry = $json.$name; break }
        }
        if ($expiry) { break }
    }
    if (-not $expiry) {
        Write-Note "مقدرتش أقرا تاريخ انتهاء الترخيص - البرنامج نفسه هيتحقق منه عند التشغيل."
        return
    }
    $date = $null
    if ($expiry -is [datetime]) {
        $date = $expiry
    } elseif ("$expiry" -match '^\d{10,13}$') {
        $seconds = [int64]"$expiry"
        if ($seconds -gt 99999999999) { $seconds = [int64]($seconds / 1000) }
        $date = [System.DateTimeOffset]::FromUnixTimeSeconds($seconds).LocalDateTime
    } else {
        try {
            $date = [datetime]::Parse("$expiry", [System.Globalization.CultureInfo]::InvariantCulture)
        } catch {
            $date = $null
        }
    }
    if (-not $date) {
        Write-Note "تاريخ انتهاء الترخيص غير مقروء - البرنامج نفسه هيتحقق منه عند التشغيل."
        return
    }
    if ($date -lt (Get-Date)) {
        Stop-WithError ("الترخيص منتهي - آخر يوم كان " + $date.ToString("yyyy-MM-dd") + ".") @(
            "اطلب ترخيص جديد وحدّث الملف في مجلد license.",
            "البيانات اللي في قاعدة البيانات مش متأثرة."
        )
    }
    Write-Ok ("الترخيص ساري لحد " + $date.ToString("yyyy-MM-dd"))
}

function Test-Database {
    param([string]$Url)
    $match = [regex]::Match($Url, '^postgres(?:ql)?://(?<user>[^:/@]*)(?::(?<pass>[^@]*))?@(?<host>[^:/?]+)(?::(?<port>\d+))?/(?<db>[^?]*)')
    if (-not $match.Success) {
        Stop-WithError "DATABASE_URL في config\.env مش مكتوب صح." @(
            "الشكل المطلوب: postgres://user:password@server:5432/erp_v3"
        )
    }
    $dbHost = $match.Groups["host"].Value
    $dbPort = 5432
    if ($match.Groups["port"].Success) { $dbPort = [int]$match.Groups["port"].Value }
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync($dbHost, $dbPort)
        if (-not $task.Wait(5000)) { throw "timeout" }
        Write-Ok ("قاعدة البيانات متاحة على " + $dbHost + ":" + $dbPort)
    } catch {
        Stop-WithError ("مش قادر أوصل لقاعدة البيانات على " + $dbHost + ":" + $dbPort + ".") @(
            "اتأكد إن خدمة PostgreSQL شغّالة على السيرفر.",
            "اتأكد من العنوان والمنفذ والمستخدم وكلمة السر في config\.env.",
            "لو قاعدة البيانات على جهاز تاني: افتح المنفذ 5432 في جدار الحماية."
        )
    } finally {
        $client.Close()
    }
}

function Invoke-Migrations {
    param($Config, [string]$ExePath)
    if (-not $Config.run_migrations) {
        Write-Note "تحديث قاعدة البيانات متوقف في launcher.json."
        return
    }
    $arguments = @($Config.migrate_args)
    if ($arguments.Count -eq 0) { $arguments = @("migrate", "--noinput") }
    $proc = Start-Process -FilePath $ExePath -ArgumentList $arguments -WorkingDirectory $AppDir `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput $MigrateLog -RedirectStandardError ($MigrateLog + ".err")
    # مهلة صريحة: لو الأمر مش أمر manage (الملف التنفيذي بدأ يخدم بدل ما يخرج)
    # يتقفل بدل ما النافذة تعلّق للأبد.
    $finished = $proc.WaitForExit(180000)
    if (-not $finished) {
        try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
        Stop-WithError "أمر تحديث قاعدة البيانات علّق أكتر من 3 دقايق واتقفل." @(
            "لو البناء ده مش بيقبل أوامر manage: افتح launcher.json وخلي run_migrations = false.",
            "السجل: " + $MigrateLog
        )
    }
    if ($proc.ExitCode -ne 0) {
        $tail = Get-LogTail -Paths @($MigrateLog + ".err", $MigrateLog) -Lines 10
        Stop-WithError "فشل تحديث قاعدة البيانات (migrate)." (@(
            "آخر سطور الرسالة:"
        ) + $tail + @(
            "لو البناء ده مفيهوش أوامر manage: افتح launcher.json وخلي run_migrations = false.",
            "لو المشكلة في قاعدة البيانات: راجع DATABASE_URL في config\.env."
        ))
    }
    Write-Ok "قاعدة البيانات محدَّثة."
}

# ============================ البداية ============================
Write-Line ""
Write-Line "==============================================" "Cyan"
Write-Line "   ERP-v3 - نظام إدارة موارد المؤسسات" "Cyan"
Write-Line "==============================================" "Cyan"

if ($Stop) {
    Stop-Erp
    Write-Line ""
    try { Read-Host "اضغط Enter للإغلاق" | Out-Null } catch { }
    exit 0
}

$Config = Get-LauncherConfig
if ($Port -gt 0) { $Config.port = $Port }
$ExePath = Resolve-Executable -Config $Config

Write-Step "1/7" "فحص التشغيل الحالي"
$running = Get-RunningProcess
if ($running) {
    $url = "http://127.0.0.1:" + $Config.port + "/"
    Write-Ok ("البرنامج شغّال بالفعل (رقم العملية " + $running.Id + ").")
    Write-Line ("      العنوان: " + $url) "Green"
    if (-not $NoBrowser -and $Config.open_browser) { Start-Process $url }
    exit 0
}
Write-Ok "مفيش نسخة شغّالة - هنبدأ من جديد."

Write-Step "2/7" "الإعدادات (config\.env)"
if (-not (Test-Path -LiteralPath $EnvFile)) {
    if (-not (Test-Path -LiteralPath $EnvExample)) {
        Stop-WithError "ملف config\.env.example مش موجود - الحزمة ناقصة." @("اطلب نسخة جديدة من الحزمة.")
    }
    Copy-Item -LiteralPath $EnvExample -Destination $EnvFile -Force
    Set-EnvValue -Path $EnvFile -Key "SECRET_KEY" -Value (New-RandomText -Bytes 48)
    Set-EnvValue -Path $EnvFile -Key "BACKUP_ENCRYPTION_KEY" -Value (New-FernetKey)
    Write-Note "أنشأت config\.env جديد بمفاتيح عشوائية."
    Write-Note "افتح الملف واملأ DATABASE_URL (عنوان قاعدة البيانات وكلمة السر) ثم شغّل الملف تاني."
    try { Start-Process notepad.exe $EnvFile } catch { }
    Write-Line ""
    try { Read-Host "اضغط Enter للإغلاق" | Out-Null } catch { }
    exit 0
}

$envMap = Read-EnvMap -Path $EnvFile

$secret = ""
if ($envMap.ContainsKey("SECRET_KEY")) { $secret = $envMap["SECRET_KEY"] }
if (-not $secret -or $secret.Length -lt 24 -or $secret -eq "change-me-to-a-long-random-secret") {
    Set-EnvValue -Path $EnvFile -Key "SECRET_KEY" -Value (New-RandomText -Bytes 48)
    Write-Note "SECRET_KEY كان ناقص أو نائب - أنشأت واحد عشوائي وحفظته في config\.env."
    $envMap = Read-EnvMap -Path $EnvFile
}

$backupKey = ""
if ($envMap.ContainsKey("BACKUP_ENCRYPTION_KEY")) { $backupKey = $envMap["BACKUP_ENCRYPTION_KEY"] }
if (-not $backupKey) {
    Set-EnvValue -Path $EnvFile -Key "BACKUP_ENCRYPTION_KEY" -Value (New-FernetKey)
    Write-Note "مفتاح تشفير النسخ الاحتياطية كان فاضي - أنشأت واحد."
    Write-Note "احفظ نسخة من المفتاح ده برة الجهاز: بدونه مفيش استعادة لأي نسخة احتياطية."
    $envMap = Read-EnvMap -Path $EnvFile
}

$databaseUrl = ""
if ($envMap.ContainsKey("DATABASE_URL")) { $databaseUrl = $envMap["DATABASE_URL"] }
if (-not $databaseUrl -or $databaseUrl -notmatch '^postgres') {
    Write-Note "DATABASE_URL مش مضبوط في config\.env."
    try { Start-Process notepad.exe $EnvFile } catch { }
    Stop-WithError "لازم تحدد قاعدة البيانات الأول." @(
        "الشكل: DATABASE_URL=postgres://user:password@server:5432/erp_v3"
    )
}
Write-Ok "الإعدادات مقروءة."

Write-Step "3/7" "الترخيص"
Test-License -Config $Config

Write-Step "4/7" "قاعدة البيانات"
Test-Database -Url $databaseUrl

Write-Step "5/7" "تحديث قاعدة البيانات"
Invoke-Migrations -Config $Config -ExePath $ExePath

Write-Step "6/7" "تشغيل البرنامج"
$chosenPort = [int]$Config.port
if (-not (Test-PortFree -Candidate $chosenPort)) {
    $free = $false
    for ($offset = 1; $offset -le 10; $offset++) {
        if (Test-PortFree -Candidate ($chosenPort + $offset)) { $chosenPort = $chosenPort + $offset; $free = $true; break }
    }
    if (-not $free) {
        Stop-WithError ("المنافذ من " + $Config.port + " لـ " + ($Config.port + 10) + " مشغولة كلها.") @(
            "اقفل البرامج اللي بتستخدم المنافذ دي، أو غيّر port في launcher.json."
        )
    }
    Write-Note ("المنفذ " + $Config.port + " مشغول - هستخدم " + $chosenPort + ".")
}

$env:ENV_FILE = $EnvFile
$env:FRONTEND_DIST = $WebDir
$env:ERP_STATIC_ROOT = $StaticDir
$env:ERP_MEDIA_ROOT = $MediaDir
$env:BACKUP_DIR = $BackupsDir
if (Test-Path -LiteralPath $StaticDir) { Write-Ok "الملفات الثابتة موجودة." } else { Write-Note "مفيش مجلد static - صفحات الإدارة هتطلع بلا تنسيق." }

# أصل الواجهة لازم يكون مسموحًا به ومصدرًا موثوقًا، وإلا يرفض Django الطلبات.
$origin = "http://127.0.0.1:" + $chosenPort
$cors = ""
if ($envMap.ContainsKey("CORS_ALLOWED_ORIGINS")) { $cors = $envMap["CORS_ALLOWED_ORIGINS"] }
if (-not $cors) { $cors = $origin } elseif ($cors -notlike ("*" + $origin + "*")) { $cors = $cors + "," + $origin }
$env:CORS_ALLOWED_ORIGINS = $cors

$allowedHosts = ""
if ($envMap.ContainsKey("ALLOWED_HOSTS")) { $allowedHosts = $envMap["ALLOWED_HOSTS"] }
if (-not $allowedHosts -or $allowedHosts -eq "*") {
    $env:ALLOWED_HOSTS = "127.0.0.1,localhost"
} else {
    foreach ($needed in @("127.0.0.1", "localhost")) {
        if ($allowedHosts -notlike ("*" + $needed + "*")) { $allowedHosts = $allowedHosts + "," + $needed }
    }
    $env:ALLOWED_HOSTS = $allowedHosts
}

$serveArgs = @($Config.serve_args)
if ($serveArgs.Count -eq 0) { $serveArgs = @("serve", "--host", "0.0.0.0", "--port", "{port}") }
$serveArgs = @($serveArgs | ForEach-Object { ("$_").Replace("{port}", "$chosenPort") })

Write-Ok ("تشغيل " + (Split-Path -Leaf $ExePath) + " ...")
$server = Start-Process -FilePath $ExePath -ArgumentList $serveArgs -WorkingDirectory $AppDir `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput $ServerOut -RedirectStandardError $ServerErr
Set-Content -LiteralPath $PidFile -Value $server.Id -Encoding ASCII

$ready = $false
for ($attempt = 0; $attempt -lt 60; $attempt++) {
    Start-Sleep -Seconds 2
    if ($server.HasExited) { break }
    if (Test-ServerUp -Candidate $chosenPort) { $ready = $true; break }
}

if (-not $ready) {
    $tail = Get-LogTail -Paths @($ServerErr, $ServerOut) -Lines 12
    if (-not $server.HasExited) { try { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue } catch { } }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    Stop-WithError "البرنامج قفل قبل ما يجهز، أو ماردّش في دقيقتين." (@(
        "آخر سطور سجل البرنامج:"
    ) + $tail + @(
        "السجل الكامل: " + $ServerErr
    ))
}

Write-Step "7/7" "فتح المتصفح"
$url = "http://127.0.0.1:" + $chosenPort + "/"
Write-Line ""
Write-Line "  البرنامج شغّال: " "Green"
Write-Line ("  " + $url) "Green"
Write-Line ""
Write-Line "  النافذة دي تقدر تقفلها - البرنامج بيفضل شغّال." "Gray"
Write-Line "  للإيقاف: دوس على «إيقاف البرنامج.cmd»." "Gray"
Write-Line ""
if (-not $NoBrowser -and $Config.open_browser) { Start-Process $url }
Start-Sleep -Seconds 2
exit 0
