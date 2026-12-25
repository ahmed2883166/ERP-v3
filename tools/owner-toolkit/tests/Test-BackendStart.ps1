#requires -Version 5.1
<#
  فحص تشغيل الخلفية: المهلة، والمحاولة الإضافية بعد تحديث/رجوع، والأهم:
  العملية اللي مردّتش تتقفل والـpid يتمسح — العيب اللي كان بيخلي زر التشغيل
  يقول «الخلفية تعمل بالفعل» وهي مش شغالة أصلًا، ورسالة المهلة تعرض stdout
  بس فيبقى آخر سطر «Performing system checks» بلا سبب.

  الاستخدام:  powershell -NoProfile -File tests\Test-BackendStart.ps1
#>
param([string]$Root = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = "Stop"
. (Join-Path $Root "lib\Admrail-Common.ps1")
. (Join-Path $Root "lib\Admrail-Server.ps1")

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

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("backend-start-" + [guid]::NewGuid().ToString("N"))
$appRoot = Join-Path $tempRoot "ERP-v3"
New-Item -ItemType Directory -Force -Path (Join-Path $appRoot "backend") | Out-Null
$stateRoot = Join-Path $tempRoot "state"
New-Item -ItemType Directory -Force -Path $stateRoot | Out-Null
# Get-ToolkitStateRoot الحقيقية بتنشئ logs؛ البديل هنا لازم يعمل زيها
New-Item -ItemType Directory -Force -Path (Join-Path $stateRoot "logs") | Out-Null

# ---------------- بدائل العملية والبيئة (بلا تشغيل حقيقي) ----------------
function Get-ToolkitStateRoot { return $stateRoot }
function Get-AppRoot { param([string]$Start = "") return $appRoot }
function Get-PythonExe { param([string]$AppRoot = "") return "python" }
function Get-ToolkitConfig { return [pscustomobject]@{ BackendPort = 8000; FrontendPort = 5173; BindAddress = "0.0.0.0" } }
function Test-PortFree { param([int]$Port, [string]$BindAddress = "") return $true }
function Get-ErpEnvironment { return @{ PYTHONUNBUFFERED = "1" } }
function Start-Sleep { param([int]$Seconds = 0, [int]$Milliseconds = 0) }

function New-FakeProcess {
    $fake = [pscustomobject]@{ Id = 424242; HasExited = $false; Killed = $false }
    $fake | Add-Member -MemberType ScriptMethod -Name Kill -Value { $this.Killed = $true; $this.HasExited = $true }
    $fake | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) return $true }
    return $fake
}

$script:startCount = 0
$script:lastProcess = $null
function Start-ErpProcess {
    param([string]$FilePath, [string[]]$Arguments = @(), [string]$WorkingDirectory, [string]$LogFile, [System.Collections.IDictionary]$Environment)
    $script:startCount++
    $script:lastProcess = New-FakeProcess
    return $script:lastProcess
}

$script:readyQueue = New-Object System.Collections.Queue
function Wait-HttpReady { param([string]$Url, [int]$TimeoutSec = 90) if ($script:readyQueue.Count -gt 0) { return [bool]$script:readyQueue.Dequeue() } return $false }

function Reset-StartState {
    param([bool[]]$Ready = @())
    $script:startCount = 0
    $script:lastProcess = $null
    $script:readyQueue.Clear()
    foreach ($item in $Ready) { $script:readyQueue.Enqueue($item) }
    Clear-ErpPidFile -Name "backend"
    Clear-ErpRestartWarmup
    Remove-Item -LiteralPath (Get-ErpLogFile -Name "backend") -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath ((Get-ErpLogFile -Name "backend") -replace '\.log$', '.err.log') -Force -ErrorAction SilentlyContinue
}

