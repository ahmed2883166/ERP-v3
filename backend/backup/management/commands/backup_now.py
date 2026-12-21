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

    @staticmethod
    def _needs_pre_migrate_backup():
        """Docker كان يشغّل migrate عند كل إقلاع بلا نسخة قبلية (بند ٢٧):
        ترقية صورة تكسر هجرة بلا رجوع. النسخة لازمة فقط حين توجد قاعدة
        قائمة (جدول هجرات مطبّقة) وهجرات معلّقة ستغيّر مخططها؛ تثبيت
        جديد فارغ لا شيء يحميه، وإقلاع بلا هجرات جديدة لا يدفع ثمن نسخة
        كاملة كل مرة. فشل النسخة يوقف migrate (CommandError) عمدًا."""
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        if "django_migrations" not in connection.introspection.table_names():
            return False
        executor = MigrationExecutor(connection)
        applied = executor.loader.applied_migrations
        if not applied:
            return False
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        return bool(plan)

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="إخراج النتيجة JSON بدل نص.")
        parser.add_argument(
            "--pre-migrate",
            action="store_true",
            help="نسخة قبل migrate فقط إن وُجدت هجرات معلّقة على قاعدة قائمة (Docker، بند ٢٧).",
        )

    def handle(self, *args, **options):
        if options["pre_migrate"] and not self._needs_pre_migrate_backup():
            self.stdout.write("لا هجرات معلّقة على قاعدة قائمة — تخطي نسخة ما قبل الترحيل.")
            return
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
