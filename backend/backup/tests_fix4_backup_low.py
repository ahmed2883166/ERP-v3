"""إصلاحات الدفعة الرابعة — نسخ/حزمة منخفضة (٥٥/٥٦/٥٧/٥٨ + حزمة ٥١-٥٤).

٥٥ مقارنة غير المرحّل بالمدين/الدائن لا العدد فقط، ٥٦ قاعدتا رجوع
وتجربة استعادة مسجّلة، ٥٧ العدّادات لا ترجع عند الاستبدال، ٥٨ نص
client.json المضلل، حزمة٥١ إبطال رموز الاستعادة السابقة وعدّ محاولات
كلمة السر، حزمة٥٢ صلاحيات/روابط رمزية، حزمة٥٣ تلميح المجدول،
حزمة٥٤ إعلان نسخة أداة المالك (نص في السكربت/الدليل — لا اختبار هنا).
"""

import os
import shutil
import stat
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from audit.models import AuditLog
from backup import company_restore, services
from backup.company_export import export_company, trial_balance
from backup.company_restore import CompanyBackupError, confirmation_code, restore_company
from backup.models import RestoreRequest
from core.models import Sequence, User
from retail.tests import make_company

PASSWORD = "Fix4-Test-Password-123"
ADMIN_PASSWORD = "Fix4-Admin-Password-123"


def _upload(content=b"PGDMP-fake-backup"):
    return SimpleUploadedFile("backup.dump", content, content_type="application/octet-stream")


