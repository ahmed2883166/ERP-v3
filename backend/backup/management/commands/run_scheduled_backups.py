"""تنفيذ جداول النسخ الاحتياطي المستحقة وتسجيل كل تشغيل.

الاستخدام (يُشغَّل من cron في لينكس أو Task Scheduler في ويندوز):
    python manage.py run_scheduled_backups
    # cron — كل ساعة مثلًا:
    # 0 * * * * cd /path/to/erp-v3/backend && /path/to/.venv/bin/python manage.py run_scheduled_backups >> /var/log/erp-v3-backup.log 2>&1
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from backup.models import BackupRun, BackupSchedule
from backup.services import run_scheduled_backup


class Command(BaseCommand):
    help = "تشغيل جداول النسخ الاحتياطي المستحقة (daily/weekly) وتسجيلها في BackupRun."

    def handle(self, *args, **options):
        now = timezone.now()
        schedules = BackupSchedule.objects.filter(is_active=True).select_related("company")
        due = [s for s in schedules if s.is_due(now)]
        if not due:
            self.stdout.write("لا توجد جداول مستحقة.")
            return
        ok = failed = 0
        for schedule in due:
            run = run_scheduled_backup(schedule)
            if run.status == BackupRun.STATUS_OK:
                ok += 1
                self.stdout.write(
                    self.style.SUCCESS(f"OK: {schedule.company} — {run.filename} ({run.size_bytes} بايت)")
                )
            else:
                failed += 1
                self.stdout.write(self.style.ERROR(f"FAILED: {schedule.company} — {run.error}"))
        self.stdout.write(f"انتهى: {ok} ناجحة، {failed} فاشلة من {len(due)} جدولًا.")
