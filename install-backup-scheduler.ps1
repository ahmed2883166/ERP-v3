# تثبيت/فحص مهام المجدول على ويندوز (Task Scheduler).
#
# أربع مهام مستقلة، كل واحدة على أمر Django لوحده — عشان فشل أو إيقاف واحدة
# ما يوقفش التانية:
#   * ERP-v3 Scheduled Backups      ← run_scheduled_backups        فحص كل ساعة
#   * ERP-v3 Due Service Invoices   ← generate_due_service_invoices  يومي ٣:٠٠ ص
#   * ERP-v3 Due Insurance Events   ← apply_due_insurance_events     يومي ٣:٣٠ ص
#   * ERP-v3 Restore Trial          ← restore_trial                 أسبوعي الأحد ٤:٠٠ ص
#
# تجربة الاستعادة الأسبوعية (بند ٥٦): أحدث نسخة تُستعاد في قاعدة مؤقتة
# وتُحذف، والنتيجة في سجل التدقيق وشاشة النسخ — نسخ «تنجح» شهورًا بلا
# تجربة لا تثبت أن الاستعادة تعمل يوم الكارثة.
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
# وجود الأمر بيتأكد منه بتشغيل help على مشغّل الأوامر نفسه (مش وجود ملف .py:
# الحزمة المترجمة مفيهاش ملفات .py أصلًا).
#
# مشغّل الأوامر: backend\erp-backend.exe في حزمة العميل المترجمة — العميل عنده
# ويندوز وبس، بلا Python وبلا manage.py. Python + manage.py بديل للمطوّر على
# شجرة مصدر بلا exe، ومش شرط لتسجيل المهام.
#
# المهمة المسجّلة بتستدعي هذا السكربت بـ-RunCommand: Task Scheduler بيسجّل
# برنامج ووسائط بس، ومفيش طريقة تسجّل متغيّرات بيئة للمهمة. الوضع ده يضبط
# مسارات الحزمة (.env والنسخ والوسائط) ثم يشغّل الأمر على exe.
#
# -Check بيقيس الحالة الفعلية: الأمر موجود وبيتحمّل، المهمة مسجّلة، آخر نتيجة
# تشغيل، وكمان فحص صحة جدول النسخ نفسه (متأخر/فاشل/مفيش جدول مفعّل) — كود
# الخروج بيترجع مش بيتبلع. -Check بيخرج 1 لو فيه أي مشكلة.
#
# «ما اشتغلتش ولا مرة» مش عذر مفتوح: التسامح للجديد بس — مهمة ساعية ليها
# GraceHours = 2، ويومية 26 ساعة من بداية أول تريجر (أو تاريخ التسجيل). بعد كده
# ماشتغلتش ولا مرة = مشكلة بالاسم والتاريخ. ومهمة عالقة «شغالة» أكتر من
# StuckHours = مشكلة «معلّقة»، مش سليمة.
#
# الاستخدام من مجلد البرنامج:
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1 -Check
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1 -RunCommand run_scheduled_backups
param([switch]$Check, [string]$RunCommand = "")

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$scriptPath = $PSCommandPath
if (-not $scriptPath) { $scriptPath = $MyInvocation.MyCommand.Path }

# PowerShell نفسه لتسجيل المهمة: المهمة بتستدعي هذا السكربت مش exe مباشرة،
# عشان الوضع -RunCommand يضبط بيئة الحزمة قبل التشغيل.
$psExe = "powershell.exe"
if ($env:SystemRoot) {
    $systemPowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    if (Test-Path -LiteralPath $systemPowerShell -PathType Leaf) { $psExe = $systemPowerShell }
}