class UnpostedTotalsVerifyTests(TestCase):
    """٥٥: نفس عدد القيود غير المرحّلة بمبلغ مختلف لا يمرّ «ناجحًا»."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        debit = ChartOfAccount.objects.filter(company=self.company, kind="asset").first()
        credit = ChartOfAccount.objects.filter(company=self.company, kind="revenue").first()
        entry = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date="2026-12-01",
            description="مسودة",
            status="DRAFT",
            created_by=self.user,
        )
        JournalLine.objects.create(entry=entry, account=debit, debit=Decimal("10000"))
        JournalLine.objects.create(entry=entry, account=credit, credit=Decimal("10000"))

    def _package(self, totals):
        return SimpleNamespace(
            manifest={"tables": {}, "totals": totals},
            file_entries=lambda: [],
        )

    def test_matching_unposted_amounts_pass(self):
        totals = trial_balance(self.company)
        self.assertEqual(totals["unposted_debit"], "10000.00")
        report = company_restore._verify(self._package(totals), self.company, {})
        self.assertEqual(report["mismatches"], [])

    def test_reversed_unposted_amount_same_count_fails(self):
        totals = trial_balance(self.company)
        # العدد والسطور والبصمة كما هي — المبلغ وحده تغيّر (عكس ١٠٬٠٠٠).
        totals["unposted_debit"] = "0.00"
        totals["unposted_credit"] = "0.00"
        with self.assertRaises(CompanyBackupError) as raised:
            company_restore._verify(self._package(totals), self.company, {})
        self.assertIn("unposted_debit", str(raised.exception))


class CounterRollbackTests(TransactionTestCase):
    """٥٧: الاستبدال بنسخة أقدم لا يرجّع عدّادات الترقيم."""

    def test_replace_keeps_higher_counters_and_warns(self):
        company, _branch, user = make_company()
        company.invoice_counter = 100
        company.save(update_fields=["invoice_counter"])
        Sequence.objects.update_or_create(company=company, doc_type="invoice_counter", defaults={"value": 100})
        with TemporaryDirectory() as work:
            path = Path(work) / "company.zip.enc"
            with override_settings(BACKUP_DIR=work):
                export_company(company, path, password=PASSWORD)
                # صدرت فواتير بعد النسخة حتى ١٣٠، ثم استُبدلت الشركة بها.
                company.invoice_counter = 130
                company.save(update_fields=["invoice_counter"])
                Sequence.objects.filter(company=company, doc_type="invoice_counter").update(value=130)
                code = confirmation_code(path, company.pk, password=PASSWORD)
                report = restore_company(
                    path,
                    target=company.pk,
                    replace=True,
                    confirm=code,
                    force_posted=True,
                    actor=user,
                    password=PASSWORD,
                    safety_password=PASSWORD,
                )
        company.refresh_from_db()
        self.assertEqual(company.invoice_counter, 130)
        self.assertEqual(Sequence.objects.get(company=company, doc_type="invoice_counter").value, 130)
        kept = {item["counter"]: item for item in report["counters_kept"]}
        self.assertEqual(kept["invoice_counter"]["restored"], 100)
        self.assertEqual(kept["invoice_counter"]["kept"], 130)
        self.assertTrue(report["warnings"])
        self.assertIn("invoice_counter", report["warnings"][0])


class RestoreTokenHardeningTests(TestCase):
    """حزمة٥١: رمز حيّ واحد لكل مستخدم + حد محاولات كلمة السر."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.superuser = User.objects.create_superuser(username="root-fix4", password=ADMIN_PASSWORD)
        self.addCleanup(self._cleanup_staged)

    def _cleanup_staged(self):
        for req in RestoreRequest.objects.all():
            if req.staged_path:
                shutil.rmtree(Path(req.staged_path).parent, ignore_errors=True)

    def _request(self):
        with mock.patch.object(services, "validate_backup", return_value=(True, "")):
            return services.request_restore(self.superuser, _upload())

    def test_new_request_invalidates_previous_token_and_file(self):
        first = self._request()
        first_req = RestoreRequest.objects.order_by("id").first()
        first_staged = Path(first_req.staged_path)
        self.assertTrue(first_staged.exists())

        second = self._request()

        first_req.refresh_from_db()
        self.assertLessEqual(first_req.expires_at, timezone.now())
        self.assertFalse(first_staged.parent.exists(), "ملف الطلب السابق يُحذف")
        live = RestoreRequest.objects.filter(user=self.superuser, used_at__isnull=True, expires_at__gt=timezone.now())
        self.assertEqual(live.count(), 1)
        with self.assertRaises(services.BackupError) as raised:
            services.confirm_restore(
                self.superuser,
                token=first["token"],
                password=ADMIN_PASSWORD,
                confirmation=first["database"],
            )
        self.assertIn("انتهت صلاحية", str(raised.exception))
        self.assertTrue(second["token"])

    def test_five_wrong_passwords_invalidate_token(self):
        data = self._request()
        for _attempt in range(services.RESTORE_PASSWORD_MAX_ATTEMPTS - 1):
            with self.assertRaises(services.BackupError) as raised:
                services.confirm_restore(
                    self.superuser,
                    token=data["token"],
                    password="wrong-password",
                    confirmation=data["database"],
                )
            self.assertEqual(str(raised.exception), "كلمة سر المشرف العام غير صحيحة.")
        with self.assertRaises(services.BackupError) as raised:
            services.confirm_restore(
                self.superuser,
                token=data["token"],
                password="wrong-password",
                confirmation=data["database"],
            )
        self.assertIn("أُبطل رمز الاستعادة", str(raised.exception))
        req = RestoreRequest.objects.get()
        self.assertLessEqual(req.expires_at, timezone.now())
        self.assertFalse(Path(req.staged_path).parent.exists())


