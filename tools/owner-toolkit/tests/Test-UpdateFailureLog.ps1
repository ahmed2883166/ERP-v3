#requires -Version 5.1
<#
  فحص تشخيص فشل خطوات التحديث:
    ١) كل خطوة بتشغّل أمر (migrate/check/npm) بترجّع خرجها الكامل: stdout وstderr
       وكود الخروج — مش رسالة عامة زي «راجع السجل أعلاه».
    ٢) نص الفشل مايكونش فاضي أبدًا (فشل migrate كان بيظهر باسم الخطوة بس).
    ٣) السبب الكامل يتكتب في اللوج بالحرف ويدخل حقل error في update-*.json.
    ٤) «تعذّر حساب ميزان المراجعة» بقى بيقول السبب الحقيقي.

  الاستخدام:  powershell -NoProfile -File tests\Test-UpdateFailureLog.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"
. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Backup.ps1")
. (Join-Path $Root "lib\Admrail-Server.ps1")
. (Join-Path $Root "lib\Admrail-Installers.ps1")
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

# بدائل (mocks)
$script:ProcessResult = $null
$script:ProcessArgs = $null

function Write-ToolkitLog { param([string]$Message, [string]$Level = "INFO") }
function Get-PythonExe { param([string]$AppRoot) return "python3" }
function Get-ErpTargetEnvironment { param($Layout) return @{ PYTHONUNBUFFERED = "1" } }
function Invoke-Process {
    param([string]$FilePath, [string[]]$Arguments = @(), [string]$WorkingDirectory,
        [System.Collections.IDictionary]$Environment, [string]$StandardInput, [int]$TimeoutSec = 0)
    $script:ProcessArgs = $Arguments
    return $script:ProcessResult
}

