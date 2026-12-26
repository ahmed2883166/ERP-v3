"""تنفيذ جداول النسخ الاحتياطي المستحقة وتسجيل كل تشغيل.

الاستخدام (يُشغَّل من cron في لينكس أو Task Scheduler في ويندوز):
    python manage.py run_scheduled_backups
    python manage.py run_scheduled_backups --check   # فحص الإعداد فقط
    # cron — كل ساعة مثلًا:
    # 0 * * * * cd /path/to/erp-v3/backend && /path/to/.venv/bin/python manage.py run_scheduled_backups >> /var/log/erp-v3-backup.log 2>&1

الفشل يُعاد تلقائيًا داخل التشغيل، ثم بعد ساعة عبر next_retry_at،
والأمر يخرج بكود غير صفري عند أي فشل حتى يظهر في Task Scheduler/cron.
--check يخرج بكود غير صفري إن لم يوجد جدول مفعّل أو كان جدول متأخرًا
(المجدول الخارجي لا يعمل) أو فاشلًا — لفحص الإعداد بعد التثبيت.
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from backup.models import BackupRun, BackupSchedule
from backup.services import (
    backup_dir_notice,
    restore_trial_state,
    run_scheduled_backups_batch,
    scheduler_status,
    sweep_backup_orphans,
)


class Command(BaseCommand):
    help = "تشغيل جداول النسخ الاحتياطي المستحقة (daily/weekly) وتسجيلها في BackupRun."

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="فحص إعداد المجدول فقط (آخر/التالي/فشل/تأخر) دون تشغيل نسخ.",
        )

    def _check(self):
        companies = {}
        problems = []
        for schedule in BackupSchedule.objects.filter(is_active=True).select_related("company"):
            companies.setdefault(schedule.company_id, schedule.company)
        if not companies:
            raise CommandError("لا يوجد أي جدول نسخ مفعّل — أنشئ جدولًا من صفحة النسخ الاحتياطي أولًا.")
        for company in companies.values():
            st = scheduler_status(company)
            self.stdout.write(
                f"{company}: آخر تشغيل {st['last_run_at'] or '—'} ({st['last_status'] or '—'})، "
                f"آخر نجاح {st['last_success_at'] or '—'}، التالي {st['next_due_at'] or '—'}"
            )
            if st["overdue"]:
                problems.append(f"{company}: جدول متأخر — المجدول الخارجي (Task Scheduler/cron) لا يعمل غالبًا.")
            if st["failed_schedules"]:
                problems.append(f"{company}: آخر نسخة فاشلة — {st['last_error']}")
        # ملاحظتان على مستوى السيرفر مش مشكلة توقف النسخ: مكان النسخ
        # اتنقل تلقائيًا بره مجلد البرنامج (لازم المالك يظبط BACKUP_DIR)،
        # وتجربة الاستعادة مستحقة. تظهران في نفس الفحص اللي المالك
        # بيشغّله بعد التثبيت، وما تخلّيش الفحص أحمر ونسخ شغالة.
        notice = backup_dir_notice()
        if notice["moved"]:
            self.stdout.write(self.style.WARNING(f"مجلد النسخ: {notice['message']}"))
        trial = restore_trial_state()
        if trial["due"]:
            self.stdout.write(self.style.WARNING(f"تجربة الاستعادة: {trial['message']}"))
        if problems:
            raise CommandError("فحص المجدول فشل:\n" + "\n".join(problems))
        self.stdout.write(self.style.SUCCESS("إعداد المجدول سليم."))

    def handle(self, *args, **options):
        if options["check"]:
            self._check()
            return
        now = timezone.now()
        # كنس بقايا العمليات المقطوعة أولًا: تشغيل RUNNING من انقطاع سابق
        # كان يبقى للأبد، ومجلد نص صريح يتيم يبقى نسخة غير مشفرة على القرص.
        swept = sweep_backup_orphans(now=now)
        if swept["runs"] or swept["plain_dirs"]:
            self.stdout.write(f"كُنس يتامى: {swept['runs']} تشغيل معلّق، {swept['plain_dirs']} مجلد نص صريح.")
        schedules = BackupSchedule.objects.filter(is_active=True).select_related("company")
        due = [s for s in schedules if s.is_due(now)]
        if not due:
            self.stdout.write("لا توجد جداول مستحقة.")
            return
        ok = failed = skipped = partial = 0
        for schedule, run in zip(due, run_scheduled_backups_batch(due)):
            if run.status == BackupRun.STATUS_SKIPPED:
                skipped += 1
                self.stdout.write(f"SKIPPED: {schedule.company} — تشغيل آخر للجدول نفسه جارٍ الآن.")
            elif run.status == BackupRun.STATUS_OK:
                ok += 1
                self.stdout.write(
                    self.style.SUCCESS(f"OK: {schedule.company} — {run.filename} ({run.size_bytes} بايت)")
                )
            elif run.status == BackupRun.STATUS_PARTIAL:
                # الأساسية ناجحة والثانية فشلت: تُعاد الثانية وحدها،
                # والخروج غير صفري حتى يظهر الأمر في cron/Task Scheduler.
                partial += 1
                retry_at = run.secondary_retry_at
                self.stdout.write(
                    self.style.WARNING(
                        f"PARTIAL: {schedule.company} — {run.filename} (الأساسية ناجحة) — الثانية فشلت: "
                        f"{run.secondary_error}"
                        + (
                            f" — إعادة محاولة الثانية {timezone.localtime(retry_at):%Y-%m-%d %H:%M}"
                            if retry_at
                            else " — توقفت المحاولات، راجع الوجهة الثانية"
                        )
                    )
                )
            else:
                failed += 1
                self.stdout.write(
                    self.style.ERROR(
                        f"FAILED: {schedule.company} — {run.error} (محاولات {run.attempts}، إعادة بعد ساعة)"
                    )
                )
        self.stdout.write(
            f"انتهى: {ok} ناجحة، {partial} جزئية (الثانية فشلت)، {failed} فاشلة، {skipped} متخطاة من {len(due)} جدولًا."
        )
        # التنبيهات الخارجية بعد النسخ: منع التكرار داخلها يمنع وصول نفس
        # التنبيه مع كل تشغيل كل ساعة، وفشل الإشعار لا يفشل النسخة.
        try:
            from backup import alerting

            summary = alerting.dispatch()
            if summary["sent"] or summary["failed"]:
                self.stdout.write(
                    f"إشعارات: أُرسل {summary['sent']}، فشل {summary['failed']}، تُخطي {summary['skipped']}."
                )
        except Exception as exc:  # noqa: BLE001 — الإشعار ثانوي
            self.stdout.write(self.style.WARNING(f"تعذّر إرسال التنبيهات الخارجية: {exc}"))
        if failed:
            raise CommandError(f"فشلت {failed} نسخة مجدولة — راجع صفحة النسخ الاحتياطي والتنبيهات.")
        if partial:
            raise CommandError(
                f"{partial} نسخة جزئية: الأساسية ناجحة والنسخة الثانية فشلت — راجع الوجهة الثانية والتنبيهات."
            )
