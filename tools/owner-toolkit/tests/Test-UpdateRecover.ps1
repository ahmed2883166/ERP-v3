#requires -Version 5.1
<#
  فحص إصلاحات ما بعد التحديث/الرجوع:
    ١) استرجاع تحديث انقطع في منتصف النسخ (recover) — قبل كده `apply` كان بيرفض
        ويطلب أمر بايثون يدوي، يعني طريق مسدود للمالك.
    ٢) مسح __pycache__ و*.pyc بعد الرجوع (مجلد محفوظ فيه pyc من الكود الجديد).
    ٣) تنظيف قواعد الرجوع القديمة بعد رجوع ناجح (نسيب الأحدث بس).

  الاستخدام:  powershell -NoProfile -File tests\Test-UpdateRecover.ps1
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

# ---------------------------------------------------------------------------
# بدائل (mocks) للطبقات الخارجية: العملية، المساعد، القواعد، السجل
# ---------------------------------------------------------------------------
$script:Order = New-Object System.Collections.ArrayList
$script:HelperCalls = New-Object System.Collections.ArrayList
$script:RemovedDbs = New-Object System.Collections.ArrayList
$script:Warmups = New-Object System.Collections.ArrayList
$script:HelperResult = $null
$script:HelperError = ""
$script:RunningState = $null
$script:PgList = @()
$script:PgListError = ""

function Write-ToolkitLog { param([string]$Message, [string]$Level = "INFO") }
function Set-ErpRestartWarmup { param([string]$Reason = "") $null = $script:Warmups.Add($Reason) }
function Get-ErpProcessState { param([string]$Name) $null = $script:Order.Add("state:" + $Name); return $script:RunningState }
function Stop-ErpServer { param([scriptblock]$OnLine) $null = $script:Order.Add("stop") }
function Invoke-ErpUpgradeHelper {
    param([Parameter(Mandatory = $true)][string[]]$Arguments, [int]$TimeoutSec = 900)
    $null = $script:Order.Add("helper")
    $null = $script:HelperCalls.Add(($Arguments -join "|"))
    if ($script:HelperError) { throw $script:HelperError }
    return $script:HelperResult
}
function Get-PgDatabaseList { param([string]$ActiveDatabase) if ($script:PgListError) { throw $script:PgListError } return $script:PgList }
function Remove-PgDatabase { param([string]$Name) $null = $script:RemovedDbs.Add($Name) }

function Reset-Mocks {
    $script:Order.Clear()
    $script:HelperCalls.Clear()
    $script:RemovedDbs.Clear()
    $script:Warmups.Clear()
    $script:HelperResult = $null
    $script:HelperError = ""
    $script:RunningState = $null
    $script:PgList = @()
    $script:PgListError = ""
}

