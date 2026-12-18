"""أمر `backup_now` — نسخة احتياطية كاملة لقاعدة البيانات الآن.

    python manage.py backup_now
    python manage.py backup_now --json

الاستخدام الأساسي: ملف تشغيل البرنامج يأخذ نسخة قبل أي `migrate`، فلا
يتغيّر مخطط قاعدة بيانات العميل بلا شبكة أمان. النسخة مشفّرة بمفتاح
`BACKUP_ENCRYPTION_KEY`، وتُكتب في `BACKUP_DIR`، ويُحتفظ بآخر
`AUTO_BACKUP_KEEP` نسخة.

الأمر لا يلمس أي بيانات — `pg_dump` قراءة فقط.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from backup.services import BackupError, create_auto_backup


class Command(BaseCommand):
    help = "نسخة احتياطية كاملة مشفّرة لقاعدة البيانات الآن (تُستخدم قبل الترحيلات)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="إخراج النتيجة JSON بدل نص.")

    def handle(self, *args, **options):
        try:
            result = create_auto_backup()
        except BackupError as exc:
            raise CommandError(f"فشلت النسخة الاحتياطية: {exc}") from exc
        if options["json"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False))
            return
        self.stdout.write(self.style.SUCCESS("نسخة احتياطية كاملة أُخذت."))
        self.stdout.write(f"الملف: {result['filename']} ({result['size']} بايت)")
        secondary = result.get("secondary") or {}
        if secondary.get("configured"):
            state = "نجحت" if secondary.get("ok") else f"فشلت: {secondary.get('error')}"
            self.stdout.write(f"النسخة الثانية: {state}")
