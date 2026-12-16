#requires -Version 5.1
# ============================================================================
# اختبارات وضع الترخيص في أداة المالك («ترخيص» / «بدون»).
# لا تحتاج ويندوز ولا قاعدة بيانات ولا إنترنت:
#   pwsh -File tests\Test-LicenseMode.ps1        (PowerShell 7 على أي نظام)
#   powershell -ExecutionPolicy Bypass -File tests\Test-LicenseMode.ps1
# ============================================================================

$ErrorActionPreference = "Stop"
$ToolkitRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $ToolkitRoot "lib\Admrail-Common.ps1")
. (Join-Path $ToolkitRoot "lib\Admrail-LicenseMode.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        $result = & $Condition
        if ($result -eq $true) {
            Write-Host ("  [نجح]  " + $Name) -ForegroundColor Green
        } else {
            $script:Failures++
            Write-Host ("  [فشل]  " + $Name) -ForegroundColor Red
        }
    } catch {
        $script:Failures++
        Write-Host ("  [خطأ]  " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
    }
}

function New-TempAppRoot {
    <# جذر برنامج وهمي: .env + backend\license — Get-AppRoot يُثبَّت على الكاش #>
    $root = Join-Path ([System.IO.Path]::GetTempPath()) ("licensemode-test-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path (Join-Path $root "backend") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path (Join-Path $root "backend") "license") | Out-Null
    return $root
}

function Write-TestEnv {
    param([string]$Root, [string[]]$Lines)
    $path = Join-Path $Root ".env"
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($path, $Lines, $utf8)
    return $path
}

$roots = @()
try {
    Write-Host "1) بلا اختيار بعد: الافتراضي الفعلي «ترخيص» (نفس settings.py)"
    $root = New-TempAppRoot
    $roots += $root
    $script:AppRootCache = $root
    $envPath = Write-TestEnv -Root $root -Lines @("# إعداد محلي", "DEBUG=true", "DATABASE_URL=postgres://x@127.0.0.1:5432/db")
    Check "المفتاح غائب => Configured=false" { (Get-LicenseMode).Configured -eq $false }
    Check "المفتاح غائب => الوضع ترخيص (افتراضي الخادم)" { (Get-LicenseMode).Mode -eq "license" }
    Check "المفتاح غائب => الفحص مفعّل" { (Get-LicenseMode).Enforcement -eq $true }

    Write-Host "2) اختيار «بدون»: يكتب LICENSE_ENFORCEMENT=off ويحفظ بقية الملف"
    $state = Set-LicenseMode -Mode "none" -EnvPath $envPath
    Check "الوضع بعد الكتابة = none" { $state.Mode -eq "none" }
    Check "الفحص متوقف" { $state.Enforcement -eq $false }
    Check "الاختيار مسجّل (Configured)" { $state.Configured -eq $true }
    Check "السطر مكتوب off" { @(Get-Content -LiteralPath $envPath) -contains "LICENSE_ENFORCEMENT=off" }
    Check "التعليق محفوظ" { @(Get-Content -LiteralPath $envPath) -contains "# إعداد محلي" }
    Check "بقية المفاتيح كما هي" { (@(Get-Content -LiteralPath $envPath) -contains "DATABASE_URL=postgres://x@127.0.0.1:5432/db") -and (@(Get-Content -LiteralPath $envPath) -contains "DEBUG=true") }
    Check "قراءة الملف تعطي نفس الاختيار" { (Get-LicenseMode -EnvPath $envPath).Mode -eq "none" }

    Write-Host "3) التكرار لا يضيف سطرًا ثانيًا"
    $null = Set-LicenseMode -Mode "none" -EnvPath $envPath
    $null = Set-LicenseMode -Mode "none" -EnvPath $envPath
    Check "سطر واحد فقط لـLICENSE_ENFORCEMENT" { @(Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LICENSE_ENFORCEMENT\s*=' }).Count -eq 1 }

    Write-Host "4) «ترخيص» بلا ملف ترخيص: يُرفض، وبالتأكيد الصريح يُكتب on"
    $blocked = $false
    try { $null = Set-LicenseMode -Mode "license" -EnvPath $envPath } catch { $blocked = $true }
    Check "الرفض واضح والملف لم يتغيّر" { $blocked -and ((Get-LicenseMode -EnvPath $envPath).Mode -eq "none") }
    $forced = Set-LicenseMode -Mode "license" -EnvPath $envPath -AllowMissingLicense
    Check "بالتأكيد الصريح: on" { ($forced.Mode -eq "license") -and (@(Get-Content -LiteralPath $envPath) -contains "LICENSE_ENFORCEMENT=on") }
    Check "تنبيه غياب المفتاح في الملخص" { (Get-LicenseModeSummary $forced) -match "مفيش ملف ترخيص" }
    Check "تنبيه DEBUG=true مع وضع الترخيص" { (Get-LicenseModeSummary $forced) -match "DEBUG=true" }

    Write-Host "5) وجود ملف ترخيص: «ترخيص» يمر بلا تأكيد، و«بدون» بعده"
    Set-Content -LiteralPath (Join-Path (Join-Path (Join-Path $root "backend") "license") "license.json") -Value '{"payload":"{}","signature":"x"}' -Encoding UTF8
    $withFile = Set-LicenseMode -Mode "license" -EnvPath $envPath
    Check "المفتاح موجود => يمر" { ($withFile.Mode -eq "license") -and ($withFile.LicenseFile -ne $null) }
    Check "لا تنبيه غياب في الملخص" { (Get-LicenseModeSummary $withFile) -notmatch "مفيش ملف ترخيص" }
    Check "الرجوع إلى «بدون»" { (Set-LicenseMode -Mode "none" -EnvPath $envPath).Mode -eq "none" }

    Write-Host "6) ERP_LICENSE_FILE من .env يُحترم"
    New-Item -ItemType Directory -Force -Path (Join-Path $root "license") | Out-Null
    Set-Content -LiteralPath (Join-Path (Join-Path $root "license") "mine.lic") -Value 'x' -Encoding UTF8
    $custom = Write-TestEnv -Root $root -Lines @("ERP_LICENSE_FILE=license/mine.lic", "LICENSE_ENFORCEMENT=on")
    Check "الملف المخصص يُكتشف" { (Get-LicenseMode -EnvPath $custom).LicenseFile -like "*mine.lic" }

    Write-Host "7) قراءة القيم كما يقرأها settings.py"
    foreach ($pair in @(@("off", "none"), @("OFF", "none"), @(" no ", "none"), @("0", "none"), @("false", "none"), @("on", "license"), @("1", "license"), @("yes", "license"), @("", "license"), @("ON", "license"))) {
        $value = $pair[0]
        $expected = $pair[1]
        $path = Write-TestEnv -Root $root -Lines @("LICENSE_ENFORCEMENT=$value")
        Check ("LICENSE_ENFORCEMENT='" + $value + "' => " + $expected) { (Get-LicenseMode -EnvPath $path).Mode -eq $expected }
    }

    Write-Host "8) ملف .env غير موجود"
    $missing = $false
    try { $null = Set-LicenseMode -Mode "none" -EnvPath (Join-Path $root "nope.env") } catch { $missing = $true }
    Check "الكتابة ترفض بوضوح" { $missing }
    Check "الملخص يقول لم يُحدَّد بعد" { (Get-LicenseMode -EnvPath (Join-Path $root "nope.env")).EnvExists -eq $false }
} finally {
    foreach ($dir in $roots) {
        if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host ("كل الاختبارات نجحت: " + $script:Checks) -ForegroundColor Green
    exit 0
}
Write-Host ("فشل " + $script:Failures + " من " + $script:Checks) -ForegroundColor Red
exit 1
