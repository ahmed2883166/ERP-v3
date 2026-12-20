"""اختبارات حذف سجل نسخة احتياطية قديمة — حماية آخر نسخة سليمة."""

import datetime

from django.test import TestCase
from django.utils import timezone

from backup import services
from backup.models import BackupRun
from core.services import create_company_with_setup
from core.testing import unique_company_name


class DeleteBackupRunTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        self.older = BackupRun.objects.create(
            company=self.company,
            filename="older.dump",
            status=BackupRun.STATUS_OK,
        )
        self.newer = BackupRun.objects.create(
            company=self.company,
            filename="newer.dump",
            status=BackupRun.STATUS_OK,
        )
        # started_at يُضبط تلقائيًا عند الإنشاء — نُثبّت الترتيب صراحة.
        BackupRun.objects.filter(pk=self.older.pk).update(
            started_at=timezone.now() - datetime.timedelta(days=2)
        )
        BackupRun.objects.filter(pk=self.newer.pk).update(started_at=timezone.now())

    def _touch_file(self, name):
        path = services.backup_dir() / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def test_last_successful_run_is_refused(self):
        self.newer.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "آخر نسخة سليمة"):
            services.delete_backup_run(self.newer)

    def test_older_successful_run_is_deleted_with_its_file(self):
        path = self._touch_file("older.dump")
        self.older.refresh_from_db()
        services.delete_backup_run(self.older)
        self.assertFalse(BackupRun.objects.filter(pk=self.older.pk).exists())
        self.assertFalse(path.exists())

    def test_running_run_is_refused(self):
        running = BackupRun.objects.create(
            company=self.company,
            filename="running.dump",
            status=BackupRun.STATUS_RUNNING,
        )
        with self.assertRaisesMessage(ValueError, "جارية"):
            services.delete_backup_run(running)

    def test_failed_run_is_deleted_even_if_it_is_the_newest(self):
        failed = BackupRun.objects.create(
            company=self.company,
            filename="failed.dump",
            status=BackupRun.STATUS_FAILED,
        )
        BackupRun.objects.filter(pk=failed.pk).update(started_at=timezone.now())
        services.delete_backup_run(failed)
        self.assertFalse(BackupRun.objects.filter(pk=failed.pk).exists())
