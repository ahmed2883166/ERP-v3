"""دفعة إصلاح 2 — نسخ أساسي: بنود عالية باقية خارج دفعة 1 (22، 20/21، 25، 15).

3 تمديد مهلة رمز الاستعادة عند الفشل، 12 نسخة مشتركة لجداول الدفعة،
18 M2M خارجي بهويته وفشل عند فقد رابطه، 19 تدفق ملفات/تشفير،
24 مخطط باتجاهين، كسر alias لقطة التصدير، وجزئي 26 (اسم عشوائي)
و30 (تحذير تدقيق).
"""

import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from backup import company_export, company_restore, export_crypto, services
from backup.company_export import export_company
from backup.company_restore import CompanyBackupError, restore_company
from backup.models import BackupRun, BackupSchedule, RestoreRequest
from core.models import Company, User
from retail.tests import make_company

PASSWORD = "fix2-batch2-password-123"


def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class StreamingCryptoTests(TestCase):
    def test_file_roundtrip_and_bytes_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "plain.zip"
            src.write_bytes(os.urandom(3 * 1024 * 1024 + 17))
            enc = Path(tmp) / "plain.zip.enc"
            export_crypto.encrypt_file(src, enc, PASSWORD)
            # توافق الصيغة: ملف متدفق يُفك بالمسار القديم والعكس.
            self.assertEqual(export_crypto.decrypt_bytes(enc.read_bytes(), PASSWORD), src.read_bytes())
            out = Path(tmp) / "out.zip"
            export_crypto.decrypt_file(enc, out, PASSWORD)
            self.assertEqual(out.read_bytes(), src.read_bytes())
            enc2 = Path(tmp) / "bytes.enc"
            enc2.write_bytes(export_crypto.encrypt_bytes(src.read_bytes(), PASSWORD))
            out2 = Path(tmp) / "out2.zip"
            export_crypto.decrypt_file(enc2, out2, PASSWORD)
            self.assertEqual(out2.read_bytes(), src.read_bytes())

    def test_wrong_password_leaves_no_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.bin"
            src.write_bytes(b"x" * 100000)
            enc = Path(tmp) / "a.enc"
            export_crypto.encrypt_file(src, enc, PASSWORD)
            out = Path(tmp) / "a.out"
            with self.assertRaises(export_crypto.ExportCryptoError):
                export_crypto.decrypt_file(enc, out, "wrong-password-12345")
            self.assertFalse(out.exists())


class RestoreTokenExtensionTests(TestCase):
    def test_release_extends_expiry(self):
        _company, _branch, user = make_company()
        req = RestoreRequest.objects.create(
            user=user,
            token_hash="x" * 64,
            filename="b.dump",
            staged_path=_tmp_path("b.dump"),
            size_bytes=1,
            sha256="y" * 64,
            database_name="db",
            expires_at=timezone.now() - timedelta(minutes=2),
            used_at=timezone.now(),
        )
        services._release_restore_reservation(req.pk, "b.dump", "y" * 64, user, RuntimeError("boom"))
        req.refresh_from_db()
        self.assertIsNone(req.used_at)
        self.assertGreater(req.expires_at, timezone.now() + timedelta(minutes=9))


class SharedScheduledBackupTests(TransactionTestCase):
    def test_batch_dumps_once_for_two_schedules(self):
        company, _branch, _user = make_company()
        other = Company.objects.create(name="شركة ثانية للنسخ المشترك", currency=company.currency)
        schedules = [
            BackupSchedule.objects.create(company=company, keep_n=7),
            BackupSchedule.objects.create(company=other, keep_n=7),
        ]
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_DIR=tmp):

            def fake_write(path):
                Path(path).write_bytes(b"shared-backup-content")
                services.write_backup_checksum(Path(path))
                return Path(path)

            with mock.patch.object(services, "write_encrypted_backup", side_effect=fake_write) as write:
                runs = services.run_scheduled_backups_batch(schedules)
            self.assertEqual(write.call_count, 1)
            self.assertEqual([r.status for r in runs], [BackupRun.STATUS_OK] * 2)
            self.assertNotEqual(runs[0].filename, runs[1].filename)
            for run in runs:
                self.assertEqual((Path(tmp) / run.filename).read_bytes(), b"shared-backup-content")


class SnapshotAliasTests(TransactionTestCase):
    def test_nested_snapshots_have_unique_aliases(self):
        with company_export._snapshot() as first:
            with company_export._snapshot() as second:
                self.assertNotEqual(first, second)
                for alias in (first, second):
                    with connections[alias].cursor() as cursor:
                        cursor.execute("SELECT 1")
                        self.assertEqual(cursor.fetchone()[0], 1)


class ExternalM2MAndSchemaTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _export(self, name="company.zip"):
        path = Path(self.tmp) / name
        manifest = export_company(self.company, path, password=PASSWORD)
        return Path(str(path) + ".enc") if not str(path).endswith(".enc") else path, manifest

    def test_group_membership_restored_by_identity_and_audit_warned(self):
        group = Group.objects.create(name="مجموعة دفعة2")
        self.user.groups.add(group)
        path, manifest = self._export()
        self.assertTrue(any("التدقيق" in w for w in manifest["warnings"]))
        self.assertIn("schema", manifest)
        report = restore_company(path, password=PASSWORD, actor=self.user)
        restored = User.objects.get(company_id=report["company_id"], username__startswith=self.user.username)
        self.assertEqual(list(restored.groups.values_list("name", flat=True)), ["مجموعة دفعة2"])
        self.assertTrue(any("التدقيق" in w for w in report["warnings"]))

    def test_missing_group_fails_restore_and_rolls_back(self):
        group = Group.objects.create(name="مجموعة ستختفي")
        self.user.groups.add(group)
        path, _manifest = self._export("gone.zip")
        group.delete()
        before = Company.objects.count()
        with self.assertRaises(CompanyBackupError):
            restore_company(path, password=PASSWORD, actor=self.user)
        self.assertEqual(Company.objects.count(), before)

    def test_schema_missing_material_field_and_unknown_m2m_refused(self):
        company_fields = [f.attname for f in Company._meta.concrete_fields if f.attname != "name"]
        package = SimpleNamespace(
            rows={"core.Company": [{"id": 1}]},
            manifest={"schema": {"core.Company": company_fields}},
            m2m={},
        )
        with self.assertRaises(CompanyBackupError):
            company_restore._assert_schema_matches(package)
        package2 = SimpleNamespace(
            rows={},
            manifest={"schema": {}},
            m2m={"core.User.nope": {"model": "core.User", "field": "nope", "target": "auth.Group", "pairs": []}},
        )
        with self.assertRaises(CompanyBackupError):
            company_restore._assert_schema_matches(package2)


class CompanyBackupNameTests(TestCase):
    def test_same_second_names_differ(self):
        company, _branch, user = make_company()
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_DIR=tmp):

            def fake_export(_company, path, *, actor=None, password=None):
                Path(path).write_bytes(b"enc")
                return {"counts": {"rows": 0, "files": 0}}

            with mock.patch.object(company_export, "export_company", side_effect=fake_export):
                first, _ = services.create_company_backup(company, actor=user, password=PASSWORD)
                second, _ = services.create_company_backup(company, actor=user, password=PASSWORD)
            self.assertNotEqual(first.filename, second.filename)