function Resolve-ErpCommandRunner {
    <#
      مشغّل أوامر البرنامج على هذا الجهاز:
        * erp-backend.exe — الحزمة المترجمة اللي بتتسلّم للعميل (مفيها Python ولا manage.py).
        * Python + manage.py — شجرة تطوير بلا exe. بديل للمطوّر فقط.
      أماكن الـexe المحتملة: backend\ (باني الحزمة)، system\ (حزمة أداة المالك)، والجذر.
      يرجع $null لو مفيش أي مشغّل — النداء بيرد برسالة عربية مش باستثناء.
    #>
    param([string]$AppRoot)
    foreach ($folder in @((Join-Path $AppRoot "backend"), (Join-Path $AppRoot "system"), $AppRoot)) {
        foreach ($name in @("erp-backend.exe", "erp-backend")) {
            $candidate = Join-Path $folder $name
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                return [pscustomobject]@{ File = $candidate; Prefix = @(); WorkingDirectory = $folder; Kind = "exe" }
            }
        }
    }
    $manage = Join-Path $backend "manage.py"
    if (Test-Path -LiteralPath $manage -PathType Leaf) {
        $python = Join-Path $root ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
            $command = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($command -and $command.Source) { $python = $command.Source } else { $python = "python" }
        }
        return [pscustomobject]@{ File = $python; Prefix = @($manage); WorkingDirectory = $backend; Kind = "python" }
    }
    return $null
}

function Invoke-Runner {
    <# تشغيل أمر واحد على مشغّل الأوامر وجمع الخرج وكود الخروج بلا استثناء على stderr. #>
    param([Parameter(Mandatory = $true)][string[]]$Arguments)
    if (-not $script:Runner) {
        return [pscustomobject]@{ ExitCode = -1; Output = "مفيش مشغّل أوامر: لا erp-backend.exe ولا Python + manage.py." }
    }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $pushed = $false
    try {
        Push-Location $script:Runner.WorkingDirectory
        $pushed = $true
        $callArguments = @($script:Runner.Prefix + $Arguments)
        $output = (& $script:Runner.File @callArguments 2>&1 | Out-String)
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = -1 }
    } catch {
        $output = [string]$_.Exception.Message
        $code = -1
    } finally {
        if ($pushed) { Pop-Location }
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ ExitCode = $code; Output = $output }
}

function Initialize-PackageEnvironment {
    <#
      بيئة الحزمة المترجمة قبل تشغيل exe: نفس المسارات اللي ملف التشغيل
      (start-admrail.ps1) بيضبطها. المهمة المجدولة بتشتغل في عملية جديدة بلا
      بيئة، فلولا ENV_FILE كان erp-backend.exe يدوّر .env في مجلد البناء القديم
      بدل جذر الحزمة، وياخد نسخه في backend\backups بدل مجلد النسخ اللي البرنامج
      بيعرضه. شجرة التطوير مش محتاجة ده (settings بتقرا .env من جذر الريبو).

      BACKUP_DIR مش بيتضبط هنا بقصد: مكانه مش مسار من مسارات الحزمة، ولو
      ضبطناه على <جذر الحزمة>\backups (زي الأول) كان بيتغلب على قيمة .env
      وبيحط النسخ جوه مجلد البرنامج — عكس قاعدة أحمد «إجباري»، ومجلد
      البرنامج بيتبدل عند التحديث فالنسخ تضيع معاه. القيمة بتيجي من .env،
      ولو مش موجودة الباك إند بيختار مجلدًا بره البرنامج بنفسه (ويقول
      للمالك فين).
    #>
    param([string]$AppRoot, [string]$RunnerDirectory)
    $envRoot = $AppRoot
    foreach ($candidate in @($AppRoot, $RunnerDirectory)) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate ".env") -PathType Leaf)) { $envRoot = $candidate; break }
    }
    $envFile = Join-Path $envRoot ".env"
    if (Test-Path -LiteralPath $envFile -PathType Leaf) {
        [Environment]::SetEnvironmentVariable("ENV_FILE", $envFile, "Process")
    }
    foreach ($pair in @(
        @{ Key = "ERP_MEDIA_ROOT"; Path = "media" },
        @{ Key = "ERP_STATIC_ROOT"; Path = "static" })) {
        $folder = Join-Path $envRoot $pair.Path
        if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
            try { New-Item -ItemType Directory -Force -Path $folder | Out-Null } catch { }
        }
        if (Test-Path -LiteralPath $folder -PathType Container) {
            [Environment]::SetEnvironmentVariable($pair.Key, $folder, "Process")
        }
    }
    $license = Join-Path $envRoot "license\license.json"
    if (Test-Path -LiteralPath $license -PathType Leaf) {
        [Environment]::SetEnvironmentVariable("ERP_LICENSE_FILE", $license, "Process")
    }
}

