# ============================================================
#  منطق تشغيل Admrail ERP v3 على ويندوز (يستدعيه Start-Admrail.cmd)
#
#  الخطوات بالترتيب: الترخيص، ثم قراءة .env، ثم migrate، ثم collectstatic
#  (مرة واحدة)، ثم الخادم على 127.0.0.1، ثم فتح المتصفح.
#  كل خطوة تفشل برسالة عربية تشرح السبب وما يُفعل، وتُسجَّل في مجلد logs.
#
#  المعاملات:  -NoBrowser   لا تفتح المتصفح (للفحص الآلي)
#              -SkipMigrate لا تشغّل migrate (تشخيص فقط)
# ============================================================
#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$SkipMigrate
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# حزمة عميل: البوابة واجبة دائمًا مهما كان في .env (الملكية للعميل هناك).
$env:ERP_CLIENT_PACKAGE = "1"

$Root = $PSScriptRoot
$LogDir = Join-Path $Root 'logs'
if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }

function Remove-OldLogs([string]$Directory, [string]$Pattern, [int]$Keep) {
    <# تدوير السجلات: يحتفظ بأحدث $Keep ملفًا ويحذف الأقدم. السجلات بلا تدوير
       تملأ قرص العميل بعد شهور، وأول ما يقع هو النسخ الاحتياطي. #>
    try {
        $files = Get-ChildItem -LiteralPath $Directory -Filter $Pattern -File -ErrorAction Stop |
            Sort-Object LastWriteTime -Descending
        if ($files.Count -le $Keep) { return }
        $files | Select-Object -Skip $Keep | ForEach-Object {
            try { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop } catch { }
        }
    } catch { }
}

Remove-OldLogs $LogDir 'launcher-*.log' 10
Remove-OldLogs $LogDir 'server-*.log' 20
$LogFile = Join-Path $LogDir ('launcher-{0}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))

function Write-Log([string]$Message) {
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    try { Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 } catch { }
}

function Write-Step([string]$Message) {
    Write-Host ''
    Write-Host $Message -ForegroundColor Cyan
    Write-Log $Message
}

function Stop-WithError([string]$Message, [string]$Hint = '') {
    Write-Log ('خطأ: ' + $Message)
    Write-Host ''
    Write-Host ('خطأ: ' + $Message) -ForegroundColor Red
    if ($Hint) { Write-Host $Hint -ForegroundColor Yellow }
    Write-Host ''
    Write-Host ('سجل التشغيل: ' + $LogFile)
    exit 1
}

function Import-EnvFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        Stop-WithError 'ملف الإعدادات .env غير موجود بجوار ملف التشغيل.' 'اطلب نسخة .env من المورّد، أو انسخها من الحزمة الأصلية.'
    }
    $count = 0
    foreach ($raw in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $line = $raw.Trim()
        if (-not $line) { continue }
        if ($line.StartsWith('#')) { continue }
        $index = $line.IndexOf('=')
        if ($index -lt 1) { continue }
        $key = $line.Substring(0, $index).Trim()
        $value = $line.Substring($index + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value.Substring(0, 1)
            $last = $value.Substring($value.Length - 1, 1)
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        [Environment]::SetEnvironmentVariable($key, $value, 'Process')
        $count++
    }
    Write-Log ('قراءة {0} مفتاحًا من {1}' -f $count, $Path)
}

function Get-MachineId {
    try {
        $guid = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid -ErrorAction Stop).MachineGuid
        if ($guid) { return [string]$guid }
    } catch { }
    if ($env:COMPUTERNAME) { return [string]$env:COMPUTERNAME }
    return ''
}

function Test-PortFree([int]$PortNumber) {
    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $PortNumber)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { try { $listener.Stop() } catch { } }
    }
}

function Test-UrlReady([string]$Url) {
    # HttpWebRequest بلا بروكسي: إعدادات بروكسي النظام لا تُعطّل فحص 127.0.0.1.
    try {
        $request = [System.Net.HttpWebRequest]::Create($Url)
        $request.Proxy = $null
        $request.Timeout = 2500
        $request.ReadWriteTimeout = 2500
        $response = $request.GetResponse()
        $status = [int]$response.StatusCode
        $response.Close()
        return ($status -eq 200)
    } catch {
        return $false
    }
}

Write-Host ''
Write-Host '  Admrail ERP v3' -ForegroundColor Green
Write-Host '  ----------------------------------------' -ForegroundColor DarkGray
Write-Log 'بدء التشغيل'

$exe = Join-Path $Root 'backend\erp-backend.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    Stop-WithError 'الخلفية المترجمة غير موجودة: backend\erp-backend.exe' 'الحزمة تُنقل كمجلد كامل. لا تنقل الملف التنفيذي وحده.'
}

Import-EnvFile (Join-Path $Root '.env')

# مسارات الحزمة تُضبط هنا، فلا تعتمد الخلفية على مجلدها القديم وقت البناء.
$env:ENV_FILE = Join-Path $Root '.env'
$env:FRONTEND_DIST = Join-Path $Root 'frontend\dist'
$env:ERP_STATIC_ROOT = Join-Path $Root 'static'
$env:ERP_MEDIA_ROOT = Join-Path $Root 'media'
$env:BACKUP_DIR = Join-Path $Root 'backups'
$env:ERP_LICENSE_FILE = Join-Path $Root 'license\license.json'
$env:ERP_MACHINE_ID = Get-MachineId
$env:DJANGO_SETTINGS_MODULE = 'erp_v3.settings'
foreach ($dir in @($env:ERP_STATIC_ROOT, $env:ERP_MEDIA_ROOT, $env:BACKUP_DIR)) {
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
}
if (-not (Test-Path -LiteralPath $env:FRONTEND_DIST)) {
    Stop-WithError 'مجلد الواجهة غير موجود: frontend\dist' 'الحزمة تُنقل كمجلد كامل كما وصلت.'
}
if (-not $env:DATABASE_URL) {
    Stop-WithError 'DATABASE_URL غير مضبوط في .env.' 'مثال: postgresql://erp:كلمةالسر@127.0.0.1:5432/erp_v3'
}

