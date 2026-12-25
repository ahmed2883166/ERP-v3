"""بند ١٤٧ (ثغرة): اسم ملف النسخة من القاعدة كان يُضم للمسار بلا تحقق.

`delete_backup_run` كان بيعمل `backup_dir() / run.filename` ثم `unlink()`.
اسم فيه `../` (أو مسار مطلق) يحذف ملفًا **خارج** مجلد النسخ — بأي صلاحية
حذف نسخة. نفس النمط كان في مسار التنزيل وقراءة ملخص الحزمة.

الإصلاح: `safe_backup_path` يرفض أي اسم مطلق أو فيه `..` أو يخرج عن جذر
مجلد النسخ، وكل المواضع اللي بتاخد اسمًا من صف/طلب بتعدّي عليه.
"""

import tempfile
from datetime import timedelta
from pathlib import Path

from django.test import TransactionTestCase
from django.utils import timezone

from backup import services
from backup.services import BackupError
from backup.models import BackupRun
from retail.tests import make_company


class SafeBackupPathTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "backups"
        self.root.mkdir()
        self.outside = Path(self._tmp.name) / "outside.dump"
        self.outside.write_bytes(b"not yours")

    def _run(self, filename, *, status=BackupRun.STATUS_OK, started=None):
        run = BackupRun.objects.create(
            company=self.company,
            status=status,
            filename=filename,
            finished_at=timezone.now(),
        )
        # started_at هو auto_now_add: يُضبط بعد الإنشاء لضبط الترتيب.
        if started is not None:
            BackupRun.objects.filter(pk=run.pk).update(started_at=started)
            run.refresh_from_db()
        return run

    def test_traversal_name_is_refused(self):
        with self.assertRaises(BackupError) as caught:
            services.safe_backup_path("../outside.dump")
        self.assertIn("خارج مجلد النسخ", str(caught.exception))

    def test_absolute_name_is_refused(self):
        with self.assertRaises(BackupError):
            services.safe_backup_path(str(self.outside))

    def test_plain_name_resolves_inside(self):
        resolved = services.safe_backup_path("erp-v3-backup-1.dump")
        self.assertEqual(resolved.parent, services.backup_dir().resolve())

    def test_delete_does_not_touch_a_file_outside_the_backup_dir(self):
        """الثغرة نفسها: حذف نسخة باسم فيه ../ مايمسحش ملف بره المجلد."""
        newer = self._run("erp-v3-backup-new.dump", started=timezone.now())
        target = self._run("../outside.dump", started=timezone.now() - timedelta(hours=1))
        with self.assertRaises(BackupError):
            services.delete_backup_run(target, actor=self.user)
        self.assertTrue(self.outside.is_file(), "الحذف مسح ملفًا خارج مجلد النسخ")
        self.assertTrue(BackupRun.objects.filter(pk=target.pk).exists(), "السجل اتحذف مع الملف المرفوض")
        self.assertTrue(BackupRun.objects.filter(pk=newer.pk).exists())

    def test_normal_delete_still_works(self):
        keep = self._run("erp-v3-backup-keep.dump", started=timezone.now())
        old_file = services.backup_dir() / "erp-v3-backup-old.dump"
        old_file.write_bytes(b"dump")
        old = self._run("erp-v3-backup-old.dump", started=timezone.now() - timedelta(hours=1))
        services.delete_backup_run(old, actor=self.user)
        self.assertFalse(old_file.exists())
        self.assertFalse(BackupRun.objects.filter(pk=old.pk).exists())
        self.assertTrue(BackupRun.objects.filter(pk=keep.pk).exists())
