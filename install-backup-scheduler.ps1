# تثبيت/فحص مهام المجدول على ويندوز (Task Scheduler).
#
# ثلاث مهام مستقلة، كل واحدة على أمر Django لوحده — عشان فشل أو إيقاف واحدة
# ما يوقفش التانية:
#   * ERP-v3 Scheduled Backups      ← run_scheduled_backups        فحص كل ساعة
#   * ERP-v3 Due Service Invoices   ← generate_due_service_invoices  يومي ٣:٠٠ ص
#   * ERP-v3 Due Insurance Events   ← apply_due_insurance_events     يومي ٣:٣٠ ص
#
# مهمة النسخ فحص كل ساعة مش نسخة كل ساعة: بتنفّذ المستحق من BackupSchedule
# (اليومية ٢:٠٠ ص افتراضيًا)، وبتعيد المحاولة بعد ساعة عند الفشل — عشان كده
# التريجر ساعي عن قصد.
#
# استقلالية حقيقية: تسجيل كل مهمة في try/catch لوحده — فشل صلاحية أو سياسة في
# مهمة ما يمنعش تسجيل الباقي، والأخطاء بتتجمع وتتطبع في الآخر.
#
# أمر مش موجود في الحزمة ما يتسجّلش: المهمة الاختيارية بتتخطى بسطر في السجل،
# وبتتسجّل تلقائيًا في أول تثبيت بعد ما التحديث اللي بيضيف الأمر يدخل.
# وجود الأمر بيتأكد منه بـ manage.py help (مش وجود الملف بس).
#
# -Check بيقيس الحالة الفعلية: الأمر موجود وبيتحمّل، المهمة مسجّلة، آخر نتيجة
# تشغيل، وكمان فحص صحة جدول النسخ نفسه (متأخر/فاشل/مفيش جدول مفعّل) — كود
# الخروج بيترجع مش بيتبلع. -Check بيخرج 1 لو فيه أي مشكلة.
#
# الاستخدام من مجلد البرنامج:
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1 -Check
param([switch]$Check)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

