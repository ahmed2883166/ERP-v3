"""نسخة قبل migrate إن وُجدت ترحيلات معلّقة على قاعدة قائمة.

إقلاع Docker كان `migrate && gunicorn` كل مرة بلا نسخة قبلية: ترقية
صورة/كود تكسر هجرة في منتصفها بلا رجوع. هذا الأمر يسبق migrate في
compose: قاعدة جديدة (لا ترحيلات مطبّقة) أو لا معلّق = تخطٍّ صامت،
وغير ذلك نسخة كاملة مشفرة أولًا وفشلها يوقف الإقلاع قبل لمس المخطط.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from backup.services import BackupError, create_auto_backup, sweep_backup_orphans


class Command(BaseCommand):
    help = "نسخة كاملة قبل migrate عند وجود ترحيلات معلّقة على قاعدة قائمة."

    def handle(self, *args, **options):
        executor = MigrationExecutor(connection)
        applied = executor.loader.applied_migrations
        if not applied:
            self.stdout.write("قاعدة جديدة — لا نسخة قبل أول migrate.")
            return
        # كنس يتامى عند الإقلاع: بلا مجدول مفعّل كان النص الصريح
        # المقطوع يبقى للأبد؛ إقلاع Docker يمر هنا كل مرة.
        try:
            sweep_backup_orphans()
        except Exception as exc:  # الكنس لا يمنع الإقلاع
            self.stdout.write(f"تعذّر كنس يتامى النسخ عند الإقلاع: {exc}")
        targets = executor.loader.graph.leaf_nodes()
        plan = executor.migration_plan(targets)
        if not plan:
            self.stdout.write("لا ترحيلات معلّقة — لا نسخة قبل migrate.")
            return
        self.stdout.write(f"{len(plan)} ترحيلًا معلّقًا — أخذ نسخة كاملة قبل migrate...")
        try:
            result = create_auto_backup()
        except BackupError as exc:
            raise CommandError(f"فشلت النسخة قبل migrate — أُلغي الترحيل: {exc}") from exc
        self.stdout.write(self.style.SUCCESS(f"نسخة قبل migrate: {result['filename']}"))