try {
    Write-Host ""
    Write-Host "1) المهلة الافتراضية"
    $serverSource = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Server.ps1") -Raw -Encoding UTF8
    Check "مهلة الخلفية الافتراضية 180 ثانية" { $serverSource -match 'param\(\[scriptblock\]\$OnLine, \[int\]\$WaitSeconds = 180' }

    Write-Host ""
    Write-Host "2) الخلفية مردّتش: العملية تتقفل والـpid يتمسح"
    Reset-StartState -Ready @($false)
    $message = ""
    try { Start-ErpBackend -WaitSeconds 1 } catch { $message = $_.Exception.Message }
    Check "الرسالة تقول إن الخلفية لم ترد" { $message -match "لم ترد خلال" }
    Check "العملية اتقتلت (مش سايبينها عايشة)" { ($script:lastProcess -ne $null) -and ($script:lastProcess.Killed -eq $true) }
    Check "ملف الـpid اتمسح" { -not (Test-Path -LiteralPath (Get-ErpPidFile -Name "backend")) }

    Write-Host ""
    Write-Host "3) السبب الحقيقي (stderr) بيظهر في الرسالة"
    Reset-StartState -Ready @($false)
    $log = Get-ErpLogFile -Name "backend"
    $errLog = $log -replace '\.log$', '.err.log'
    Set-Content -LiteralPath $log -Value "Performing system checks..." -Encoding UTF8
    Set-Content -LiteralPath $errLog -Value "django.db.utils.OperationalError: could not connect to server" -Encoding UTF8
    $message = ""
    try { Start-ErpBackend -WaitSeconds 1 } catch { $message = $_.Exception.Message }
    Check "رسالة المهلة فيها سطر stderr" { $message -match "could not connect to server" }
    Check "وفيها سطر stdout كمان" { $message -match "Performing system checks" }

    Write-Host ""
    Write-Host "4) نجحت من أول مرة: مفيش قتل والـpid بيفضل"
    Reset-StartState -Ready @($true)
    Start-ErpBackend -WaitSeconds 1
    Check "نداء واحد للعملية" { $script:startCount -eq 1 }
    Check "مفيش قتل" { $script:lastProcess.Killed -eq $false }
    Check "ملف الـpid موجود" { Test-Path -LiteralPath (Get-ErpPidFile -Name "backend") }

    Write-Host ""
    Write-Host "5) -RetryOnce: محاولة تانية لو الأولى مردّتش"
    Reset-StartState -Ready @($false, $true)
    Start-ErpBackend -WaitSeconds 1 -RetryOnce
    Check "نداءين للعملية" { $script:startCount -eq 2 }
    Check "العملية الأولى اتقتلت" { $script:lastProcess.Killed -eq $false }
    Check "الـpid بيفضل من المحاولة الناجحة" { Test-Path -LiteralPath (Get-ErpPidFile -Name "backend") }

    Write-Host ""
    Write-Host "6) علامة الإقلاع بعد تحديث/رجوع = محاولة إضافية بلا -RetryOnce"
    Reset-StartState -Ready @($false, $true)
    Set-ErpRestartWarmup -Reason "تحديث"
    Check "العلامة اتكتبت" { (Test-ErpRestartWarmup) -eq $true }
    Start-ErpBackend -WaitSeconds 1
    Check "محاولتين بسبب العلامة" { $script:startCount -eq 2 }
    Check "العلامة اتمسحت بعد النجاح" { (Test-ErpRestartWarmup) -eq $false }

    Write-Host ""
    Write-Host "7) بلا علامة: محاولة واحدة بس"
    Reset-StartState -Ready @($false, $true)
    $message = ""
    try { Start-ErpBackend -WaitSeconds 1 } catch { $message = $_.Exception.Message }
    Check "نداء واحد" { $script:startCount -eq 1 }
    Check "وفشل برسالة" { $message -match "لم ترد خلال" }

    Write-Host ""
    Write-Host "8) علامة قديمة (أكثر من ٦ ساعات) مابتعدّش"
    Reset-StartState -Ready @($false, $true)
    $null = Write-FileAtomic -Path (Get-ErpRestartWarmupFile) -Text ([pscustomobject]@{ at = (Get-Date).AddHours(-9).ToString("yyyy-MM-ddTHH:mm:ss"); reason = "قديمة" } | ConvertTo-Json)
    Check "العلامة القديمة مش فعّالة" { (Test-ErpRestartWarmup) -eq $false }
    $message = ""
    try { Start-ErpBackend -WaitSeconds 1 } catch { $message = $_.Exception.Message }
    Check "محاولة واحدة رغم وجود الملف" { $script:startCount -eq 1 }

    Write-Host ""
    Write-Host "9) PYTHONUNBUFFERED في بيئة التشغيل والتحديث"
    Check "Get-ErpEnvironment بتضبط PYTHONUNBUFFERED" {
        $source = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Server.ps1") -Raw -Encoding UTF8
        $source -match 'envMap\["PYTHONUNBUFFERED"\]\s*=\s*"1"'
    }
    Check "بيئة أوامر manage.py كمان" {
        $source = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Upgrade.ps1") -Raw -Encoding UTF8
        $source -match 'envMap\["PYTHONUNBUFFERED"\]\s*=\s*"1"'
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