function Invoke-Python {
    <# تشغيل أمر Python وجمع الخرج وكود الخروج بدون ما نرمي استثناء على stderr. #>
    param([Parameter(Mandatory = $true)][string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = (& $python @Arguments 2>&1 | Out-String)
        $code = $LASTEXITCODE
    } catch {
        $output = [string]$_.Exception.Message
        $code = -1
    } finally {
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ ExitCode = $code; Output = $output }
}

function Get-ManagementCommandState {
    <#
      حالة أمر Django: "ok" أو "missing" أو "broken: <سبب>".
      مسار الملف لازم يكون تحت commands/ مباشرة (foo.py أو foo/__init__.py) — مش
      مجلد فرعي جوه commands/. وبعدين الفحص الحقيقي: manage.py help <command>،
      لأن وجود الملف مش معناه إن Django بيحمّله كأمر.
    #>
    param([Parameter(Mandatory = $true)][string]$Command)
    $exists = $false
    if (Test-Path -LiteralPath $backend -PathType Container) {
        $escaped = [regex]::Escape($Command)
        $pattern = "[\\/]management[\\/]commands[\\/]" + $escaped + "(\.py|[\\/]__init__\.py)$"
        $file = Get-ChildItem -LiteralPath $backend -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match $pattern } |
            Select-Object -First 1
        $exists = [bool]$file
    }
    if (-not $exists) { return "missing" }
    Push-Location $backend
    try { $probe = Invoke-Python -Arguments @("manage.py", "help", $Command) } finally { Pop-Location }
    if ($probe.ExitCode -eq 0) { return "ok" }
    if ($probe.Output -match "Unknown command") { return "missing" }
    $line = @($probe.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
    if ($line.Count -eq 0) { return ("broken: كود " + $probe.ExitCode) }
    return ("broken: " + $line[0].Trim())
}

$specs = @(
    @{ Name = "ERP-v3 Scheduled Backups";    Command = "run_scheduled_backups";      Mode = "hourly"; Required = $true;  Label = "فحص النسخ (كل ساعة)" },
    @{ Name = "ERP-v3 Due Service Invoices"; Command = "generate_due_service_invoices"; Mode = "daily"; Hour = 3; Minute = 0;  Required = $true;  Label = "فواتير الخدمات المستحقة (٣:٠٠)" },
    @{ Name = "ERP-v3 Due Insurance Events"; Command = "apply_due_insurance_events"; Mode = "daily"; Hour = 3; Minute = 30; Required = $false; Label = "أحداث التأمين المستحقة (٣:٣٠)" }
)

if ($Check) {
    $problems = @()
    foreach ($spec in $specs) {
        $state = Get-ManagementCommandState -Command $spec.Command
        if ($state -eq "missing") {
            if ($spec.Required) {
                $problems += ($spec.Label + ": الأمر " + $spec.Command + " مش موجود في الحزمة — أعد بناء الحزمة")
                Write-Host ("✗ " + $spec.Label + ": الأمر " + $spec.Command + " مش موجود في الحزمة.")
            } else {
                Write-Host ("تخطي " + $spec.Label + ": الأمر " + $spec.Command + " لسه مش في الحزمة (بيتضاف في تحديث جاي).")
            }
            continue
        }
        if ($state.StartsWith("broken")) {
            $problems += ($spec.Label + ": الأمر " + $spec.Command + " ملفه موجود بس مش بيتحمّل — " + $state.Substring(8))
            Write-Host ("✗ " + $spec.Label + ": الأمر " + $spec.Command + " مش بيتحمّل — " + $state.Substring(8))
        }
        $task = $null
        try { $task = Get-ScheduledTask -TaskName $spec.Name -ErrorAction SilentlyContinue } catch { $task = $null }
        if (-not $task) {
            $problems += ($spec.Label + ": المهمة " + $spec.Name + " مش مسجّلة")
            Write-Host ("✗ " + $spec.Label + ": المهمة '" + $spec.Name + "' مش مسجّلة — شغّل هذا السكربت بدون -Check لتثبيتها.")
            continue
        }
        try {
            $info = Get-ScheduledTaskInfo -TaskName $spec.Name
            Write-Host ("✓ " + $spec.Label + ": الحالة " + $task.State + "، آخر تشغيل " + $info.LastRunTime + "، النتيجة " + $info.LastTaskResult + "، التالي " + $info.NextRunTime)
            # 267011 = المهمة ما اشتغلتش بعد، 267009 = شغالة دلوقتي — دول مش أخطاء.
            # من غير الاستثناء ده كل تثبيت جديد بيطلع «تلات مشاكل» والعميل بيتعلم يتجاهل الفحص.
            $neverRan = $false
            if ($info.LastTaskResult -eq 267011) { $neverRan = $true }
            if ($info.LastTaskResult -eq 267009) { $neverRan = $true }
            $lastRun = $info.LastRunTime
            if (-not $lastRun) {
                $neverRan = $true
            } elseif (([datetime]$lastRun).Year -le 1999) {
                $neverRan = $true
            }
            if ((-not $neverRan) -and ($info.LastTaskResult -ne 0)) {
                $problems += ($spec.Label + ": آخر تشغيل رجع " + $info.LastTaskResult)
            }
            if ([string]$task.State -eq "Disabled") {
                $problems += ($spec.Label + ": المهمة موقوفة (Disabled) — شغّل السكربت بدون -Check لإعادة تسجيلها")
            }
        } catch {
            $problems += ($spec.Label + ": تعذّرت قراءة حالة المهمة — " + $_.Exception.Message)
        }
    }
    # صحة جدول النسخ نفسه: متأخر أو فاشل أو مفيش جدول مفعّل — كود الخروج بيترجع
    Push-Location $backend
    try { $schedule = Invoke-Python -Arguments @("manage.py", "run_scheduled_backups", "--check") } finally { Pop-Location }
    if ($schedule.Output.Trim()) { Write-Host $schedule.Output.Trim() }
    if ($schedule.ExitCode -ne 0) {
        $problems += ("جدول النسخ: الفحص رجع كود " + $schedule.ExitCode + " — الجدول متوقف أو متأخر أو مش مفعّل")
    } else {
        Write-Host "✓ جدول النسخ: الفحص تمام."
    }
    if ($problems.Count -gt 0) {
        Write-Host "المشاكل:"
        foreach ($problem in $problems) { Write-Host ("  - " + $problem) }
        exit 1
    }
    Write-Host "كله تمام: التلات مهام مسجّلة وجدول النسخ سليم."
    exit 0
}

$registered = @()
$errors = @()
foreach ($spec in $specs) {
    $state = Get-ManagementCommandState -Command $spec.Command
    if ($state -eq "missing") {
        if ($spec.Required) {
            Write-Host ("⚠ " + $spec.Label + ": الأمر " + $spec.Command + " مش موجود في الحزمة — السطر مش هيتسجّل. أعد بناء الحزمة.")
            $errors += ($spec.Label + ": الأمر " + $spec.Command + " مش موجود في الحزمة")
        } else {
            Write-Host ("تخطي " + $spec.Label + ": الأمر " + $spec.Command + " لسه مش في الحزمة (بيتضاف في تحديث جاي) — هيتسجّل تلقائيًا في أول تثبيت بعده.")
        }
        continue
    }
    if ($state.StartsWith("broken")) {
        if ($spec.Required) {
            # أمر إجباري مكسور = فشل تثبيت، مش تحذير بيتعدّى بصمت
            Write-Host ("⚠ " + $spec.Label + ": الأمر " + $spec.Command + " ملفه موجود بس مش بيتحمّل (" + $state.Substring(8) + ") — فشل تثبيت: أمر إجباري مش بيتحمّل.")
            $errors += ($spec.Label + ": الأمر " + $spec.Command + " مش بيتحمّل — " + $state.Substring(8))
        } else {
            Write-Host ("⚠ " + $spec.Label + ": الأمر " + $spec.Command + " ملفه موجود بس مش بيتحمّل (" + $state.Substring(8) + ") — هنسجّله برضه، بس راجع الحزمة.")
        }
    }
    # كل مهمة لوحدها: فشل تسجيلها ما يمنعش تسجيل اللي بعدها
    try {
        $action = New-ScheduledTaskAction -Execute $python -Argument ("manage.py " + $spec.Command) -WorkingDirectory $backend
        if ($spec.Mode -eq "hourly") {
            # فحص كل ساعة: بينفّذ المستحق ويعيد المحاولة بعد ساعة
            $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1)
        } else {
            $at = [datetime]::Today.AddHours([int]$spec.Hour).AddMinutes([int]$spec.Minute)
            $trigger = New-ScheduledTaskTrigger -Daily -At $at
        }
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10)
        Register-ScheduledTask -TaskName $spec.Name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
        $registered += $spec.Label
        if ($spec.Mode -eq "hourly") {
            Write-Host ("تم تثبيت '" + $spec.Name + "' (فحص كل ساعة: بتنفّذ النسخ المستحقة وتعيد المحاولة بعد ساعة عند الفشل).")
        } else {
            Write-Host ("تم تثبيت '" + $spec.Name + "' (يومي " + ("{0:00}:{1:00}" -f [int]$spec.Hour, [int]$spec.Minute) + ").")
        }
    } catch {
        Write-Host ("⚠ تعذّر تسجيل '" + $spec.Name + "': " + $_.Exception.Message)
        $errors += ($spec.Label + ": " + $_.Exception.Message)
    }
}

if ($registered.Count -gt 0) { Write-Host ("مسجّل: " + ($registered -join " · ")) }
if ($errors.Count -gt 0) {
    Write-Host "مشاكل:"
    foreach ($errorItem in $errors) { Write-Host ("  - " + $errorItem) }
    Write-Host "افحص بـ: install-backup-scheduler.ps1 -Check"
    exit 1
}
Write-Host "افحص المهام بـ: install-backup-scheduler.ps1 -Check"
exit 0
