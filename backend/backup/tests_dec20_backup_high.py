"""بنود عالية في الباك اب (تقرير مطابقة 2a5c8ca5 — القسم د) — 20 ديسمبر 2026.

137: رابط نسخة شركة التصفير كان يورث مهلة رمز التأكيد (10 دقائق) فيموت
     بعدها، ومدير أكّد ومسح يبقى بلا مسار إلى نسخته. صار للرابط مهلة
     مستقلة بالأيام، ويُغلق بتأكيد الاستلام.
92: التصفير كان يمسح بلا فحص أن نسخته ما زالت موجودة وسليمة لحظة المسح
     (تقليم أو حذف يدوي بين الطلب والتأكيد يتركه بلا مرجع). صار يفحص
     الوجود والحجم والبصمة داخل معاملة المسح، والتقليم لا يمسّ نسخة طلب
     تصفير معلّق.
91: تأكيد استعادة فاشل قبل التبديل كان يحرق الرمز ويحذف الملف المحجوز
     (قد يكون غيغابايت) فيضطر المدير لرفعه من جديد. صار يُفرج عن الحجز
     ويُبقي الملف حتى انتهاء مهلة الرمز.
"""

import hashlib
import os
import shutil
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from backup import services
from backup.models import ResetRequest, RestoreRequest
from backup.services import backup_dir, confirm_reset, confirm_restore, request_reset
from core.models import Company, User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

ADMIN_PASSWORD = "Manager-Pass-123456"


def _msg(resp):
    return getattr(resp, "content", None) or b"<FileResponse>"


