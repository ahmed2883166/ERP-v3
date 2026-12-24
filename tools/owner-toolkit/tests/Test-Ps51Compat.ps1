#requires -Version 5.1
<#
  فاحص توافق PowerShell 5.1 — النسخة اللي بيشتغل عليها العميل (Windows PowerShell
  5.1 / .NET Framework 4.x). الأدوات بتتطور وتُختبر على pwsh 6+ (اللي فيه واجهات
  .NET Core)، فأي واجهة مش موجودة على 5.1 بتفشل عند العميل وقت الضغط على الزرار —
  زي [System.IO.Path]::GetRelativePath اللي وقّفت خطوة «لقطة الإصدار».

  يفحص ثلاثة أشياء:
    1. كل ملفات ps1 تتحلل نحويًا بلا أخطاء على 5.1.
    2. لا يوجد استخدام لواجهات .NET Core-only (قائمة محظورة، بعد تجاهل التعليقات).
    3. دوال التوافق نفسها سلوكها صحيح على مسارات فيها مسافات وعربي.

  الاستخدام:  powershell -NoProfile -File tests\Test-Ps51Compat.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"

. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Upgrade.ps1")

$script:Failures = 0
$script:Checks = 0

function Check {
    param([string]$Name, [scriptblock]$Condition)
    $script:Checks++
    try {
        if ((& $Condition) -eq $true) {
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

function Get-CodeOnly {
    <# نص الملف بلا تعليقات: الواجهة المحظورة في تعليق شرح مش خطأ #>
    param([string]$Path)
    $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
    $raw = [regex]::Replace($raw, '(?s)<#.*?#>', '')
    $raw = [regex]::Replace($raw, '(?m)^\s*#.*$', '')
    return $raw
}

$files = @(Get-ChildItem -Path $Root -Recurse -Filter *.ps1 -File)
$self = $MyInvocation.MyCommand.Name

Write-Host ""
Write-Host "1) تحليل نحوي لكل ملفات ps1 (لغة 5.1)"
$parseErrors = 0
foreach ($file in $files) {
    $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$null, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        $parseErrors++
        Write-Host ("  " + $file.Name + ": " + $errors[0].Message) -ForegroundColor Red
    }
}
Check ("ملفات مفحوصة: " + $files.Count + " — كلها تتحلل بلا أخطاء") { $parseErrors -eq 0 }

Write-Host ""
Write-Host "2) واجهات .NET Core-only (تفشل على 5.1)"
# القائمة مقصودة ومحدودة: كل عنصر واجهة موجودة في pwsh 6+ ومش موجودة في .NET Framework 4.x.
$denied = @(
    @{ Pattern = '\[System\.IO\.Path\]::GetRelativePath'; Why = "GetRelativePath (Core فقط)" },
    @{ Pattern = '\[System\.IO\.Path\]::Join\('; Why = "Path.Join (Core فقط)" },
    @{ Pattern = '\[System\.IO\.Path\]::TrimEndingDirectorySeparator'; Why = "TrimEndingDirectorySeparator (Core فقط)" },
    @{ Pattern = '-AsHashtable'; Why = "ConvertFrom-Json -AsHashtable (6+)" },
    @{ Pattern = '\bJoin-String\b'; Why = "Join-String (6+)" },
    @{ Pattern = '-AsByteStream'; Why = "-AsByteStream (6+، بديله -Encoding Byte)" },
    @{ Pattern = '-Encoding\s+utf8(NoBOM|BOM)'; Why = "اسم ترميز 6+ (على 5.1: UTF8)" },
    @{ Pattern = '-SkipCertificateCheck'; Why = "SkipCertificateCheck (6+)" },
    @{ Pattern = '-AdditionalChildPath'; Why = "Join-Path -AdditionalChildPath (6+)" },
    @{ Pattern = 'ForEach-Object\s+-Parallel'; Why = "ForEach-Object -Parallel (7+)" },
    @{ Pattern = '\[System\.Text\.Json'; Why = "System.Text.Json (Core فقط)" },
    @{ Pattern = '\[System\.HashCode\]'; Why = "System.HashCode (Core فقط)" },
    @{ Pattern = '\[System\.Environment\]::ProcessId'; Why = "Environment.ProcessId (Core فقط)" },
    @{ Pattern = '-AsArray\b'; Why = "ConvertTo-Json -AsArray (6+)" }
)
$hits = @()
foreach ($file in $files) {
    if ($file.Name -eq $self) { continue }
    $code = Get-CodeOnly -Path $file.FullName
    $lineNo = 0
    foreach ($line in ($code -split "`r?`n")) {
        $lineNo++
        foreach ($rule in $denied) {
            if ($line -match $rule.Pattern) {
                $hits += ($file.Name + ":" + $lineNo + " — " + $rule.Why)
            }
        }
    }
}
foreach ($hit in $hits) { Write-Host ("  " + $hit) -ForegroundColor Red }
Check "لا استخدام لواجهة .NET Core-only في أي ملف" { $hits.Count -eq 0 }

Write-Host ""
Write-Host "3) دوال التوافق: مسار نسبي على مسارات فيها مسافات وعربي"
$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("ps51-" + [guid]::NewGuid().ToString("N"))
try {
    $snapshot = Join-Path $tempRoot "لقطة الإصدار 2026 12 24"
    $install = Join-Path $snapshot "install"
    New-Item -ItemType Directory -Force -Path (Join-Path $install "system") | Out-Null
    $envFile = Join-Path $install ".env"
    $nested = Join-Path (Join-Path $install "system") ".env.local"
    Set-Content -LiteralPath $envFile -Value "A=1" -Encoding UTF8
    Set-Content -LiteralPath $nested -Value "B=2" -Encoding UTF8

    # المقارنة بعد توحيد الفاصل: على ويندوز "install\.env" وعلى لينكس "install/.env"
    Check "install\.env" { ((Get-RelativePathUnder -Base $snapshot -Path $envFile) -replace "\\", "/") -eq "install/.env" }
    Check "install\system\.env.local" { ((Get-RelativePathUnder -Base $snapshot -Path $nested) -replace "\\", "/") -eq "install/system/.env.local" }
    Check "جذر بشرطة أخيرة" { ((Get-RelativePathUnder -Base ($snapshot + "/") -Path $envFile) -replace "\\", "/") -eq "install/.env" }
    Check "بلا حساسية لحالة الأحرف" { ((Get-RelativePathUnder -Base $snapshot.ToUpperInvariant() -Path $envFile) -replace "\\", "/") -eq "install/.env" }
    Check "مسار خارج الجذر يرمي" {
        $threw = $false
        try { $null = Get-RelativePathUnder -Base $snapshot -Path $tempRoot } catch { $threw = $true }
        $threw
    }
    Check "خطوة اللقطة نفسها ترجّع مسارات نسبية صحيحة" {
        function Invoke-ErpBackupHelper {
            param([string[]]$Arguments, [int]$TimeoutSec = 0, [string]$BackupKey = "")
            Copy-Item -LiteralPath $Arguments[1] -Destination $Arguments[2] -Force
            return [pscustomobject]@{ ok = $true }
        }
        function Write-ToolkitLog { param([string]$Text, [string]$Level = "INFO") }
        $result = Protect-ErpSnapshotSecrets -Snapshot $snapshot -EnvPath ""
        $list = @($result.Files | ForEach-Object { $_ -replace "\\", "/" })
        ($result.Encrypted -eq $true) -and ($list -contains "install/.env") -and ($list -contains "install/system/.env.local")
    }
    Check "ملف JSON مكتوب بلا BOM (يقرأه Python)" {
        $path = Join-Path $tempRoot "upgrade.json"
        Set-Utf8NoBomText -Path $path -Text ([pscustomobject]@{ install = $snapshot } | ConvertTo-Json -Depth 5)
        $bytes = [System.IO.File]::ReadAllBytes($path)
        -not ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
