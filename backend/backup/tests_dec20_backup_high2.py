"""بنود عالية في الباك اب — الدفعة الثانية (20 ديسمبر 2026).

93: لا قفل صيانة عام — نسخة/تصفير تتزامن مع تبديل قاعدة الاستعادة.
94: حزمة المرفقات غير متسقة زمنيًا — جرد قبل pg_dump وtar بعده.
95: استرجاع شركة بلا منع تكرار — الحزمة نفسها تُستعاد مرتين بصمت.
107: تصدير شركة بلا لقطة متسقة وكل الصفوف في الذاكرة.
"""

import hashlib
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import psycopg
from django.db import transaction
from django.test import TestCase, TransactionTestCase

from backup import services
from backup.company_export import export_company
from backup.company_restore import CompanyBackupError, restore_company
from backup import models as backup_models
from backup.models import ResetRequest
from backup.services import backup_dir, confirm_reset, create_auto_backup, request_reset
from core.models import Company
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

ADMIN_PASSWORD = "Manager-Pass-123456"
EXPORT_PASSWORD = "Export-Pass-123456"


def _hold_lock(*, shared=False, key=None):
    """يحجز قفل الصيانة من جلسة أخرى (كما تفعل استعادة جارية).

    القفل يُحجز على قاعدة الصيانة (`postgres`) لأن `_maintenance_conn`
    يفتح اتصالها هناك، والأقفال الاستشارية لكل قاعدة: حجزها على قاعدة
    البرنامج لا يمنع شيئًا.
    """
    settings = services.db_settings()
    conn = psycopg.connect(
        dbname="postgres",
        user=settings["USER"],
        password=settings["PASSWORD"],
        host=settings["HOST"],
        port=int(settings["PORT"]),
        autocommit=True,
    )
    sql = "SELECT pg_try_advisory_lock_shared(hashtext(%s))" if shared else "SELECT pg_try_advisory_lock(hashtext(%s))"
    acquired = conn.execute(sql, (key or services.maintenance_lock_key(),)).fetchone()[0]
    assert acquired, "تعذّر حجز القفل في الاختبار"
    return conn