class RestoreTrialAndPrevKeepTests(TestCase):
    """٥٦: قاعدتا رجوع + تجربة استعادة مسجّلة تظهر في حالة المجدول."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_prev_database_keep_is_two(self):
        self.assertEqual(services.PREV_DATABASE_KEEP, 2)
        existing = [f"erp_prev_{index}" for index in range(4)]
        dropped = []
        with (
            mock.patch.object(services, "_previous_databases", return_value=existing),
            mock.patch.object(services, "_drop_database_quiet", side_effect=dropped.append),
        ):
            services._prune_previous_databases("erp", protect=existing[-1])
        self.assertEqual(dropped, existing[:2])

    @contextmanager
    def _trial_mocks(self, restore_side_effect=None):
        with TemporaryDirectory() as work:
            source = Path(work) / "erp-v3-auto-backup-c1-20261221_020000.dump"
            source.write_bytes(b"encrypted")
            with (
                mock.patch.object(services, "maintenance_lock", lambda shared=False: _nullcontext()),
                mock.patch.object(services, "assert_backup_checksum", return_value="x"),
                mock.patch.object(services, "restore_to_database", side_effect=restore_side_effect) as restore,
                mock.patch.object(
                    services,
                    "_trial_database_counts",
                    return_value={"companies": 2, "migrations": 321},
                ),
                mock.patch.object(services, "_drop_database_quiet") as drop,
            ):
                yield source, restore, drop

    def test_trial_success_is_audited_and_announced(self):
        with self._trial_mocks() as (source, restore, drop):
            result = services.run_restore_trial(source)
        self.assertTrue(result["ok"])
        self.assertEqual(result["companies"], 2)
        restore.assert_called_once()
        drop.assert_called_once_with(result["trial_database"])
        row = AuditLog.objects.filter(details__stage="trial-completed").first()
        self.assertIsNotNone(row)
        status = services.scheduler_status(self.company)
        self.assertTrue(status["last_restore_trial_ok"])
        self.assertEqual(status["last_restore_trial_file"], source.name)
        self.assertIsNotNone(status["last_restore_trial_at"])

    def test_trial_failure_is_audited_and_drops_trial_database(self):
        with self._trial_mocks(restore_side_effect=services.BackupError("pg_restore فشل")) as (source, _restore, drop):
            with self.assertRaises(services.BackupError):
                services.run_restore_trial(source)
        drop.assert_called_once()
        self.assertTrue(AuditLog.objects.filter(details__stage="trial-failed").exists())
        self.assertFalse(services.scheduler_status(self.company)["last_restore_trial_ok"])


@contextmanager
def _nullcontext():
    yield


class PermissionHardeningTests(TestCase):
    """حزمة٥٢: صلاحيات مجلد/ملفات النسخ وتخطي الروابط الرمزية."""

    def test_backup_dir_and_checksum_are_owner_only(self):
        if os.name != "posix":
            self.skipTest("صلاحيات POSIX فقط")
        with TemporaryDirectory() as work:
            target = Path(work) / "backups"
            with override_settings(BACKUP_DIR=str(target)):
                self.assertEqual(services.backup_dir(), target)
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
                backup = target / "erp-v3-auto-backup-c1-20261221_020000.dump"
                backup.write_bytes(b"encrypted")
                services.write_backup_checksum(backup)
                sidecar = services.backup_checksum_path(backup)
                self.assertEqual(stat.S_IMODE(sidecar.stat().st_mode), 0o600)

    def test_list_auto_backups_skips_symlinks(self):
        if os.name != "posix":
            self.skipTest("روابط رمزية POSIX")
        company, _branch, _user = make_company()
        with TemporaryDirectory() as work:
            root = Path(work)
            real = root / f"erp-v3-auto-backup-c{company.pk}-20261221_020000.dump"
            real.write_bytes(b"encrypted")
            outside = root / "outside.dump"
            outside.write_bytes(b"secret-size")
            link = root / f"erp-v3-auto-backup-c{company.pk}-20261221_030000.dump"
            link.symlink_to(outside)
            with override_settings(BACKUP_DIR=str(root)):
                listed = services.list_auto_backups(company=company)
            self.assertEqual([item["filename"] for item in listed], [real.name])


class SchedulerHintTests(TestCase):
    """حزمة٥٣: التلميح لعميل الحزمة لا يطلب python manage.py."""

    def test_scheduler_status_command_is_packaged_exe(self):
        # عميل الحزمة المترجمة (frozen) أمره exe؛ شجرة التطوير وحدها
        # فيها python manage.py — التلميح يطابق البيئة الفعلية.
        company, _branch, _user = make_company()
        with mock.patch.object(services.sys, "frozen", True, create=True):
            status = services.scheduler_status(company)
        self.assertEqual(status["command"], "erp-backend.exe run_scheduled_backups")
        self.assertIn("install-backup-scheduler.ps1", status["setup_hint"])
        self.assertIn("last_restore_trial_at", status)