function Get-ManagementCommandState {
    <#
      حالة أمر Django: "ok" أو "missing" أو "broken: <سبب>".
      الفحص الحقيقي هو تشغيل الأمر نفسه بـhelp على مشغّل الأوامر: وجود ملف .py
      مش دليل (الحزمة المترجمة مفيهاش ملفات .py)، ووجود الأمر جوه exe مش معناه
      إنه بيتحمّل.
    #>
    param([Parameter(Mandatory = $true)][string]$Command)
    if (-not $script:Runner) { return "missing" }
    $probe = Invoke-Runner -Arguments @("help", $Command)
    if ($probe.ExitCode -eq 0) { return "ok" }
    if ($probe.Output -match "Unknown command") { return "missing" }
    $line = @($probe.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
    if ($line.Count -eq 0) { return ("broken: كود " + $probe.ExitCode) }
    return ("broken: " + $line[0].Trim())
}

$script:Runner = Resolve-ErpCommandRunner -AppRoot $root
if ($script:Runner -and $script:Runner.Kind -eq "exe") {
    Initialize-PackageEnvironment -AppRoot $root -RunnerDirectory $script:Runner.WorkingDirectory
}

if ($RunCommand) {
    <#  وضع تنفيذ المهمة: المهمة المسجّلة بتستدعي السكربت ده، فيضبط بيئة الحزمة
        ويشغّل الأمر على exe ويكمل بكود خروجه. #>
    if (-not $script:Runner) {
        Write-Host ("توقف: مفيش erp-backend.exe في مجلد backend ولا Python + backend\manage.py — مش قادر أشغّل " + $RunCommand + ". الحزمة ناقصة: انسخ مجلد البرنامج كامل من جديد.")
        exit 1
    }
    $taskCode = 1
    $pushed = $false
    try {
        Push-Location $script:Runner.WorkingDirectory
        $pushed = $true
        $taskArguments = @($script:Runner.Prefix + @($RunCommand))
        & $script:Runner.File @taskArguments
        if ($null -ne $LASTEXITCODE) { $taskCode = $LASTEXITCODE }
    } catch {
        Write-Host ("توقف: تعذّر تشغيل " + $RunCommand + " — " + $_.Exception.Message)
        $taskCode = 1
    } finally {
        if ($pushed) { Pop-Location }
    }
    exit $taskCode
}

$specs = @(
    # GraceHours: سماح «لسه ماشتغلتش» لمهمة جديدة — بعد كده ماشتغلتش ولا مرة = مشكلة.
    # StuckHours:  مهمة «شغالة» أطول من كده = معلّقة.
    @{ Name = "ERP-v3 Scheduled Backups";    Command = "run_scheduled_backups";      Mode = "hourly"; Required = $true;  GraceHours = 2;  StuckHours = 6; Label = "فحص النسخ (كل ساعة)" },
    @{ Name = "ERP-v3 Due Service Invoices"; Command = "generate_due_service_invoices"; Mode = "daily"; Hour = 3; Minute = 0;  Required = $true;  GraceHours = 26; StuckHours = 2; Label = "فواتير الخدمات المستحقة (٣:٠٠)" },
    @{ Name = "ERP-v3 Due Insurance Events"; Command = "apply_due_insurance_events"; Mode = "daily"; Hour = 3; Minute = 30; Required = $false; GraceHours = 26; StuckHours = 2; Label = "أحداث التأمين المستحقة (٣:٣٠)" },
    # اختيارية بنفس منطق التأمين: حزمة قديمة بلا أمر restore_trial تتخطاها
    # وتتسجّل في أول تثبيت بعد التحديث. GraceHours أسبوع + يوم.
    @{ Name = "ERP-v3 Restore Trial";       Command = "restore_trial";              Mode = "weekly"; Hour = 4; Minute = 0;  Required = $false; GraceHours = 192; StuckHours = 6; Label = "تجربة الاستعادة الأسبوعية (الأحد ٤:٠٠)" }
)

if ($Check) {
    $problems = @()
    $now = Get-Date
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
            $problems += ($spec.Label + ": الأمر " + $spec.Command + " موجود في الحزمة بس مش بيتحمّل — " + $state.Substring(8))
            Write-Host ("✗ " + $spec.Label + ": الأمر " + $spec.Command + " مش بيتحمّل — " + $state.Substring(8))
        }
        $task = $null
        try { $task = Get-ScheduledTask -TaskName $spec.Name -ErrorAction SilentlyContinue } catch { $task = $null }
        if (-not $task) {
            $problems += ($spec.Label + ": المهمة " + $spec.Name + " مش مسجّلة")
            Write-Host ("✗ " + $spec.Label + ": المهمة '" + $spec.Name + "' مش مسجّلة — شغّل هذا السكربت بدون -Check لتثبيتها.")
            continue
        }
        # عمر المهمة: بداية أول تريجر، وإلا تاريخ التسجيل — التسامح للجديد بس
        $startedAt = $null
        try {
            $triggers = @($task.Triggers)
            if (($triggers.Count -gt 0) -and $triggers[0].StartBoundary) {
                $startedAt = [datetime]::Parse([string]$triggers[0].StartBoundary)
            }
        } catch { $startedAt = $null }
        if (-not $startedAt) {
            try { if ($task.Date) { $startedAt = [datetime]::Parse([string]$task.Date) } } catch { $startedAt = $null }
        }
        $ageHours = $null
        if ($startedAt) { $ageHours = ($now - $startedAt).TotalHours }
        try {
            $info = Get-ScheduledTaskInfo -TaskName $spec.Name
            $result = [int64]$info.LastTaskResult
            $lastRun = $info.LastRunTime
            Write-Host ("· " + $spec.Label + ": الحالة " + $task.State + "، آخر تشغيل " + $lastRun + "، النتيجة " + $result + "، التالي " + $info.NextRunTime)
            # 267011 (0x41303) = ما اشتغلتش بعد، 267009 (0x41301) = شغالة دلوقتي
            $neverRan = (($result -eq 267011) -or ($null -eq $lastRun) -or (([datetime]$lastRun).Year -le 1999))
            $isRunning = ($result -eq 267009)
            if ([string]$task.State -eq "Disabled") {
                $problems += ($spec.Label + ": المهمة موقوفة (Disabled) — شغّل السكربت بدون -Check لإعادة تسجيلها")
            }
            if ($isRunning) {
                $runHours = $null
                if ($lastRun) { $runHours = ($now - [datetime]$lastRun).TotalHours }
                if (($null -ne $runHours) -and ($runHours -gt $spec.StuckHours)) {
                    $problems += ($spec.Label + ": شغالة من " + [math]::Round($runHours, 1) + " ساعة — ممكن تكون معلّقة")
                }
            } elseif ($neverRan) {
                if ($null -eq $ageHours) {
                    Write-Host ("  ماشتغلتش ولا مرة، وتعذّرت قراءة تاريخ بدايتها — مش بقدر أحكم لو ده طبيعي.")
                } elseif ($ageHours -gt $spec.GraceHours) {
                    $problems += ($spec.Label + ": مسجّلة من " + [math]::Round($ageHours / 24, 1) + " يوم (" + $startedAt.ToString("yyyy-MM-dd") + ") وماشتغلتش ولا مرة")
                } else {
                    Write-Host ("  جديدة (من " + $startedAt.ToString("yyyy-MM-dd HH:mm") + ") ولسه ماشتغلتش — سماح " + $spec.GraceHours + " ساعة.")
                }
            } elseif ($result -ne 0) {
                $problems += ($spec.Label + ": آخر تشغيل رجع " + $result)
            } else {
                $staleHours = $spec.GraceHours * 2
                $sinceRun = ($now - [datetime]$lastRun).TotalHours
                if ($sinceRun -gt $staleHours) {
                    $problems += ($spec.Label + ": آخر تشغيل ناجح من " + [math]::Round($sinceRun, 1) + " ساعة — متأخرة")
                }
            }
        } catch {
            $problems += ($spec.Label + ": تعذّرت قراءة حالة المهمة — " + $_.Exception.Message)
        }
    }
    $schedule = Invoke-Runner -Arguments @("run_scheduled_backups", "--check")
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
    Write-Host "كله تمام: المهام مسجّلة وجدول النسخ سليم."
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
            # أمر إجباري مكسور = فشل تثبيت، والمهمة مش هتتسجّل: مهمة أمرها بيرمي
            # كل ليلة بتضيف ضجيج وفشل متكرر فوق المشكلة الأصلية.
            Write-Host ("⚠ " + $spec.Label + ": الأمر " + $spec.Command + " موجود في الحزمة بس مش بيتحمّل (" + $state.Substring(8) + ") — فشل تثبيت: أمر إجباري مش بيتحمّل، والمهمة مش هتتسجّل.")
            $errors += ($spec.Label + ": الأمر " + $spec.Command + " مش بيتحمّل — " + $state.Substring(8))
            continue
        }
        Write-Host ("⚠ " + $spec.Label + ": الأمر " + $spec.Command + " موجود في الحزمة بس مش بيتحمّل (" + $state.Substring(8) + ") — هنسجّله برضه، بس راجع الحزمة.")
    }
    # كل مهمة لوحدها: فشل تسجيلها ما يمنعش تسجيل اللي بعدها
    try {
        # المهمة بتستدعي هذا السكربت بـ-RunCommand مش exe مباشرة: الوضع ده يضبط
        # مسارات الحزمة ثم يشغّل الأمر على erp-backend.exe.
        $arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $scriptPath + '" -RunCommand ' + $spec.Command
        $action = New-ScheduledTaskAction -Execute $psExe -Argument $arguments -WorkingDirectory $root
        if ($spec.Mode -eq "hourly") {
            # فحص كل ساعة: بينفّذ المستحق ويعيد المحاولة بعد ساعة
            $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1)
        } elseif ($spec.Mode -eq "weekly") {
            $at = [datetime]::Today.AddHours([int]$spec.Hour).AddMinutes([int]$spec.Minute)
            $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At $at
        } else {
            $at = [datetime]::Today.AddHours([int]$spec.Hour).AddMinutes([int]$spec.Minute)
            $trigger = New-ScheduledTaskTrigger -Daily -At $at
        }
        # بند ١٠١: مهمة افتراضية تعمل فقط والمستخدم مسجّل دخول، وتتوقف على
        # البطارية، ولا توقظ الجهاز — أي نسخة احتياطية ليلية على لابتوب
        # مقفول/على البطارية ما كانت لتعمل أبدًا بلا أي خطأ ظاهر.
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 3 `
            -RestartInterval (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 12)
        # حساب خدمة: تعمل والمستخدم غير مسجّل دخول، وبأعلى صلاحية.
        $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
        Register-ScheduledTask -TaskName $spec.Name -Action $action -Trigger $trigger `
            -Settings $settings -Principal $principal -Force | Out-Null
        $registered += $spec.Label
        if ($spec.Mode -eq "hourly") {
            Write-Host ("تم تثبيت '" + $spec.Name + "' (فحص كل ساعة: بتنفّذ النسخ المستحقة وتعيد المحاولة بعد ساعة عند الفشل).")
        } elseif ($spec.Mode -eq "weekly") {
            Write-Host ("تم تثبيت '" + $spec.Name + "' (أسبوعي الأحد " + ("{0:00}:{1:00}" -f [int]$spec.Hour, [int]$spec.Minute) + ").")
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