class MaintenanceLockTests(TestCase):
    """بند 93 — نسخة/تصفير لا يتزامنان مع تبديل قاعدة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.addCleanup(shutil.rmtree, backup_dir() / "companies" / f"c{self.company.pk}", True)

    def _hold(self, **kwargs):
        conn = _hold_lock(**kwargs)
        self.addCleanup(conn.close)
        return conn

    def test_reset_refused_while_restore_holds_the_lock(self):
        data = request_reset(self.user)
        self.addCleanup((backup_dir() / data["backup"]["filename"]).unlink, True)
        self._hold()
        with self.assertRaises(services.BackupError) as ctx:
            confirm_reset(self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True)
        self.assertEqual(str(ctx.exception), services.MAINTENANCE_BUSY_MESSAGE)
        # لا مسح ولا حرق للرمز.
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())
        row = ResetRequest.objects.filter(user=self.user).order_by("-pk").first()
        self.assertIsNone(row.used_at)

    def test_backup_refused_while_restore_holds_the_lock(self):
        self._hold()
        with self.assertRaises(services.BackupError) as ctx:
            create_auto_backup(company=self.company)
        self.assertEqual(str(ctx.exception), services.MAINTENANCE_BUSY_MESSAGE)

    def test_shared_backups_do_not_block_each_other(self):
        self._hold(shared=True)
        data = create_auto_backup(company=self.company)
        self.addCleanup((backup_dir() / data["filename"]).unlink, True)
        self.assertTrue((backup_dir() / data["filename"]).is_file())

    def test_nested_lock_in_the_same_thread_is_refused(self):
        """القفل لكل جلسة قاعدة، لا عدّاد في الخيط: محاولة ثانية تُرفض.

        هذا مقصود: القفل يحمي القاعدة من عمليتين، ومن يحمله لا يستطيع
        تعدّد الحجز عليه من جلسة ثانية — والمحاولة المتداخلة خطأ برمجي
        يُكتشف هنا بدل أن يمرّ صامتًا.
        """
        with services.maintenance_lock():
            with self.assertRaises(services.BackupError):
                with services.maintenance_lock():
                    pass


class MaintenanceLockPerDatabaseTests(TestCase):
    """قفل الصيانة مربوط بقاعدة البرنامج: قاعدتان على سيرفر واحد لا تتمانعان.

    القفل يُؤخذ على قاعدة الصيانة (`postgres`) المشتركة بين كل قواعد السيرفر،
    فمفتاح بلا اسم القاعدة كان يعني أن نسخة قاعدةٍ تمنع نسخة قاعدة أخرى على
    نفس السيرفر — وهو نفسه ما كان يُسقط عاملًا من عاملَي التشغيل المتوازي.
    """

    def test_key_carries_the_program_database_name(self):
        self.assertTrue(
            services.maintenance_lock_key().endswith(services.db_settings()["NAME"]),
            services.maintenance_lock_key(),
        )

    def test_another_database_lock_does_not_block_this_one(self):
        conn = _hold_lock(key=f"{services.MAINTENANCE_LOCK_KEY}:another-program-database")
        self.addCleanup(conn.close)
        # قفل قاعدة أخرى على نفس السيرفر لا يمنع صيانة هذه القاعدة.
        with services.maintenance_lock():
            pass

    def test_same_database_lock_still_blocks(self):
        conn = _hold_lock()
        self.addCleanup(conn.close)
        with self.assertRaises(services.BackupError) as ctx:
            with services.maintenance_lock():
                pass
        self.assertEqual(str(ctx.exception), services.MAINTENANCE_BUSY_MESSAGE)


class MediaRescanTests(TestCase):
    """بند 94 — جرد المرفقات يُعاد بعد pg_dump قبل بناء الحزمة."""

    def test_files_added_during_dump_are_included(self):
        root = Path(tempfile.mkdtemp(prefix="erp-v3-media-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "a.pdf").write_bytes(b"a")
        first, notes = services.package.scan_media(root)
        (root / "b.pdf").write_bytes(b"b")
        with mock.patch("backup.services.media_root_path", return_value=root):
            files, fresh_notes = services._rescan_media_after_dump(first, notes)
        names = {name for name, _size in files}
        self.assertIn("b.pdf", names, "ملف كُتب أثناء الـdump لم يدخل الحزمة")
        self.assertTrue(any("أُضيف" in note for note in fresh_notes), fresh_notes)


class RepeatRestoreTests(TestCase):
    """بند 95 — الحزمة نفسها لا تُستعاد مرتين على التنصيب نفسه."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "acme.zip"
        self.path.write_bytes(b"PK-fake-package")
        self.fingerprint = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def test_repeat_restore_refused(self):
        backup_models.CompanyRestoreRecord.objects.create(fingerprint=self.fingerprint, filename="acme.zip")
        with self.assertRaises(CompanyBackupError) as ctx:
            restore_company(self.path, password=EXPORT_PASSWORD)
        self.assertIn("استُعيدت", str(ctx.exception))

    def test_allow_repeat_skips_the_guard(self):
        backup_models.CompanyRestoreRecord.objects.create(fingerprint=self.fingerprint, filename="acme.zip")
        # يتجاوز الحارس ويصل إلى فحص الملف نفسه (ملف وهمي هنا).
        with self.assertRaises(CompanyBackupError) as ctx:
            restore_company(self.path, password=EXPORT_PASSWORD, allow_repeat=True)
        self.assertNotIn("استُعيدت", str(ctx.exception))

    def test_dry_run_is_not_blocked(self):
        backup_models.CompanyRestoreRecord.objects.create(fingerprint=self.fingerprint, filename="acme.zip")
        with self.assertRaises(CompanyBackupError) as ctx:
            restore_company(self.path, password=EXPORT_PASSWORD, dry_run=True)
        self.assertNotIn("استُعيدت", str(ctx.exception))


class ExportSnapshotTests(TransactionTestCase):
    """بند 107 — التصدير يقرأ من لقطة واحدة على اتصال مخصص."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "acme.zip"

    def test_snapshot_holds_even_inside_a_request_transaction(self):
        """ATOMIC_REQUESTS لا يمنع اللقطة: القراءة على اتصال ثانٍ."""
        with transaction.atomic():
            manifest = export_company(self.company, self.path, password=EXPORT_PASSWORD)
        self.assertEqual(manifest["snapshot"], "repeatable-read")
        self.assertGreater(manifest["counts"]["rows"], 0)
        self.assertTrue(Path(manifest["container"]["file"]).name.endswith(".enc"))

    def test_snapshot_connection_is_closed_and_forgotten(self):
        export_company(self.company, self.path, password=EXPORT_PASSWORD)
        from django.db import connections

        from backup.company_export import EXPORT_SNAPSHOT_ALIAS

        self.assertNotIn(EXPORT_SNAPSHOT_ALIAS, connections.databases)

    def test_company_row_is_in_the_package(self):
        manifest = export_company(self.company, self.path, password=EXPORT_PASSWORD)
        self.assertEqual(manifest["tables"]["core.Company"]["rows"], 1)