# 1) الترخيص: يُفحص ويُطبع، ولا يمنع التشغيل أبدًا. قرار أحمد (١٧ ديسمبر):
# بيانات العميل لا تُحبس مقابل فلوس. ترخيص منتهٍ أو ناقص أو تالف = قراءة فقط
# داخل البرنامج، والنسخ الاحتياطي والاسترجاع يعملان. توقيف التشغيل هنا كان
# يحبس البيانات، فلم يبق منه شيء.
if ("$env:LICENSE_ENFORCEMENT".ToLower() -eq 'off') {
    Write-Step 'فحص الترخيص متوقف (LICENSE_ENFORCEMENT=off).'
} else {
    Write-Step 'فحص الترخيص...'
    & $exe license_check
    if ($LASTEXITCODE -ne 0) {
        Write-Step 'تعذّر فحص الترخيص — البرنامج سيفتح بوضع القراءة فقط.'
    }
}

# 2) قاعدة البيانات: كل تشغيل يطبّق أي ترحيل جديد، فالتحديث لا يحتاج خطوة يدوية.
if (-not $SkipMigrate) {
    Write-Step 'تحديث قاعدة البيانات...'
    & $exe migrate --noinput
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError 'تعذّر تحديث قاعدة البيانات.' 'تأكد أن PostgreSQL يعمل، وأن DATABASE_URL في .env صحيح: المستخدم وكلمة السر واسم القاعدة والمنفذ.'
    }
}

# 3) ملفات الواجهة الثابتة: تُجهَّز مرة واحدة وتُحدَّث تلقائيًا مع أي إصدار جديد.
$adminCss = Join-Path $env:ERP_STATIC_ROOT 'admin\css\base.css'
if (-not (Test-Path -LiteralPath $adminCss)) {
    Write-Step 'تجهيز ملفات النظام الثابتة (مرة واحدة)...'
    & $exe collectstatic --noinput | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError 'تعذّر تجهيز ملفات static.' 'راجع صلاحيات الكتابة على مجلد الحزمة.'
    }
}

# 4) المنفذ
$port = 8000
if ($env:PORT) {
    $parsed = 0
    if ([int]::TryParse($env:PORT, [ref]$parsed) -and $parsed -ge 1 -and $parsed -le 65535) { $port = $parsed }
}
if (-not (Test-PortFree $port)) {
    Stop-WithError ('المنفذ {0} مستخدم بالفعل — يبدو أن نسخة من البرنامج تعمل.' -f $port) ('إن كان البرنامج يعمل، افتح المتصفح على http://127.0.0.1:{0}/ . وإلا أغلق النسخة الأخرى، أو غيّر PORT في .env.' -f $port)
}

# 5) الخادم — ملتصق بنافذة التشغيل: إغلاق النافذة يوقفه.
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$serverLog = Join-Path $LogDir ('server-{0}.log' -f $stamp)
$serverErr = Join-Path $LogDir ('server-{0}.err.log' -f $stamp)
Write-Step ('تشغيل الخادم على http://127.0.0.1:{0}/' -f $port)
$server = Start-Process -FilePath $exe -ArgumentList @('serve', '--host', '127.0.0.1', '--port', "$port") -WorkingDirectory $Root -RedirectStandardOutput $serverLog -RedirectStandardError $serverErr -PassThru -NoNewWindow

$url = 'http://127.0.0.1:{0}/' -f $port
$ready = $false
try {
    for ($i = 0; $i -lt 60; $i++) {
        if ($server.HasExited) { break }
        if (Test-UrlReady $url) { $ready = $true; break }
        Start-Sleep -Milliseconds 800
    }
    if (-not $ready) {
        Write-Host ''
        Write-Host 'آخر سطور سجل الخادم:' -ForegroundColor DarkGray
        foreach ($file in @($serverErr, $serverLog)) {
            if (Test-Path -LiteralPath $file) {
                Get-Content -LiteralPath $file -Tail 15 -Encoding UTF8 | ForEach-Object { Write-Host $_ }
            }
        }
        Stop-WithError 'الخادم لم يبدأ خلال 45 ثانية.' ('راجع السجل الكامل: ' + $serverErr)
    }

    if (-not $NoBrowser) { try { Start-Process $url | Out-Null } catch { Write-Log 'تعذّر فتح المتصفح تلقائيًا' } }

    Write-Host ''
    Write-Host ('البرنامج يعمل الآن: ' + $url) -ForegroundColor Green
    Write-Host 'لا تغلق هذه النافذة أثناء العمل. لإيقاف البرنامج: أغلق هذه النافذة أو اضغط Ctrl+C.' -ForegroundColor Yellow
    Write-Host ('سجل الخادم: ' + $serverLog)
    Write-Log ('الخادم يعمل على ' + $url)

    while (-not $server.HasExited) { Start-Sleep -Seconds 2 }
    Write-Host 'توقف الخادم.' -ForegroundColor Yellow
    Write-Log 'توقف الخادم'
} finally {
    if ($server -and -not $server.HasExited) {
        try { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue } catch { }
    }
}
