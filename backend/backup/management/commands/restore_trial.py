"""أمر `restore_trial` — تجربة استعادة دورية في قاعدة مؤقتة (بند ٥٦).

    erp-backend.exe restore_trial              # أحدث نسخة في مجلد النسخ
    erp-backend.exe restore_trial --file PATH  # ملف نسخة محدد
    python manage.py restore_trial             # شجرة تطوير فقط

النسخة تُستعاد كاملة في قاعدة تجربة مؤقتة، يُتحقق من مخططها وعدد
شركاتها وترحيلاتها، ثم تُحذف قاعدة التجربة — قاعدة العمل لا تُمسّ.
النتيجة تُسجَّل في سجل التدقيق وتظهر في شاشة النسخ (حالة المجدول).

الدورية: سكربت `install-backup-scheduler.ps1` في حزمة العميل يسجّل
مهمة «ERP-v3 Restore Trial» أسبوعيًا (الأحد ٤:٠٠). في لينكس: cron
أسبوعي بنفس الأمر. كود خروج غير صفري عند الفشل حتى يظهر في
Task Scheduler/cron بدل أن يمر صامتًا.
"""

from django.core.management.base import BaseCommand, CommandError

from backup.services import BackupError, run_restore_trial


class Command(BaseCommand):
    help = "تجربة استعادة أحدث نسخة في قاعدة مؤقتة وتسجيل النتيجة (بلا لمس قاعدة العمل)."

    def add_arguments(self, parser):
        parser.add_argument("--file", default="", help="ملف نسخة محدد بدل أحدث نسخة في مجلد النسخ.")

    def handle(self, *args, **options):
        try:
            result = run_restore_trial(options.get("file") or None)
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"نجحت تجربة استعادة «{result['file']}» في {result['duration_seconds']} ثانية "
                f"(شركات: {result['companies']}، ترحيلات: {result['migrations']}) — "
                "حُذفت قاعدة التجربة وسُجّلت النتيجة في سجل التدقيق."
            )
        )
