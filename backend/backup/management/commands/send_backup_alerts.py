"""إرسال تنبيهات النسخ الاحتياطي إلى القنوات الخارجية (بريد/webhook).

يُشغَّل من cron/Task Scheduler كل ساعة (أو بعد كل run_scheduled_backups)،
وممنوع التكرار يمنع وصول نفس التنبيه كل ساعة: نفس التنبيه (الشركة +
النوع) لا يُرسل مرتين داخل نافذة BACKUP_ALERT_DEDUPE_HOURS.

    python manage.py send_backup_alerts
    python manage.py send_backup_alerts --company 3
    python manage.py send_backup_alerts --test --company 3   # رسالة اختبار فورية
"""

from django.core.management.base import BaseCommand, CommandError

from backup import alerting
from backup.models import BackupSettings


class Command(BaseCommand):
    help = "إرسال تنبيهات النسخ الاحتياطي إلى SMTP/webhook مع منع التكرار وإعادة المحاولة."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="شركة واحدة فقط (معرّفها).")
        parser.add_argument("--test", action="store_true", help="إرسال رسالة اختبار فورية للقنوات المضبوطة.")

    def handle(self, *args, **options):
        company_id = options.get("company")
        if options.get("test"):
            if not company_id:
                raise CommandError("--test يحتاج --company لاختيار إعدادات الشركة.")
            settings_obj = BackupSettings.objects.filter(company_id=company_id).first()
            if settings_obj is None:
                raise CommandError("لا توجد إعدادات نسخ لهذه الشركة.")
            result = alerting.send_test(settings_obj)
            if result["ok"]:
                self.stdout.write(self.style.SUCCESS(f"أُرسل تنبيه الاختبار عبر: {result['channels']}"))
                return
            raise CommandError(f"فشل إرسال تنبيه الاختبار: {result['error']}")
        summary = alerting.dispatch(company_id)
        self.stdout.write(
            f"تنبيهات النسخ: أُرسل {summary['sent']}، تُخطي {summary['skipped']}، فشل {summary['failed']} "
            f"من {summary['companies']} شركة مفعّلة."
        )
        for line in summary["errors"]:
            self.stdout.write(self.style.ERROR(line))
        if summary["failed"]:
            raise CommandError(f"فشل إرسال {summary['failed']} تنبيهًا — راجع سجل إرسالات التنبيه.")