class ResetCompanyLinkTests(TestCase):
    """بند 137 — مهلة رابط نسخة الشركة مستقلة، وتأكيد الاستلام يُغلقه."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.second = User.objects.create_user(
            username="admin-two",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.second, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.addCleanup(shutil.rmtree, backup_dir() / "companies" / f"c{self.company.pk}", True)

    def _request(self):
        data = request_reset(self.user)
        self.addCleanup((backup_dir() / data["backup"]["filename"]).unlink, True)
        row = ResetRequest.objects.filter(user=self.user).order_by("-pk").first()
        return data, row

    def _company_path(self, filename):
        return backup_dir() / "companies" / f"c{self.company.pk}" / filename

    def test_link_survives_token_expiry(self):
        """الرمز 10 دقائق للتأكيد، والرابط يجب أن يبقى بعدها."""
        _data, row = self._request()
        ResetRequest.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 200, _msg(resp))
        self.assertEqual(
            len(b"".join(resp.streaming_content)), self._company_path(row.company_backup_filename).stat().st_size
        )

    def test_link_expires_after_its_own_window(self):
        _data, row = self._request()
        ResetRequest.objects.filter(pk=row.pk).update(company_backup_expires_at=timezone.now() - timedelta(minutes=1))
        resp = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(resp.status_code, 410, _msg(resp))

    def test_request_reports_independent_window(self):
        data, row = self._request()
        copy = data["company_backup"]
        self.assertEqual(copy["expires_in_days"], services.RESET_COMPANY_BACKUP_TTL_DAYS)
        row.refresh_from_db()
        self.assertIsNotNone(row.company_backup_expires_at)
        self.assertGreater(row.company_backup_expires_at, timezone.now() + timedelta(days=6))
        # مدة الرمز تبقى دقائق — الرابط وحده طال.
        self.assertLess(row.expires_at, timezone.now() + timedelta(minutes=11))

    def test_received_ack_closes_link_and_keeps_file(self):
        data, row = self._request()
        first = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(first.status_code, 200, _msg(first))
        ack = self.client.post(
            f"/api/backup/reset/{row.pk}/company-backup/received/", {"password_saved": True}, format="json"
        )
        self.assertEqual(ack.status_code, 200, _msg(ack))
        again = self.client.get(f"/api/backup/reset/{row.pk}/company-backup/")
        self.assertEqual(again.status_code, 410, _msg(again))
        row.refresh_from_db()
        self.assertIsNotNone(row.company_backup_downloaded_at)
        self.assertIsNotNone(row.company_backup_received_at)
        # الملف يبقى على القرص: الاستعادة بعد المسح تعتمد عليه.
        self.assertTrue(self._company_path(data["company_backup"]["filename"]).is_file())

    def test_ack_without_download_refused(self):
        _data, row = self._request()
        resp = self.client.post(f"/api/backup/reset/{row.pk}/company-backup/received/")
        self.assertEqual(resp.status_code, 400, _msg(resp))
        row.refresh_from_db()
        self.assertIsNone(row.company_backup_received_at)

    def test_other_admin_cannot_ack(self):
        _data, row = self._request()
        self.client.force_authenticate(user=self.second)
        resp = self.client.post(f"/api/backup/reset/{row.pk}/company-backup/received/")
        self.assertEqual(resp.status_code, 403, _msg(resp))

    def test_ack_unknown_request(self):
        resp = self.client.post("/api/backup/reset/999999/company-backup/received/")
        self.assertEqual(resp.status_code, 404, _msg(resp))


class ResetBackupPresenceTests(TestCase):
    """بند 92 — لا مسح بلا نسخة موجودة وسليمة لحظة المسح."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.addCleanup(shutil.rmtree, backup_dir() / "companies" / f"c{self.company.pk}", True)

    def _request(self):
        data = request_reset(self.user)
        self.addCleanup((backup_dir() / data["backup"]["filename"]).unlink, True)
        row = ResetRequest.objects.filter(user=self.user).order_by("-pk").first()
        return data, row

    def test_confirm_refused_when_request_backup_missing(self):
        data, row = self._request()
        (backup_dir() / row.backup_filename).unlink()
        with self.assertRaises(services.BackupError) as ctx:
            confirm_reset(self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True)
        self.assertIn("لم يُمسح شيء", str(ctx.exception))
        # لا مسح: الشركة وفروعها كما هي، والرمز ما زال غير مستخدم.
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())
        row.refresh_from_db()
        self.assertIsNone(row.used_at)

    def test_confirm_refused_when_backup_size_changed(self):
        data, row = self._request()
        with open(backup_dir() / row.backup_filename, "ab") as handle:
            handle.write(b"tampered")
        with self.assertRaises(services.BackupError):
            confirm_reset(self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True)
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())

    def test_confirm_refused_when_company_copy_missing(self):
        data, row = self._request()
        (backup_dir() / "companies" / f"c{self.company.pk}" / row.company_backup_filename).unlink()
        with self.assertRaises(services.BackupError) as ctx:
            confirm_reset(self.user, data["token"], ADMIN_PASSWORD, self.company.name, company_backup_acknowledged=True)
        self.assertIn("نسخة شركتك", str(ctx.exception))
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())

    def test_prune_keeps_backup_of_pending_reset(self):
        """التقليم بين الطلب والتأكيد لا يمحو النسخة التي يعتمد عليها الطلب."""
        created = []
        base = time.time()
        for offset in range(7):
            name = services.backup_filename_now(prefix=services.AUTO_BACKUP_PREFIX, company=self.company)
            path = backup_dir() / name
            path.write_bytes(b"x")
            os.utime(path, (base - 100 + offset, base - 100 + offset))
            created.append(path)
            self.addCleanup(path.unlink, True)
        oldest, second = created[0], created[1]
        ResetRequest.objects.create(
            user=self.user,
            token_hash=hashlib.sha256(b"pending-reset").hexdigest(),
            company_name=self.company.name,
            company_id=self.company.pk,
            backup_filename=oldest.name,
            backup_size=1,
            backup_created_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        services.prune_auto_backups(company=self.company)
        self.assertTrue(oldest.is_file(), "نسخة طلب تصفير معلّق اتقلمت")
        self.assertFalse(second.is_file(), "التقليم لم يحذف نسخة غير محمية")


class RestoreConfirmFailureTests(TestCase):
    """بند 91 — فشل قبل التبديل لا يحرق الرمز ولا يحذف الملف المحجوز."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.staged = Path(self._tmp.name) / "staged.dump"
        self.staged.write_bytes(b"x" * 64)
        self.user = User.objects.create_superuser(username="restore-fail", password="pass12345", email="r@example.test")
        self.token = "tok-fail-91"
        self.database = "erp_restore_91"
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

    def test_failure_keeps_staged_file_and_reservation(self):
        with mock.patch("backup.services.perform_restore", side_effect=services.BackupError("فشل التبديل")):
            with self.assertRaises(services.BackupError):
                confirm_restore(self.user, self.token, "pass12345", self.database)
        self.assertTrue(self.staged.is_file(), "الملف المحجوز اتمحى بعد فشل قبل التبديل")
        self.req.refresh_from_db()
        self.assertIsNone(self.req.used_at, "الرمز اتحرق بعد فشل قبل التبديل")

    def test_retry_after_failure_succeeds(self):
        with mock.patch("backup.services.perform_restore", side_effect=services.BackupError("فشل التبديل")):
            with self.assertRaises(services.BackupError):
                confirm_restore(self.user, self.token, "pass12345", self.database)
        result = {"database": self.database, "previous_database": "erp_prev"}
        with mock.patch("backup.services.perform_restore", return_value=dict(result)):
            summary = confirm_restore(self.user, self.token, "pass12345", self.database)
        self.assertEqual(summary["database"], self.database)
        self.assertFalse(self.staged.exists(), "الملف المحجوز لم يُحذف بعد نجاح الاستعادة")


class RestoreStagingPruneTests(TestCase):
    """تنظيف مجلدات الاستعادة لا يمحو ملفًا ينتظره طلب معلّق."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username="restore-prune", password="pass12345", email="p@example.test"
        )

    def test_pending_request_file_survives_prune(self):
        old = time.time() - 3600
        pending_dir = Path(tempfile.mkdtemp(prefix=services.RESTORE_STAGING_PREFIX))
        self.addCleanup(shutil.rmtree, pending_dir, True)
        staged = pending_dir / "upload.dump"
        staged.write_bytes(b"x")
        os.utime(pending_dir, (old, old))
        orphan_dir = Path(tempfile.mkdtemp(prefix=services.RESTORE_STAGING_PREFIX))
        self.addCleanup(shutil.rmtree, orphan_dir, True)
        os.utime(orphan_dir, (old, old))
        RestoreRequest.objects.create(
            user=self.user,
            token_hash=services._hash_token("tok-staging-prune"),
            filename="upload.dump",
            staged_path=str(staged),
            size_bytes=1,
            sha256=hashlib.sha256(b"x").hexdigest(),
            database_name="erp_staging_prune",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        services.prune_stale_restore_staging()
        self.assertTrue(pending_dir.exists(), "مجلد استعادة ينتظره طلب معلّق اتمحى")
        self.assertFalse(orphan_dir.exists(), "مجلد استعادة يتيم لم يُنظف")