$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("update-recover-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

function New-FakeLayout {
    <# تثبيت شكله مصدر (backend\manage.py) أو حزمة (system\client.json) #>
    param([string]$Shape = "source")
    $root = Join-Path $tempRoot ([guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    if ($Shape -eq "client") {
        New-Item -ItemType Directory -Force -Path (Join-Path $root "system") | Out-Null
        Set-Content -LiteralPath (Join-Path $root "system\client.json") -Value '{"shape":"client"}' -Encoding UTF8
        $backups = Join-Path $root "system\data\backups"
    } else {
        New-Item -ItemType Directory -Force -Path (Join-Path $root "backend") | Out-Null
        Set-Content -LiteralPath (Join-Path $root "backend\manage.py") -Value "# manage" -Encoding UTF8
        $backups = Join-Path $root "backend\backups"
    }
    New-Item -ItemType Directory -Force -Path $backups | Out-Null
    $appRoot = if ($Shape -eq "client") { Join-Path $root "system" } else { $root }
    return [pscustomobject]@{ Root = $root; Shape = $Shape; AppRoot = $appRoot; Backups = $backups }
}

function Write-Journal {
    param($Layout, [string]$State = "in-progress", [string]$Snapshot = "", [switch]$Raw)
    $path = Join-Path $Layout.Backups ".upgrade-journal.json"
    if ($Raw) {
        Set-Content -LiteralPath $path -Value "{ مش JSON" -Encoding UTF8
        return $path
    }
    $payload = [ordered]@{ state = $State; snapshot = $Snapshot; started_at = "2026-01-01T00:00:00" }
    Set-Content -LiteralPath $path -Value ($payload | ConvertTo-Json) -Encoding UTF8
    return $path
}

function New-Snapshot {
    param($Layout, [string]$Name = "version-1")
    $snapshot = Join-Path $Layout.Root (".versions\" + $Name)
    New-Item -ItemType Directory -Force -Path (Join-Path $snapshot "install\backend") | Out-Null
    Set-Content -LiteralPath (Join-Path $snapshot "install\backend\manage.py") -Value "# old" -Encoding UTF8
    return $snapshot
}

try {
    Write-Host ""
    Write-Host "١) قراءة سجل التحديث (نفس مسار بايثون)"
    $source = New-FakeLayout -Shape "source"
    Check "مفيش سجل => null" { $null -eq (Get-ErpUpdateJournal -Layout $source) }
    $null = Write-Journal -Layout $source -State "in-progress" -Snapshot "C:\snap\v1"
    Check "تثبيت مصدر: السجل من backend\backups" {
        (Get-ErpUpdateJournal -Layout $source).state -eq "in-progress"
    }
    Check "السجل بيحمل اللقطة" {
        (Get-ErpUpdateJournal -Layout $source).snapshot -eq "C:\snap\v1"
    }
    $client = New-FakeLayout -Shape "client"
    $null = Write-Journal -Layout $client -State "failed" -Snapshot "C:\snap\v2"
    Check "تثبيت حزمة: السجل من system\data\backups" {
        (Get-ErpUpdateJournal -Layout $client).state -eq "failed"
    }
    $corrupt = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $corrupt -Raw
    Check "سجل تالف => state=corrupt (مش «مفيش تحديث»)" {
        (Get-ErpUpdateJournal -Layout $corrupt).state -eq "corrupt"
    }

    Write-Host ""
    Write-Host "٢) مسح مخلّفات Python بعد الرجوع"
    $cacheRoot = Join-Path $tempRoot "cache-case"
    New-Item -ItemType Directory -Force -Path (Join-Path $cacheRoot "backend\erp_v3\__pycache__") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $cacheRoot "backend\apps\sales\__pycache__") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $cacheRoot "backend\apps\sales") | Out-Null
    Set-Content -LiteralPath (Join-Path $cacheRoot "backend\erp_v3\__pycache__\settings.cpython-312.pyc") -Value "pyc" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cacheRoot "backend\apps\sales\__pycache__\models.cpython-312.pyc") -Value "pyc" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cacheRoot "backend\apps\sales\models.py") -Value "# code" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $cacheRoot "backend\stray.pyc") -Value "pyc" -Encoding UTF8
    Check "قبل المسح: __pycache__ موجودة" {
        (Get-ChildItem -LiteralPath $cacheRoot -Recurse -Directory -Filter "__pycache__").Count -eq 2
    }
    $removedCount = Clear-ErpPythonCache -Path $cacheRoot
    Check "العدّاد بيرجّع 3 (مجلدين + pyc شاردة)" { $removedCount -eq 3 }
    Check "مفيش __pycache__ بعد المسح" {
        (Get-ChildItem -LiteralPath $cacheRoot -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue).Count -eq 0
    }
    Check "مفيش *.pyc بعد المسح" {
        (Get-ChildItem -LiteralPath $cacheRoot -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue).Count -eq 0
    }
    Check "ملفات الكود زي ما هي" {
        (Get-Content -LiteralPath (Join-Path $cacheRoot "backend\apps\sales\models.py") -Raw).Trim() -eq "# code"
    }
    Check "مسار مش موجود => صفر بلا انفجار" {
        (Clear-ErpPythonCache -Path (Join-Path $tempRoot "no-such-dir")) -eq 0
    }

    Write-Host ""
    Write-Host "٣) استرجاع تحديث انقطع (recover)"
    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    Check "مفيش سجل => null وبلا أي نداء للمساعد" {
        ($null -eq (Repair-ErpInterruptedUpdate -Layout $layout)) -and ($script:HelperCalls.Count -eq 0)
    }
    $null = Write-Journal -Layout $layout -State "done" -Snapshot "C:\snap\v1"
    Check "سجل منتهي (done) => مفيش استرجاع" {
        ($null -eq (Repair-ErpInterruptedUpdate -Layout $layout)) -and ($script:HelperCalls.Count -eq 0)
    }
    $null = Write-Journal -Layout $layout -State "recovered" -Snapshot "C:\snap\v1"
    Check "سجل مسترجع (recovered) => مفيش استرجاع تاني" {
        ($null -eq (Repair-ErpInterruptedUpdate -Layout $layout)) -and ($script:HelperCalls.Count -eq 0)
    }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $snapshot = New-Snapshot -Layout $layout
    $null = Write-Journal -Layout $layout -State "in-progress" -Snapshot $snapshot
    New-Item -ItemType Directory -Force -Path (Join-Path $layout.Root "backend\erp_v3\__pycache__") | Out-Null
    Set-Content -LiteralPath (Join-Path $layout.Root "backend\erp_v3\__pycache__\x.pyc") -Value "pyc" -Encoding UTF8
    $script:HelperResult = [pscustomobject]@{ state = "recovered"; restored = 42; removed_count = 3 }
    $lines = New-Object System.Collections.ArrayList
    $result = Repair-ErpInterruptedUpdate -Layout $layout -OnLine { param($line) $null = $lines.Add($line) }
    Check "in-progress => بينادي المساعد بـ recover --install <root>" {
        $script:HelperCalls.Count -eq 1 -and $script:HelperCalls[0] -eq ("recover|--install|" + $layout.Root)
    }
    Check "بيرجّع نتيجة المساعد" { $result.restored -eq 42 }
    Check "علامة الإقلاع بعد الاسترجاع مكتوبة" {
        $script:Warmups.Count -eq 1 -and ([string]$script:Warmups[0]).Contains("استرجاع")
    }
    Check "مخلّفات Python اتمسحت بعد الاسترجاع" {
        (Get-ChildItem -LiteralPath $layout.Root -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue).Count -eq 0
    }
    Check "الرسائل بتقول اللقطة اللي رجع منها" {
        (@($lines | Where-Object { ([string]$_).Contains($snapshot) })).Count -ge 1
    }
    Check "المساعد بيتنادى قبل أي محاولة إقلاع" {
        $script:Order -contains "helper"
    }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $layout -State "in-progress" -Snapshot "C:\snap\v9"
    $script:RunningState = [pscustomobject]@{ pid = 4242 }
    $script:HelperResult = [pscustomobject]@{ state = "recovered"; restored = 1; removed_count = 0 }
    $null = Repair-ErpInterruptedUpdate -Layout $layout
    Check "البرنامج شغال => بيتوقف قبل الاسترجاع" {
        $script:Order.Count -ge 2 -and $script:Order[0] -eq "state:backend" -and $script:Order[1] -eq "stop"
    }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $layout -State "in-progress"
    $threw = $false
    $message = ""
    try { $null = Repair-ErpInterruptedUpdate -Layout $layout } catch { $threw = $true; $message = $_.Exception.Message }
    Check "بلا لقطة => استثناء واضح (مش استرجاع أعمى)" {
        $threw -and $message.Contains("لقطة") -and ($script:HelperCalls.Count -eq 0)
    }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $layout -Raw
    $threw = $false
    try { $null = Repair-ErpInterruptedUpdate -Layout $layout } catch { $threw = $true }
    Check "سجل تالف => استثناء بلا استرجاع أعمى" { $threw -and ($script:HelperCalls.Count -eq 0) }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $layout -State "in-progress" -Snapshot "C:\snap\v1"
    $script:HelperError = "خرج مساعد التحديث غير مفهوم"
    $threw = $false
    try { $null = Repair-ErpInterruptedUpdate -Layout $layout } catch { $threw = $true }
    Check "فشل المساعد => الخطأ بيطلع للمالك" { $threw }
    Check "فشل المساعد => مفيش علامة إقلاع كاذبة" { $script:Warmups.Count -eq 0 }

    Reset-Mocks
    $layout = New-FakeLayout -Shape "source"
    $null = Write-Journal -Layout $layout -State "in-progress" -Snapshot "C:\snap\v1"
    $script:HelperResult = [pscustomobject]@{ state = "recovered"; nothing_to_do = $true }
    Check "nothing_to_do => null بلا علامة إقلاع" {
        ($null -eq (Repair-ErpInterruptedUpdate -Layout $layout)) -and ($script:Warmups.Count -eq 0)
    }

    Write-Host ""
    Write-Host "٤) قواعد الرجوع القديمة: تحذير مش حذف"
    Reset-Mocks
    $script:PgList = @(
        [pscustomobject]@{ name = "erp_v3"; is_active = $true; size = "120 MB" },
        [pscustomobject]@{ name = "erp_v3_before_20260101_010101"; is_active = $false; size = "80 MB" },
        [pscustomobject]@{ name = "erp_v3_before_20260202_020202"; is_active = $false; size = "82 MB" },
        [pscustomobject]@{ name = "erp_v3_rollback_20260101_010101"; is_active = $false; size = "79 MB" },
        [pscustomobject]@{ name = "postgres"; is_active = $false; size = "8 MB" },
        [pscustomobject]@{ name = "another_app"; is_active = $false; size = "5 MB" }
    )
    $kept = "erp_v3_before_20260202_020202"
    $warnLines = New-Object System.Collections.ArrayList
    $old = @(Show-ErpOldRollbackDatabases -Database "erp_v3" -Keep $kept -OnLine { param($line) $null = $warnLines.Add($line) })
    Check "مفيش أي حذف تلقائي" { $script:RemovedDbs.Count -eq 0 }
    Check "بيرجّع القواعد القديمة (بدون الأحدث والمشغّلة)" {
        $old.Count -eq 2 -and ($old -contains "erp_v3_before_20260101_010101") -and ($old -contains "erp_v3_rollback_20260101_010101")
    }
    Check "بيحذّر المالك بالاسم" {
        $text = ($warnLines -join "\n")
        $text.Contains("تنبيه") -and $text.Contains("erp_v3_before_20260101_010101")
    }
    Check "وبيقول إنها مش هتتحذف تلقائيًا" {
        (($warnLines -join "\n")).Contains("مش هتتحذف تلقائيًا")
    }
    Check "بيبيّن الحجم عشان يقرر" { (($warnLines -join "\n")).Contains("80 MB") }
    Check "القاعدة الشغالة وقواعد غيرنا مش في القائمة" {
        ($old -notcontains "erp_v3") -and ($old -notcontains "postgres") -and ($old -notcontains "another_app")
    }

    Reset-Mocks
    $script:PgList = @([pscustomobject]@{ name = "erp_v3"; is_active = $true; size = "120 MB" })
    $warnLines.Clear()
    $old = @(Show-ErpOldRollbackDatabases -Database "erp_v3" -OnLine { param($line) $null = $warnLines.Add($line) })
    Check "مفيش قواعد قديمة => مفيش كلام ولا حذف" { $old.Count -eq 0 -and $warnLines.Count -eq 0 -and $script:RemovedDbs.Count -eq 0 }

    Reset-Mocks
    $script:PgListError = "تعذّر الاتصال بـ PostgreSQL"
    $old = @(Show-ErpOldRollbackDatabases -Database "erp_v3" -Keep "erp_v3_before_x")
    Check "فشل قراءة القواعد => مفيش حذف ومفيش انفجار" { $old.Count -eq 0 -and $script:RemovedDbs.Count -eq 0 }

    Write-Host ""
    Write-Host "٥) الربط في مساري التحديث والرجوع + الزرار"
    $upgradeText = Get-Content -LiteralPath (Join-Path $Root "lib\Admrail-Upgrade.ps1") -Raw -Encoding UTF8
    $updateBody = [regex]::Match($upgradeText, '(?s)function Update-ErpInstall \{.*?(?=\nfunction Undo-ErpInstall)').Value
    $undoBody = [regex]::Match($upgradeText, '(?s)function Undo-ErpInstall \{.*').Value
    Check "التحديث بينادي الاسترجاع قبل apply" {
        $repairAt = $updateBody.IndexOf("Repair-ErpInterruptedUpdate")
        $applyAt = $updateBody.IndexOf('"apply"')
        $repairAt -gt 0 -and $applyAt -gt 0 -and $repairAt -lt $applyAt
    }
    Check "التحديث بينادي الاسترجاع قبل إيقاف البرنامج/النسخة" {
        $repairAt = $updateBody.IndexOf("Repair-ErpInterruptedUpdate")
        $stopAt = $updateBody.IndexOf("Stop-ErpServer")
        $repairAt -gt 0 -and $stopAt -gt 0 -and $repairAt -lt $stopAt
    }
    Check "الرجوع بيمسح __pycache__ بعد استرجاع الملفات" {
        $restoreAt = $undoBody.IndexOf("Restore-ErpSnapshotSecrets")
        $cacheAt = $undoBody.IndexOf("Clear-ErpPythonCache")
        $restoreAt -gt 0 -and $cacheAt -gt 0 -and $cacheAt -gt $restoreAt
    }
    Check "الرجوع بيحذّر من قواعد الرجوع القديمة بعد النجاح" {
        $doneAt = $undoBody.IndexOf("الرجوع اكتمل")
        $warnAt = $undoBody.IndexOf("Show-ErpOldRollbackDatabases")
        $doneAt -gt 0 -and $warnAt -gt 0 -and $warnAt -gt $doneAt
    }
    Check "ومفيش حذف تلقائي لقواعد الرجوع" { -not $undoBody.Contains("Remove-ErpRollbackDatabases") }
    Check "والتحذير بيستثني قاعدة اللقطة الحالية" { $undoBody.Contains("-Keep `$dbSetAside") }

    $toolkitText = Get-Content -LiteralPath (Join-Path $Root "Admrail-Owner-Toolkit.ps1") -Raw -Encoding UTF8
    Check "زرار «استرجاع تحديث انقطع» موجود في تبويب التحديث" {
        $toolkitText.Contains('New-UiButton -Text "استرجاع تحديث انقطع"')
    }
    Check "الزرار موصول بالمعالج" { $toolkitText.Contains("Invoke-RecoverInterruptedUi") }
    Check "المعالج معرّف مرة واحدة" {
        ([regex]::Matches($toolkitText, 'function Invoke-RecoverInterruptedUi')).Count -eq 1
    }
    Check "المعالج بيستخدم نفس مسار الاسترجاع المختبَر" {
        $handler = [regex]::Match($toolkitText, '(?s)function Invoke-RecoverInterruptedUi \{.*?\n\}').Value
        $handler.Contains("Repair-ErpInterruptedUpdate")
    }

    Write-Host ""
    Write-Host "٦) توافق PowerShell 5.1 (تحليل بلا تشغيل)"
    foreach ($file in @("lib\Admrail-Upgrade.ps1", "Admrail-Owner-Toolkit.ps1", "tests\Test-UpdateRecover.ps1")) {
        Check ("ملف سليم لغويًا: " + $file) {
            $path = Join-Path $Root $file
            $tokens = $null
            $errors = $null
            $null = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
            $errors.Count -eq 0
        }
    }
    Check "مفيش ?? أو ?. (خاص بـ PS 7) في الملفات المعدّلة" {
        -not ($upgradeText.Contains("??") -or $toolkitText.Contains("??") -or
            $upgradeText.Contains("?.") -or $toolkitText.Contains("?."))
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
