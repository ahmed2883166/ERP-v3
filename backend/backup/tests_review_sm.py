"""اختبارات مراجعة خارجية — SM-03: الاستعادة بلا تأكيد.

الثغرة: BackupRestoreView كان يقبل أي ملف نسخة من أي حامل backup:manage
ثم perform_restore يستبدل قاعدة البيانات كلها (كل الشركات) بلا كلمة سر
ولا رمز تأكيد — بخلاف مسار التصفير الذي يشترط رمزًا وكلمة سر وكتابة اسم
الشركة.

الآن: الاستعادة على خطوتين — رفع الملف يعيد رمزًا لمرة واحدة بلا أي
تبديل، والتأكيد يشترط الرمز + كلمة سر مشرف عام (superuser، لأن العملية
تتجاوز شركة واحدة) + كتابة اسم قاعدة البيانات حرفيًا + تطابق بصمة الملف
المحجوز، وسجل التدقيق يُكتب قبل التبديل.
"""

import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from backup.models import RestoreRequest
from backup.services import (
    RESTORE_STAGING_PREFIX,
    RESTORE_SUPERUSER_REQUIRED,
    RESTORE_TOKEN_TTL_MINUTES,
    BackupError,
    RestoreNotAllowed,
    confirm_restore,
    request_restore,
)
from core.models import User
from permissions.services import seed_default_roles
from retail.tests import make_company

ADMIN_PASSWORD = "ResetPass123"
SUPER_PASSWORD = "SuperPass123"


def _upload(name="erp-v3-backup-20261209_120000.dump", content=b"PGDMP-fake-backup"):
    return SimpleUploadedFile(name, content)


class RestoreConfirmationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        seed_default_roles(self.company)
        self.superuser = User.objects.create_superuser(username="root-restore", password=SUPER_PASSWORD)
        self.client = APIClient()

    def _as(self, user):
        self.client.force_authenticate(user=user)

    def _latest_request(self):
        return RestoreRequest.objects.order_by("-id").first()

    def _cleanup_staged(self):
        req = self._latest_request()
        if req is not None:
            shutil.rmtree(Path(req.staged_path).parent, ignore_errors=True)

    def _request(self, user=None, upload=None):
        """خطوة الرفع مع تجاوز فحص صيغة الملف (pg_restore -l) — التدفق هو موضوع الاختبار."""
        self.addCleanup(self._cleanup_staged)
        with patch("backup.services.validate_backup", return_value=(True, "")):
            return request_restore(user or self.superuser, upload or _upload())

    @staticmethod
    def _restored():
        return {
            "database": "erp_v3",
            "previous_database": "erp_v3_prev_test",
            "restored_from": "erp-v3-backup-20261209_120000.dump",
            "encrypted": True,
            "legacy_unencrypted": False,
        }

    # -- مدير الشركة لا يكفي: الاستعادة تتجاوز شركته -----------------------

    def test_company_admin_is_refused_at_request_step(self):
        self._as(self.user)
        resp = self.client.post("/api/backup/restore/", {"file": _upload()}, format="multipart")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(resp.data["detail"], RESTORE_SUPERUSER_REQUIRED)
        self.assertFalse(RestoreRequest.objects.exists(), "لا طلب استعادة لغير المشرف العام")

    def test_company_admin_is_refused_at_confirm_step(self):
        self._as(self.user)
        resp = self.client.post(
            "/api/backup/restore/confirm/",
            {"token": "x", "password": ADMIN_PASSWORD, "confirmation": "erp_v3"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        with self.assertRaises(RestoreNotAllowed):
            confirm_restore(self.user, token="x", password=ADMIN_PASSWORD, confirmation="erp_v3")

    # -- الخطوة 1: رفع الملف بلا أي تبديل ----------------------------------

    def test_request_step_rejects_non_backup_file(self):
        before = set(Path(tempfile.gettempdir()).glob(f"{RESTORE_STAGING_PREFIX}*"))
        self._as(self.superuser)
        resp = self.client.post("/api/backup/restore/", {"file": _upload(content=b"not a dump")}, format="multipart")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(RestoreRequest.objects.exists())
        # لا يبقى ملف محجوز بعد رفض الملف.
        after = set(Path(tempfile.gettempdir()).glob(f"{RESTORE_STAGING_PREFIX}*"))
        self.assertEqual(after, before)

    def test_request_step_stages_file_privately_and_issues_token(self):
        self._as(self.superuser)
        content = b"PGDMP-fake-backup"
        with (
            patch("backup.views.is_test_database", return_value=False),
            patch("backup.services.validate_backup", return_value=(True, "")),
        ):
            resp = self.client.post(
                "/api/backup/restore/",
                {"file": _upload(content=content)},
                format="multipart",
            )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.addCleanup(self._cleanup_staged)
        self.assertTrue(resp.data["token"])
        self.assertEqual(resp.data["size"], len(content))
        self.assertEqual(resp.data["confirmation"], resp.data["database"])
        req = self._latest_request()
        staged = Path(req.staged_path)
        # الملف داخل مجلد خاص (0700) وملف 0600 — لا اسم متوقع في مجلد النظام.
        self.assertTrue(staged.parent.name.startswith(RESTORE_STAGING_PREFIX))
        self.assertEqual(os.stat(staged.parent).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(staged).st_mode & 0o777, 0o600)
        self.assertEqual(staged.read_bytes(), content)
        # الرمز نفسه لا يُخزَّن — تجزئته فقط.
        self.assertNotEqual(req.token_hash, resp.data["token"])
        self.assertEqual(len(req.token_hash), 64)
        self.assertEqual(req.database_name, resp.data["database"])

    # -- الخطوة 2: التأكيد --------------------------------------------------

    def test_confirm_requires_token_password_and_typed_database_name(self):
        data = self._request()
        database = data["database"]
        with self.assertRaises(BackupError) as wrong_token:
            confirm_restore(self.superuser, token="bad-token", password=SUPER_PASSWORD, confirmation=database)
        self.assertIn("رمز الاستعادة غير صحيح", str(wrong_token.exception))
        with self.assertRaises(BackupError) as wrong_password:
            confirm_restore(self.superuser, token=data["token"], password="wrong-pass", confirmation=database)
        self.assertIn("كلمة سر المشرف العام غير صحيحة", str(wrong_password.exception))
        with self.assertRaises(BackupError) as wrong_name:
            confirm_restore(self.superuser, token=data["token"], password=SUPER_PASSWORD, confirmation="شركة")
        self.assertIn("اكتب اسم قاعدة البيانات", str(wrong_name.exception))
        # الرمز ما زال صالحًا بعد المحاولات الفاشلة.
        self.assertIsNone(self._latest_request().used_at)

    def test_confirm_refuses_expired_token(self):
        data = self._request()
        RestoreRequest.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(BackupError) as expired:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("انتهت صلاحية رمز الاستعادة", str(expired.exception))

    def test_confirm_consumes_token_once(self):
        data = self._request()
        with patch("backup.services.perform_restore", return_value=self._restored()):
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        with self.assertRaises(BackupError) as reused:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("مستخدم من قبل", str(reused.exception))

    def test_confirm_refuses_file_changed_after_upload(self):
        data = self._request()
        staged = Path(self._latest_request().staged_path)
        staged.write_bytes(b"PGDMP-other-content")
        with self.assertRaises(BackupError) as changed:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("تغيّر بعد الرفع", str(changed.exception))

    def test_confirm_writes_audit_before_swap_and_cleans_staging(self):
        data = self._request()
        staged = Path(self._latest_request().staged_path)
        seen = {}

        def fake_restore(path):
            # لحظة التبديل: سجل «قبل التبديل» موجود بالفعل، والملف المحجوز موجود.
            seen["audit_before_swap"] = AuditLog.objects.filter(action="restore", details__stage="before-swap").exists()
            seen["staged_exists"] = Path(path).exists()
            return self._restored()

        with patch("backup.services.perform_restore", side_effect=fake_restore):
            result = confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertTrue(seen["audit_before_swap"], "سجل التدقيق يُكتب قبل التبديل")
        self.assertTrue(seen["staged_exists"])
        self.assertEqual(result["database"], "erp_v3")
        self.assertFalse(staged.exists(), "الملف المحجوز يُحذف بعد الاستعادة")
        self.assertTrue(self._latest_request().used_at)
        self.assertTrue(AuditLog.objects.filter(action="restore", details__stage="completed").exists())

    def test_confirm_endpoint_runs_full_flow_for_superuser(self):
        data = self._request()
        self._as(self.superuser)
        with (
            patch("backup.views.is_test_database", return_value=False),
            patch("backup.services.perform_restore", return_value=self._restored()),
        ):
            resp = self.client.post(
                "/api/backup/restore/confirm/",
                {"token": data["token"], "password": SUPER_PASSWORD, "confirmation": data["database"]},
                format="json",
            )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["previous_database"], "erp_v3_prev_test")
        self.assertFalse(resp.data["legacy_unencrypted"])

    def test_token_ttl_is_ten_minutes(self):
        data = self._request()
        req = self._latest_request()
        self.assertEqual(RESTORE_TOKEN_TTL_MINUTES, 10)
        remaining = (req.expires_at - timezone.now()).total_seconds()
        self.assertLessEqual(remaining, 10 * 60)
        self.assertGreater(remaining, 9 * 60)
        self.assertTrue(data["expires_at"])
