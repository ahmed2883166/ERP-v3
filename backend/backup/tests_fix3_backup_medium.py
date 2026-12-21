"""دفعة ٣ — بنود متوسطة في النسخ الاحتياطي الأساسي (على 78617e94).

٤١ مفتاح قديم/وجهة ثانية، ٤٢ حدود فك ZIP، ٤٣ ملفات غير مباشرة،
٤٤/٤٨ تقرير وتحقق الاسترجاع، ٣٤ تقليم العمر، ٤٧ تدقيق الاستبدال،
٤٩ دور المسترجع، كسر سابق ٢ يتامى طلب التصفير، كسر جديد ٣ رمز
الاستعادة بعد التبديل.
"""

import contextlib
import hashlib
import os
import tempfile
import time
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from backup import company_restore, crypto, services
from backup.company_export import trial_balance
from backup.models import CompanyBackup, ResetRequest, RestoreRequest
from backup.services import confirm_restore
from core.models import User
from retail.tests import make_company


class PruneAgeWindowTests(TestCase):
    """٣٤: العمر لا يمحو نافذة العدد."""

    def test_weekly_keep_window_survives_age(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            paths = []
            for index in range(5):
                path = directory / f"{services.SCHEDULED_BACKUP_PREFIX}2026010{index}_000000_000000-{index:08x}.dump"
                path.write_bytes(b"x")
                stamp = time.time() - (35 + index) * 86400
                os.utime(path, (stamp, stamp))
                paths.append(path)
            removed = services._prune_dir(directory, services.SCHEDULED_BACKUP_PREFIX, keep=7, keep_days=30)
            self.assertEqual(removed, 0)
            self.assertTrue(all(path.exists() for path in paths))

    def test_beyond_keep_still_pruned(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            for index in range(4):
                path = directory / f"{services.SCHEDULED_BACKUP_PREFIX}2026010{index}_000000_000000-{index:08x}.dump"
                path.write_bytes(b"x")
                stamp = time.time() - index * 60
                os.utime(path, (stamp, stamp))
            removed = services._prune_dir(directory, services.SCHEDULED_BACKUP_PREFIX, keep=2, keep_days=30)
            self.assertEqual(removed, 2)
            self.assertEqual(len(list(directory.glob("*.dump"))), 2)


class LegacyKeyTests(SimpleTestCase):
    """٤١: مفتاح مكرر داخل مجلد النسخ يُحذف، والوجهة الثانية محمية."""

    def test_same_key_duplicate_inside_backups_is_removed(self):
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            (base / "backups").mkdir()
            (base / "keys").mkdir()
            text = crypto.generate_key_text()
            legacy = base / "backups" / "backup_encryption.key"
            legacy.write_text(text + "\n", encoding="utf-8")
            (base / "keys" / "backup_encryption.key").write_text(text + "\n", encoding="utf-8")
            with override_settings(BASE_DIR=base, BACKUP_ENCRYPTION_KEY_FILE="", BACKUP_DIR=""):
                crypto.migrate_legacy_key_file()
            self.assertFalse(legacy.exists())

    def test_key_inside_secondary_root_is_refused(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "secondary"
            root.mkdir()
            with override_settings(BASE_DIR=Path(work), BACKUP_DIR="", BACKUP_SECONDARY_ROOT=str(root)):
                with self.assertRaises(crypto.BackupCryptoError):
                    crypto.assert_key_outside_backups(root / "backup_encryption.key")


class ZipSizeLimitTests(SimpleTestCase):
    """٤٢: حزمة تتجاوز حد الفك تُرفض قبل قراءة أي عضو."""

    def _package(self, payload):
        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("data/big.jsonl", payload)
        return tmp.name

    def test_member_over_limit_refused(self):
        path = self._package(b"0" * 5000)
        with override_settings(BACKUP_COMPANY_MAX_MEMBER_BYTES=1000):
            with self.assertRaises(company_restore.CompanyBackupError):
                company_restore.BackupPackage(path)

    def test_total_over_limit_refused(self):
        path = self._package(b"0" * 5000)
        with override_settings(BACKUP_COMPANY_MAX_MEMBER_BYTES=100000, BACKUP_COMPANY_MAX_TOTAL_BYTES=1000):
            with self.assertRaises(company_restore.CompanyBackupError):
                company_restore.BackupPackage(path)


class SanitizeUserRoleTests(SimpleTestCase):
    """٤٩: دور admin لا يبقى للمستخدم المسترجع."""

    def test_admin_role_downgraded_to_viewer(self):
        company = SimpleNamespace(pk=7)
        with mock.patch.object(company_restore, "_unique_username", return_value="boss-r7"):
            values = company_restore._sanitize_user(
                {"username": "boss", "role": "admin", "is_superuser": True, "is_staff": True}, company
            )
        self.assertEqual(values["role"], "viewer")
        self.assertFalse(values["is_superuser"])
        self.assertFalse(values["is_staff"])


class IndirectMediaNamesTests(SimpleTestCase):
    """٤٣: ملفات موديلات النطاق غير المباشر تدخل جمع التصفير."""

    def test_scoped_queryset_files_are_collected(self):
        from attachments.models import Attachment

        fake_qs = mock.Mock()
        fake_qs.values_list.return_value = [("logistics/additions/receipt.pdf",), ("",)]
        company = SimpleNamespace(pk=3, logo=None)
        with mock.patch.object(services, "_company_scoped_querysets", return_value={Attachment: fake_qs}):
            names = services.company_media_names(company)
        self.assertIn("logistics/additions/receipt.pdf", names)


class VerifyReportTests(TestCase):
    """٤٤/٤٨: المفقود وغير المحلول يظهران تحذيرًا لا نجاحًا صامتًا."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _package(self):
        return SimpleNamespace(
            manifest={"tables": {}, "totals": trial_balance(self.company)},
            file_entries=lambda: [],
            missing_file_entries=lambda: [{"storage_name": "attachments/1/lost.pdf"}],
        )

    def test_missing_file_and_unresolved_m2m_warn(self):
        report = company_restore._verify(
            self._package(),
            self.company,
            {},
            m2m_report={"rows": 0, "unresolved": 2},
            files_report={"written": 0, "skipped": ["attachments/1/skipped.pdf"]},
            plain_report={"remapped": 0, "cleared": 1},
        )
        self.assertEqual(report["files_missing"], ["attachments/1/lost.pdf"])
        self.assertEqual(len(report["warnings"]), 4)
        self.assertTrue(report["verification"]["checked"])
        self.assertTrue(report["verification"]["not_checked"])


class SupersededAuditTests(TestCase):
    """٤٧: تدقيق الشركة القديم يُفصل ويُوسم قبل الاستبدال."""

    def test_audit_detached_and_marked(self):
        company, branch, user = make_company()
        entry = AuditLog.objects.create(
            company=company,
            branch=branch,
            user=user,
            action=AuditLog.Action.POST,
            resource_type="journal_entry",
            object_id=120,
            label="رحّل قيد 120",
            details={},
        )
        detached = company_restore._detach_superseded_audit(company)
        self.assertEqual(detached, 1)
        entry.refresh_from_db()
        self.assertIsNone(entry.company_id)
        self.assertIsNone(entry.branch_id)
        self.assertTrue(entry.details.get("superseded_by_company_restore"))


class SupersededResetBackupTests(TestCase):
    """كسر سابق ٢: ملف نسخة الطلب المُبطَل وفهرسه يُحذفان."""

    def test_orphan_file_and_index_removed_but_new_kept(self):
        company, _branch, user = make_company()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "companies" / f"c{company.pk}"
            folder.mkdir(parents=True)
            old = folder / "old.zip.enc"
            old.write_bytes(b"x")
            new = folder / "new.zip.enc"
            new.write_bytes(b"y")
            CompanyBackup.objects.create(company=company, filename="old.zip.enc", created_by=user)
            CompanyBackup.objects.create(company=company, filename="new.zip.enc", created_by=user)
            with override_settings(BACKUP_DIR=work):
                removed = services._purge_superseded_reset_backups(
                    company, ["old.zip.enc", "new.zip.enc"], keep_filename="new.zip.enc"
                )
            self.assertEqual(removed, 1)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertFalse(CompanyBackup.objects.filter(filename="old.zip.enc").exists())
            self.assertTrue(CompanyBackup.objects.filter(filename="new.zip.enc").exists())


class RestoreAfterSwapTests(TestCase):
    """كسر جديد ٣: فشل بعد التبديل لا يُفرج عن الرمز ويُبلَّغ جزئيًا."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        staged_dir = Path(self._tmp.name) / "stage"
        staged_dir.mkdir()
        self.staged = staged_dir / "staged.dump"
        self.staged.write_bytes(b"x" * 64)
        self.user = User.objects.create_superuser(username="restore-swap", password="pass12345", email="s@example.test")
        self.token = "tok-swap-3"
        self.database = "erp_restore_swap"
        self.req = RestoreRequest.objects.create(
            user=self.user,
            token_hash=services._hash_token(self.token),
            filename="staged.dump",
            staged_path=str(self.staged),
            size_bytes=self.staged.stat().st_size,
            sha256=hashlib.sha256(self.staged.read_bytes()).hexdigest(),
            database_name=self.database,
            expires_at=timezone.now() + timedelta(minutes=10),
        )

    def test_failure_after_swap_is_partial_and_token_consumed(self):
        error = services.BackupError(
            "فشلت المرفقات بعد التبديل",
            swapped=True,
            previous_database="erp_prev_swap",
            database=self.database,
        )
        with mock.patch("backup.services.perform_restore", side_effect=error):
            result = confirm_restore(self.user, self.token, "pass12345", self.database)
        self.assertTrue(result["partial"])
        self.assertEqual(result["previous_database"], "erp_prev_swap")
        self.assertTrue(result["warnings"])
        self.assertFalse(self.staged.exists(), "الملف المحجوز بقى بعد تبديل تم")
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.used_at, "الرمز أُفرج عنه بعد تبديل تم")


class PerformRestoreAfterSwapTests(SimpleTestCase):
    """كسر جديد ٣: فشل خروج سياق فك التشفير بعد التبديل يُوسم swapped."""

    def test_plain_backup_exit_failure_after_swap_is_tagged(self):
        @contextlib.contextmanager
        def exploding_plain(path):
            yield (Path("plain.dump"), True)
            raise OSError("تعذّر حذف مجلد فك التشفير المؤقت")

        actor = SimpleNamespace(company=None, company_id=1)
        result = {"database": "erp_v3", "previous_database": "erp_v3_prev_1", "warnings": []}
        with (
            mock.patch.object(services, "assert_system_backup_admin"),
            mock.patch.object(services, "restore_system_lock", return_value=contextlib.nullcontext()),
            mock.patch.object(services, "assert_backup_checksum"),
            mock.patch.object(services, "plain_backup", exploding_plain),
            mock.patch.object(services, "_perform_restore_plain", return_value=result),
        ):
            with self.assertRaises(services.BackupError) as caught:
                services.perform_restore(Path("backup.dump"), actor=actor)
        self.assertTrue(caught.exception.swapped)
        self.assertEqual(caught.exception.previous_database, "erp_v3_prev_1")
        self.assertEqual(caught.exception.database, "erp_v3")


class SupersededResetGuardTests(TestCase):
    """كسر سابق ٢: اسم يشير إليه طلب آخر ساري الرابط لا يُحذف."""

    def test_filename_still_referenced_by_live_link_is_kept(self):
        company, _branch, user = make_company()
        ResetRequest.objects.create(
            user=user,
            token_hash="a" * 64,
            company_name=company.name,
            company_id=company.pk,
            backup_filename="full.dump",
            backup_created_at=timezone.now(),
            company_backup_filename="shared.zip.enc",
            company_backup_expires_at=timezone.now() + timedelta(days=7),
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "companies" / f"c{company.pk}"
            folder.mkdir(parents=True)
            shared = folder / "shared.zip.enc"
            shared.write_bytes(b"x")
            with override_settings(BACKUP_DIR=work):
                removed = services._purge_superseded_reset_backups(company, ["shared.zip.enc"])
            self.assertEqual(removed, 0)
            self.assertTrue(shared.exists())
