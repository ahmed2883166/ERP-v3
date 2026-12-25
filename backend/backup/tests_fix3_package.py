"""اختبارات دفعة ٣ — حزمة العميل/النسخ (بنود متوسطة).

يغطي: أخطاء خام لا تصل المدير (٣٥)، حذف نسخة بمرافقاتها وتدقيق قبل
الحذف (سابق ٢)، كنس قواعد الاستعادة المؤقتة (٣٢)، فرز/إدارة قواعد
الرجوع (٣٣)، بنود مفتوحة وكلمات سر مشرفين بعد الاستعادة (٤٦/٥٠)،
حذف نسخة شركة طلب تصفير ملغي (سابق ٤)، تغيّر مرفق أثناء ضمه (سابق ٣)،
هوية الحزمة في الملخص (٣٩)، فلتر/مدة سجل التشغيل (٤٠)، إلغاء خادمي
لطلب الاستعادة (٢٩)، اسم عشوائي واحتفاظ وحذف نسخ الشركة (٢٦)،
نسخة Docker قبل migrate (٢٧).
"""

import tarfile
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from backup import package, services
from backup.models import BackupRun, BackupSettings, CompanyBackup, ResetRequest
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company


class RawErrorTests(SimpleTestCase):
    def test_pg_failure_hides_raw_stderr_path(self):
        message = services._pg_failure(
            "pg_dump: error: could not open /srv/secret/path.dump",
            what="فشل إنشاء النسخة الاحتياطية",
        )
        self.assertNotIn("/srv/secret", message)
        self.assertIn("سجل الخادم", message)


class DeleteCompanionsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backup_root = Path(self.tmp.name) / "backups"
        self.secondary = Path(self.tmp.name) / "secondary"
        self.backup_root.mkdir()
        self.secondary.mkdir()
        patcher = mock.patch.object(services, "backup_dir", return_value=self.backup_root)
        patcher.start()
        self.addCleanup(patcher.stop)
        BackupSettings.objects.create(company=self.company, secondary_dir=str(self.secondary))
        self.older = BackupRun.objects.create(company=self.company, filename="older.dump", status=BackupRun.STATUS_OK)
        self.newer = BackupRun.objects.create(company=self.company, filename="newer.dump", status=BackupRun.STATUS_OK)
        BackupRun.objects.filter(pk=self.older.pk).update(started_at=timezone.now() - timedelta(days=2))
        self.older.refresh_from_db()
        for folder in (self.backup_root, self.secondary):
            (folder / "older.dump").write_bytes(b"x")
            services.backup_checksum_path(folder / "older.dump").write_text("digest\n", encoding="utf-8")

    def test_delete_removes_checksum_and_secondary_copy(self):
        services.delete_backup_run(self.older)
        for folder in (self.backup_root, self.secondary):
            self.assertFalse((folder / "older.dump").exists())
            self.assertFalse(services.backup_checksum_path(folder / "older.dump").exists())
        self.assertFalse(BackupRun.objects.filter(pk=self.older.pk).exists())

    def test_audit_failure_keeps_run_and_primary_file(self):
        with mock.patch("audit.services.log_action", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                services.delete_backup_run(self.older)
        self.assertTrue(BackupRun.objects.filter(pk=self.older.pk).exists())
        self.assertTrue((self.backup_root / "older.dump").exists())


class _FakeConn:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        rows = self.rows

        class _Cursor:
            def fetchall(self_inner):
                return rows

            def fetchone(self_inner):
                return rows[0] if rows else None

        return _Cursor()


class PreviousDatabaseTests(SimpleTestCase):
    def test_sort_by_embedded_stamp_not_lexicographic(self):
        rows = [
            ("erp_prev_c9_20261220_020000_aaaaaaaa",),
            ("erp_prev_c10_20261219_020000_bbbbbbbb",),
            ("erp_prev_sys_20261221_020000_cccccccc",),
        ]
        with mock.patch.object(services, "_maintenance_conn", return_value=_FakeConn(rows)):
            names = services._previous_databases("erp")
        self.assertEqual(
            names,
            [
                "erp_prev_c10_20261219_020000_bbbbbbbb",
                "erp_prev_c9_20261220_020000_aaaaaaaa",
                "erp_prev_sys_20261221_020000_cccccccc",
            ],
        )

    def test_truncated_base_still_own_prev(self):
        target = "a_very_long_database_name_for_a_client_installation_erp"
        # التسمية تقصّ الأساس ليملأ حد ٦٣ بايت بالضبط.
        name = f"{target[:30]}_prev_c3_20261220_020000_aaaaaaaa"
        self.assertEqual(len(name), 63)
        self.assertTrue(services._is_own_restore_db(name, target, "prev"))
        self.assertFalse(services._is_own_restore_db(name, "other_db", "prev"))
        # اسم أقصر من الحد بأساس هو بادئة من اسمنا: قاعدة تنصيب آخر.
        other = f"{target[:30]}_prev_c3_20261220_020000_aaaaaaaa"[:50] + "_prev_sys_20261220_020000_bbbbbbbb"
        self.assertFalse(services._is_own_restore_db("erp_prev_sys_20261220_020000_bbbbbbbb", "erp_v3", "prev"))
        self.assertFalse(services._is_own_restore_db(other, target, "prev"))


class SweepOrphanRestoreDbTests(SimpleTestCase):
    def test_old_idle_temp_dropped_live_and_recent_kept(self):
        old_stamp = (timezone.now() - timedelta(days=2)).strftime("%Y%m%d_%H%M%S")
        recent_stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        rows = [
            (f"erp_restore_sys_{old_stamp}_aaaaaaaa", 0),
            (f"erp_restore_sys_{old_stamp}_bbbbbbbb", 2),
            (f"erp_restore_sys_{recent_stamp}_cccccccc", 0),
            (f"erp_prev_sys_{old_stamp}_dddddddd", 0),
        ]
        with (
            mock.patch.object(services, "_maintenance_conn", return_value=_FakeConn(rows)),
            mock.patch.object(services, "db_settings", return_value={"NAME": "erp"}),
            mock.patch.object(services, "_drop_database_quiet") as drop,
        ):
            dropped = services.sweep_orphan_restore_databases()
        self.assertEqual(dropped, 1)
        drop.assert_called_once_with(f"erp_restore_sys_{old_stamp}_aaaaaaaa")


class PackageChangeTests(SimpleTestCase):
    def test_media_changed_during_add_aborts(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "photo.jpg"
            source.write_bytes(b"x" * 100)

            class FakeTar:
                def gettarinfo(self, name, arcname=None):
                    info = tarfile.TarInfo(arcname)
                    info.size = Path(name).stat().st_size
                    return info

                def addfile(self, info, reader):
                    reader.read()
                    # كاتب آخر يعدّل المرفق أثناء الضم.
                    with open(source, "ab") as handle:
                        handle.write(b"y")

            with self.assertRaises(package.PackageError):
                package._add_path_hashed(FakeTar(), source, "media/photo.jpg")

    def test_summary_carries_identity(self):
        summary = package.summary(
            {
                "format": package.FORMAT,
                "version": 1,
                "created_at": "2026-12-20T02:00:00+00:00",
                "database": "erp_v3",
                "company_id": 7,
                "app_version": "1.2.3",
                "parts": {},
                "missing": [],
                "complete": True,
            }
        )
        self.assertEqual(summary["database"], "erp_v3")
        self.assertEqual(summary["company_id"], 7)
        self.assertEqual(summary["app_version"], "1.2.3")


class PostRestoreTests(TestCase):
    def test_open_item_tables_match_models(self):
        expected = {
            "pos_sessions": apps.get_model("retail", "PosSession")._meta.db_table,
            "insurance_claims": apps.get_model("medical", "InsuranceClaim")._meta.db_table,
            "cheques": apps.get_model("cheques", "Cheque")._meta.db_table,
        }
        actual = {key: table for key, _label, table, _cond in services.POST_RESTORE_OPEN_ITEMS}
        self.assertEqual(actual, expected)

    def test_open_items_warning_lists_counts(self):
        text = services.post_restore_open_items_warning(
            {"pos_sessions": {"count": 2, "sample_ids": [5, 6]}, "cheques": {"count": 1, "sample_ids": [9]}}
        )
        self.assertIn("وردية نقطة بيع مفتوحة: 2", text)
        self.assertIn("شيك غير مصفّى: 1", text)
        self.assertIsNone(services.post_restore_open_items_warning({}))


class AdminPasswordsFlaggedTests(TransactionTestCase):
    # الدالة تغلق اتصال القاعدة القديمة بعد التبديل: داخل معاملة
    # TestCase ينكسر الاتصال، فهذا الاختبار بمعاملات حقيقية.
    def test_admin_passwords_flagged(self):
        company, _branch, manager = make_company()
        admin = User.objects.create_superuser(username="fix3-root", password="x", company=company)
        plain = User.objects.create_user(username="fix3-plain", password="x", company=company)
        flagged = services.flag_restored_admin_passwords()
        self.assertGreaterEqual(flagged, 1)
        admin.refresh_from_db()
        plain.refresh_from_db()
        manager.refresh_from_db()
        self.assertTrue(admin.must_change_password)
        self.assertFalse(plain.must_change_password)


class SupersededResetBackupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backup_root = Path(self.tmp.name)
        patcher = mock.patch.object(services, "backup_dir", return_value=self.backup_root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_new_request_deletes_superseded_company_backup(self):
        folder = self.backup_root / "companies" / f"c{self.company.pk}"
        folder.mkdir(parents=True)
        old_file = folder / "erp-v3-company-old.zip.enc"
        old_file.write_bytes(b"old")
        CompanyBackup.objects.create(company=self.company, filename=old_file.name, size_bytes=3)
        ResetRequest.objects.create(
            user=self.user,
            token_hash="a" * 64,
            company_name=self.company.name,
            company_id=self.company.pk,
            backup_filename="full-old.dump",
            company_backup_filename=old_file.name,
            company_backup_expires_at=timezone.now() + timedelta(days=7),
            backup_created_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        new_record = CompanyBackup.objects.create(
            company=self.company, filename="erp-v3-company-new.zip.enc", size_bytes=3
        )
        new_record.one_time_password = "pw"
        with (
            mock.patch.object(services, "create_auto_backup", return_value={"filename": "full-new.dump", "size": 10}),
            mock.patch.object(
                services, "create_company_backup", return_value=(new_record, folder / new_record.filename)
            ),
        ):
            services.request_reset(self.user)
        self.assertFalse(old_file.exists())
        self.assertFalse(CompanyBackup.objects.filter(filename=old_file.name).exists())
        self.assertTrue(CompanyBackup.objects.filter(filename=new_record.filename).exists())


class CancelRestoreTests(TestCase):
    def test_cancel_invalidates_token_and_deletes_staged_file(self):
        from backup.models import RestoreRequest

        company, _branch, _user = make_company()
        admin = User.objects.create_superuser(username="fix3-cancel-root", password="x", company=company)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        staged_dir = Path(tmp.name) / f"{services.RESTORE_STAGING_PREFIX}test"
        staged_dir.mkdir()
        staged = staged_dir / "backup.dump"
        staged.write_bytes(b"dump")
        token = "cancel-token-123"
        request = RestoreRequest.objects.create(
            user=admin,
            token_hash=services._hash_token(token),
            filename="backup.dump",
            staged_path=str(staged),
            size_bytes=4,
            sha256="b" * 64,
            database_name="erp",
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        result = services.cancel_restore(admin, token)
        self.assertTrue(result["cancelled"])
        self.assertFalse(staged_dir.exists())
        request.refresh_from_db()
        self.assertIsNotNone(request.used_at)
        with self.assertRaises(services.BackupError):
            services.cancel_restore(admin, token)


class CompanyBackupRetentionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(services, "backup_dir", return_value=Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.folder = Path(self.tmp.name) / "companies" / f"c{self.company.pk}"
        self.folder.mkdir(parents=True)

    def _record(self, name, days_ago):
        (self.folder / name).write_bytes(b"x")
        record = CompanyBackup.objects.create(company=self.company, filename=name, size_bytes=1)
        CompanyBackup.objects.filter(pk=record.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
        record.refresh_from_db()
        return record

    def test_prune_keeps_newest_and_protects_pending_reset(self):
        newest = self._record("newest.zip.enc", 0)
        middle = self._record("middle.zip.enc", 1)
        protected = self._record("protected.zip.enc", 2)
        oldest = self._record("oldest.zip.enc", 3)
        ResetRequest.objects.create(
            user=self.user,
            token_hash="c" * 64,
            company_name=self.company.name,
            company_id=self.company.pk,
            company_backup_filename=protected.filename,
            company_backup_expires_at=timezone.now() + timedelta(days=7),
            backup_created_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        removed = services.prune_company_backups(self.company, keep=2)
        self.assertEqual(removed, 1)
        self.assertTrue((self.folder / newest.filename).exists())
        self.assertTrue((self.folder / middle.filename).exists())
        self.assertTrue((self.folder / protected.filename).exists())
        self.assertFalse((self.folder / oldest.filename).exists())
        with self.assertRaises(services.BackupError):
            services.delete_company_backup(protected, actor=self.user)
        services.delete_company_backup(middle, actor=self.user)
        self.assertFalse((self.folder / middle.filename).exists())

    def test_same_second_names_do_not_collide(self):
        from backup import company_export

        def fake_export(company, path, password=None):
            Path(path).write_bytes(b"zip")
            return {"counts": {"rows": 1, "files": 0}}

        with mock.patch.object(company_export, "export_company", side_effect=fake_export):
            first, _ = services.create_company_backup(self.company, actor=self.user)
            second, _ = services.create_company_backup(self.company, actor=self.user)
        self.assertNotEqual(first.filename, second.filename)
        self.assertTrue((self.folder / first.filename).exists())
        self.assertTrue((self.folder / second.filename).exists())


class PreMigrateBackupTests(TestCase):
    def test_no_pending_migrations_skips_backup(self):
        from backup.management.commands.backup_now import Command

        self.assertFalse(Command._needs_pre_migrate_backup())


class RunFilterSerializerTests(TestCase):
    def test_duration_seconds(self):
        from backup.serializers import BackupRunSerializer

        company = create_company_with_setup(name=unique_company_name())
        run = BackupRun.objects.create(company=company, filename="a.dump", status=BackupRun.STATUS_OK)
        BackupRun.objects.filter(pk=run.pk).update(
            started_at=timezone.now() - timedelta(seconds=95), finished_at=timezone.now()
        )
        run.refresh_from_db()
        self.assertEqual(BackupRunSerializer(run).data["duration_seconds"], 95)