try {
    Write-Host ""
    Write-Host "١) نص فشل الخطوة: خرج كامل، ومش فاضي أبدًا"
    Check "نتيجة فاضية تمامًا => «خرجت بكود 1 بدون أي مخرجات»" {
        $text = Format-ErpStepFailure -Step "فشل ترحيل قاعدة البيانات (migrate)" -Result ([pscustomobject]@{ ExitCode = 1; Output = ""; Error = "" })
        $text.Contains("migrate") -and $text.Contains("بكود 1") -and $text.Contains("بدون أي مخرجات")
    }
    Check "نتيجة غير موجودة => رسالة صريحة" {
        (Format-ErpStepFailure -Step "فحص" -Result $null).Contains("لا نتيجة")
    }
    Check "stderr بيظهر في النص" {
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = ""; Error = "psycopg.OperationalError: connection refused" })
        $text.Contains("psycopg.OperationalError") -and $text.Contains("stderr")
    }
    Check "stdout بيظهر في النص" {
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = "Applying sales.0002 ..."; Error = "" })
        $text.Contains("Applying sales.0002") -and $text.Contains("stdout")
    }
    Check "كود الخروج بيظهر مع الخرج" {
        (Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 3; Output = "x"; Error = "" })).Contains("بكود 3")
    }
    $long = (1..300 | ForEach-Object { "سطر رقم " + $_ }) -join "`n"
    Check "خرج طويل => آخر ٤٠ سطر (الأهم في الآخر)" {
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = $long; Error = "" })
        $text.Contains("سطر رقم 300") -and $text.Contains("سطر رقم 261") -and -not $text.Contains("سطر رقم 1`n")
    }
    Check "وبيقول إن ده جزء من كام سطر" {
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = $long; Error = "" })
        $text.Contains("من 301")
    }
    Check "الخرج الكامل متاح عند الطلب (-TailLines 0)" {
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = $long; Error = "" }) -TailLines 0
        $text.Contains("سطر رقم 1`n") -and $text.Contains("سطر رقم 300")
    }
    Check "traceback متعدد السطور زي ما هو" {
        $tb = "Traceback (most recent call last):`n  File ""manage.py"", line 21`nValueError: bad config"
        $text = Format-ErpStepFailure -Step "migrate" -Result ([pscustomobject]@{ ExitCode = 1; Output = ""; Error = $tb })
        $text.Contains("File ""manage.py"", line 21") -and $text.Contains("ValueError: bad config")
    }

    Write-Host ""
    Write-Host "١ب) عقد واحد لنتيجة العملية (ExitCode/Output/Error)"
    Check "نتيجة null => كود -3 ورسالة مفهومة" {
        $r = Complete-ErpProcessResult -Result $null
        $r.ExitCode -eq -3 -and $r.Output -eq "" -and $r.Error.Contains("لم يرجع الأمر أي نتيجة")
    }
    Check "نتيجة بلا Output => بيتضاف فاضي" {
        $r = Complete-ErpProcessResult -Result ([pscustomobject]@{ ExitCode = 0; Error = "" })
        $r.PSObject.Properties["Output"] -ne $null -and $r.Output -eq ""
    }
    Check "نتيجة كاملة زي ما هي" {
        $r = Complete-ErpProcessResult -Result ([pscustomobject]@{ ExitCode = 5; Output = "out"; Error = "err" })
        $r.ExitCode -eq 5 -and $r.Output -eq "out" -and $r.Error -eq "err"
    }

    Write-Host ""
    Write-Host "٢) الخطوات بترجّع الخرج الكامل (مش رسالة عامة)"
    $serverText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Server.ps1") -Raw -Encoding UTF8
    $upgradeText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Upgrade.ps1") -Raw -Encoding UTF8
    $commonText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Common.ps1") -Raw -Encoding UTF8

    Check "migrate الفاشل بيرمي نص فيه الخرج" {
        $block = [regex]::Match($upgradeText, '(?s)Set-Step "ترحيل قاعدة البيانات \(migrate\)".*?\n        \}').Value
        $block.Contains("Format-ErpStepFailure") -and $block.Contains("-Result `$migrate")
    }
    Check "فحص الإقلاع كذلك" {
        $block = [regex]::Match($upgradeText, '(?s)\$boot = Invoke-ErpTargetManage.*?Format-ErpStepFailure.*?\}').Value
        $block.Contains("-Result `$boot")
    }
    Check "بناء الواجهة الفاشل بيرمي الخرج (npm run build)" {
        $serverText.Contains('Format-ErpStepFailure -Step "فشل بناء الواجهة (npm run build)" -Result $build')
    }
    Check "تثبيت الحزم الفاشل كذلك" {
        $serverText.Contains('Format-ErpStepFailure -Step "فشل تثبيت حزم الواجهة (npm install)" -Result $install')
    }
    Check "مفيش «راجع السجل أعلاه» في مسار التحديث" {
        -not $serverText.Contains("راجع السجل أعلاه.")
    }
    Check "Invoke-ProcessLive بيرجّع Output وError وكود الخروج" {
        $fn = [regex]::Match($commonText, '(?s)function Invoke-ProcessLive \{.*?\n\}').Value
        $fn.Contains("Output = (`$outLines -join") -and $fn.Contains("Error = (`$errLines -join") -and $fn.Contains("ExitCode = `$process.ExitCode")
    }
    Check "Invoke-ProcessLive بيكمّل اللي فاضل من الخرج بعد الخروج" {
        $fn = [regex]::Match($commonText, '(?s)function Invoke-ProcessLive \{.*?\n\}').Value
        $fn.Contains("StandardOutput.ReadToEnd()") -and $fn.Contains("StandardError.ReadToEnd()")
    }

    Write-Host ""
    Write-Host "٣) السبب في اللوج وفي update-*.json"
    Check "لوج التحديث بياخد نص الفشل كامل" {
        $block = [regex]::Match($upgradeText, '(?s)Say \("التحديث فشل في خطوة: " \+ \$failedStep\).*?Write-ToolkitLog').Value
        $block.Contains("Say `$failure")
    }
    Check "تقرير التحديث بيحط السبب في حقل error" {
        $block = [regex]::Match($upgradeText, '(?s)ok\s+= \$false.*?\}\)').Value
        $block -match 'error\s+= \$failure'
    }
    Check "اللوج بيتحفظ بالخرج الكامل بلا قص" {
        $block = [regex]::Match($upgradeText, '(?s)function Save-UpdateLog.*?\n    \}').Value
        $block.Contains('$logLines -join') -and -not $block.Contains("Substring")
    }

    Write-Host ""
    Write-Host "٤) ميزان المراجعة: السبب مش تنبيه مبهم"
    $script:ProcessResult = [pscustomobject]@{ ExitCode = 1; Output = ""; Error = "psycopg.OperationalError: connection to server failed" }
    $layout = [pscustomobject]@{ Root = "/tmp/none"; AppRoot = "/tmp/none"; Shape = "source"; EnvPath = "/tmp/none/.env" }
    $lines = New-Object System.Collections.ArrayList
    $balance = Get-ErpTrialBalance -Layout $layout -OnLine { param($line) $null = $lines.Add($line) }
    Check "بيرجّع null بلا انفجار" { $null -eq $balance }
    Check "بيقول السبب الحقيقي في اللوج" {
        (@($lines | Where-Object { ([string]$_).Contains("connection to server failed") })).Count -ge 1
    }
    Check "الرسالة فيها إن ده تنبيه تعذّر حساب الميزان" {
        (@($lines | Where-Object { ([string]$_).Contains("تعذّر حساب ميزان المراجعة") })).Count -ge 1
    }
    $script:ProcessResult = [pscustomobject]@{ ExitCode = 1; Output = ""; Error = "" }
    $lines.Clear()
    $null = Get-ErpTrialBalance -Layout $layout -OnLine { param($line) $null = $lines.Add($line) }
    Check "خرج فاضي => كود الخروج في السبب" {
        (@($lines | Where-Object { ([string]$_).Contains("كود الخروج 1") })).Count -ge 1
    }
    $script:ProcessResult = [pscustomobject]@{ ExitCode = 0; Output = '{"entries": 3, "debit_total": "10", "credit_total": "10", "digest": "abc"}'; Error = "" }
    $lines.Clear()
    $ok = Get-ErpTrialBalance -Layout $layout -OnLine { param($line) $null = $lines.Add($line) }
    Check "النجاح زي ما هو (٣ قيود)" { $null -ne $ok -and [int]$ok.entries -eq 3 }

    Write-Host ""
    Write-Host "٦) تجربة حقيقية: migrate بيرمي traceback على stderr"
    if (Get-Command python3 -ErrorAction SilentlyContinue) {
        $temp = Join-Path ([System.IO.Path]::GetTempPath()) ("migrate-fail-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force -Path (Join-Path $temp "backend") | Out-Null
        $manageLines = @(
            'import sys',
            'print("Operations to perform:")',
            'sys.stderr.write("Traceback (most recent call last):\n  File \"manage.py\", line 9\npsycopg.OperationalError: connection to server failed\n")',
            'sys.exit(1)'
        )
        Set-Content -LiteralPath (Join-Path $temp "backend\manage.py") -Value ($manageLines -join "`n") -Encoding UTF8
        $realLayout = [pscustomobject]@{ Root = $temp; AppRoot = $temp; Shape = "source"; EnvPath = (Join-Path $temp ".env") }
        $streamed = New-Object System.Collections.ArrayList
        $result = Invoke-ErpTargetManage -Layout $realLayout -Arguments @("migrate", "--noinput") -OnLine { param($line) $null = $streamed.Add($line) }
        Check "كود الخروج وصل = 1" { $result.ExitCode -eq 1 }
        Check "stderr الكامل رجع من العملية" { ([string]$result.Error) -match "psycopg.OperationalError" }
        Check "stdout رجع كذلك" { ([string]$result.Output) -match "Operations to perform" }
        $text = Format-ErpStepFailure -Step "فشل ترحيل قاعدة البيانات (migrate)" -Result $result
        Check "نص الفشل فيه سبب الترحيل الحقيقي" { $text -match "psycopg.OperationalError" -and $text -match "manage.py" }
        Check "مفيش رسالة عامة مكان السبب" { $text.Length -gt 80 -and -not ($text -match "راجع السجل أعلاه") }
        Check "السطور اتكتبت في اللوج أولًا بأول" { $streamed.Count -ge 1 }
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "  (تخطي: لا يوجد بايثون في PATH)" -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host '٥) إصدار التثبيت في تقرير التحديث (كان version فاضي)'
    $verTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("ver-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path (Join-Path $verTemp "backend") | Out-Null
    Set-Content -LiteralPath (Join-Path $verTemp "VERSION.txt") -Value "`nAdmrail ERP v3 - 1.4.2`nv1.5" -Encoding UTF8
    $srcLayout = [pscustomobject]@{ Root = $verTemp; AppRoot = $verTemp; Shape = "source"; EnvPath = (Join-Path $verTemp ".env") }
    Check "بيقرا أول سطر غير فاضي من VERSION.txt" { (Get-ErpInstalledVersion -Layout $srcLayout) -eq "Admrail ERP v3 - 1.4.2" }
    $clientTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("ver-client-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path (Join-Path $clientTemp "system") | Out-Null
    Set-Content -LiteralPath (Join-Path $clientTemp "system\VERSION.txt") -Value "client-9.9" -Encoding UTF8
    $cliLayout = [pscustomobject]@{ Root = $clientTemp; AppRoot = (Join-Path $clientTemp "system"); Shape = "client"; EnvPath = (Join-Path $clientTemp ".env") }
    Check "تثبيت الحزمة: من system\VERSION.txt" { (Get-ErpInstalledVersion -Layout $cliLayout) -eq "client-9.9" }
    $emptyTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("ver-none-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $emptyTemp | Out-Null
    $noneLayout = [pscustomobject]@{ Root = $emptyTemp; AppRoot = $emptyTemp; Shape = "source"; EnvPath = (Join-Path $emptyTemp ".env") }
    Check "مفيش ملف => نص فاضي بلا انفجار" { (Get-ErpInstalledVersion -Layout $noneLayout) -eq "" }
    Remove-Item -LiteralPath $verTemp, $clientTemp, $emptyTemp -Recurse -Force -ErrorAction SilentlyContinue

    Check "تقرير الفشل بيكتب الإصدار الحالي مش فاضي" {
        $upgradeText -match '(?s)ok\s+= \$false.*?version\s+= \$versionBefore'
    }
    Check "تقرير النجاح بيرجع للإصدار الحالي لو الخرج فاضي" {
        $upgradeText -match 'version\s+= \$\(if \(\$verified\.version\)'
    }
    Check "الإصدار بيتقرا قبل أي نسخة/تغيير" {
        $readAt = $upgradeText.IndexOf('$versionBefore = Get-ErpInstalledVersion')
        $applyAt = $upgradeText.IndexOf('"apply"')
        $readAt -gt 0 -and $applyAt -gt 0 -and $readAt -lt $applyAt
    }

    Write-Host ""
    Write-Host "٦) توافق PowerShell 5.1"
    foreach ($file in @("lib\Admrail-Common.ps1", "lib\Admrail-Server.ps1", "lib\Admrail-Upgrade.ps1", "tests\Test-UpdateFailureLog.ps1")) {
        Check ("ملف سليم لغويًا: " + $file) {
            $tokens = $null
            $errors = $null
            $null = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Root $file), [ref]$tokens, [ref]$errors)
            $errors.Count -eq 0
        }
    }
} finally {
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host ("فشل " + $script:Failures + " من " + $script:Checks + " فحصًا.") -ForegroundColor Red
    exit 1
}
Write-Host ("نجح كل الفحوص: " + $script:Checks + ".") -ForegroundColor Green
exit 0
