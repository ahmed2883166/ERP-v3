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
# أمر مش موجود في الحزمة ما يتسجّلش: المهمة الاختيارية بتتخطى بسطر في السجل،
# وبتتسجّل تلقائيًا في أول تثبيت بعد ما التحديث اللي بيضيف الأمر يدخل.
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

function Test-ManagementCommand {
    <# هل أمر Django ده موجود في الحزمة؟ (ملف الأمر تحت management/commands) #>
    param([Parameter(Mandatory = $true)][string]$Command)
    if (-not (Test-Path -LiteralPath $backend -PathType Container)) { return $false }
    $found = Get-ChildItem -LiteralPath $backend -Recurse -File -Filter ($Command + ".py") -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match "[\\/]management[\\/]commands[\\/]" } |
        Select-Object -First 1
    return [bool]$found
}

$specs = @(
    @{ Name = "ERP-v3 Scheduled Backups";    Command = "run_scheduled_backups";      Mode = "hourly"; Required = $true },
    @{ Name = "ERP-v3 Due Service Invoices"; Command = "generate_due_service_invoices"; Mode = "daily";  Hour = 3; Minute = 0;  Required = $true },
    @{ Name = "ERP-v3 Due Insurance Events"; Command = "apply_due_insurance_events"; Mode = "daily";  Hour = 3; Minute = 30; Required = $false }
)

if ($Check) {
    $missing = 0
    foreach ($spec in $specs) {
        if (-not (Test-ManagementCommand -Command $spec.Command)) {
            if ($spec.Required) {
                Write-Host ("الأمر '" + $spec.Command + "' مش موجود في الحزمة — أعد بناء الحزمة.")
                $missing++
            } else {
                Write-Host ("تخطي '" + $spec.Name + "': الأمر '" + $spec.Command + "' لسه مش في الحزمة (بيتضاف في تحديث جاي).")
            }
            continue
        }
        $task = Get-ScheduledTask -TaskName $spec.Name -ErrorAction SilentlyContinue
        if (-not $task) {
            Write-Host ("المهمة '" + $spec.Name + "' غير موجودة — شغّل هذا السكربت بدون -Check لتثبيتها.")
            $missing++
            continue
        }
        $info = Get-ScheduledTaskInfo -TaskName $spec.Name
        Write-Host ("'" + $spec.Name + "': الحالة " + $task.State + "، آخر تشغيل " + $info.LastRunTime + "، النتيجة " + $info.LastTaskResult + "، التالي " + $info.NextRunTime)
    }
    Push-Location $backend
    try { & $python manage.py run_scheduled_backups --check } catch { }
    finally { Pop-Location }
    if ($missing -gt 0) { exit 1 }
    exit 0
}

foreach ($spec in $specs) {
    if (-not (Test-ManagementCommand -Command $spec.Command)) {
        if ($spec.Required) {
            throw ("الأمر '" + $spec.Command + "' مش موجود في الحزمة — المهمة '" + $spec.Name + "' مش هتتسجّل. أعد بناء الحزمة.")
        }
        Write-Host ("تخطي '" + $spec.Name + "': الأمر '" + $spec.Command + "' لسه مش في الحزمة (بيتضاف في تحديث جاي) — هيتسجّل تلقائيًا في أول تثبيت بعده.")
        continue
    }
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
    if ($spec.Mode -eq "hourly") {
        Write-Host ("تم تثبيت '" + $spec.Name + "' (فحص كل ساعة: بتنفّذ النسخ المستحقة وتعيد المحاولة بعد ساعة عند الفشل).")
    } else {
        Write-Host ("تم تثبيت '" + $spec.Name + "' (يومي " + ("{0:00}:{1:00}" -f [int]$spec.Hour, [int]$spec.Minute) + ").")
    }
}
Write-Host "افحص المهام بـ: install-backup-scheduler.ps1 -Check"
