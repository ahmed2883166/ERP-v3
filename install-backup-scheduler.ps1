# تثبيت/فحص مجدول النسخ الاحتياطي على ويندوز (Task Scheduler).
# الاستخدام من مجلد البرنامج:
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1          # تثبيت مهمة يومية ٢:٠٠ ص
#   powershell -ExecutionPolicy Bypass -File install-backup-scheduler.ps1 -Check   # فحص فقط
param([switch]$Check)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
$taskName = "ERP-v3 Scheduled Backups"

if ($Check) {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (-not $task) {
        Write-Host "المهمة '$taskName' غير موجودة — شغّل هذا السكربت بدون -Check لتثبيتها."
        exit 1
    }
    $info = Get-ScheduledTaskInfo -TaskName $taskName
    Write-Host "المهمة موجودة: الحالة $($task.State)، آخر تشغيل $($info.LastRunTime)، النتيجة $($info.LastTaskResult)، التالي $($info.NextRunTime)"
    Push-Location $backend
    try { & $python manage.py run_scheduled_backups --check; exit $LASTEXITCODE }
    finally { Pop-Location }
}

$action = New-ScheduledTaskAction -Execute $python -Argument "manage.py run_scheduled_backups" -WorkingDirectory $backend
# يومية ٢:٠٠ ص: كل نسخة لقطة كاملة (pg_dump + أرشيف مرفقات)، و٢٤ لقطة في اليوم
# على جهاز عميل صغير استهلاك قرص وI/O مش مبرر. ٢:٠٠ ص مش وقت شغل.
$dailyAt = (Get-Date).Date.AddHours(2)
$trigger = New-ScheduledTaskTrigger -Daily -At $dailyAt
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "تم تثبيت مهمة '$taskName' (يومية ٢:٠٠ ص، إعادة عند الفشل). افحصها بـ: install-backup-scheduler.ps1 -Check"
