"""الوجهة الخارجية للنسخ الاحتياطي (تدقيق ٢٥/١٢/٢٠٢٦ — الفجوة الأولى).

ما يُثبته هذا الملف:
  - الرفع الناجح: الملف المشفّر وبصمته يُرفعان، ثم يُنزَّل المرفوع ويُطابق
    بصمته مع الأصل (التحقق بعد الرفع، لا مجرد «تم الرفع»).
  - الرفع الفاشل لا يفشل النسخة المحلية ولا يمسّها، ويُسجَّل خطأ ظاهر.
  - بصمة غير مطابقة بعد الرفع = فشل، لا نجاح صامت.
  - الاحتفاظ البعيد يحترم keep_n (ولا يقل عن نسخة واحدة).
  - منع رفع أي ملف غير مشفّر أو أي ملف مفتاح.
  - التعطيل الافتراضي: بلا إعداد لا يحدث أي اتصال.
"""

import base64
import datetime
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from backup import crypto, remote, services
from core.models import Company, Currency

KEY = base64.urlsafe_b64encode(b"r" * 32).decode()


class FakeTarget(remote.RemoteTarget):
    """وجهة في الذاكرة — تختبر منطق الرفع/التحقق/التقليم بلا شبكة."""

    name = "fake"

    def __init__(self, objects=None, *, fail_upload=False, corrupt_download=False):
        self.objects = dict(objects or {})
        self.modified = {}
        self.fail_upload = fail_upload
        self.corrupt_download = corrupt_download
        self.uploaded = []
        self.deleted = []

    def upload(self, local_path, remote_name):
        if self.fail_upload:
            raise remote.RemoteError("الشبكة مقطوعة")
        self.objects[remote_name] = Path(local_path).read_bytes()
        self.modified[remote_name] = datetime.datetime.now(datetime.timezone.utc)
        self.uploaded.append(remote_name)

    def download(self, remote_name, dest):
        data = self.objects[remote_name]
        if self.corrupt_download:
            data = data[:-1] + bytes([data[-1] ^ 0xFF])
        Path(dest).write_bytes(data)

    def list_objects(self, prefix=""):
        return [
            remote.RemoteObject(
                name=name,
                size=len(data),
                modified=self.modified.get(name) or datetime.datetime.now(datetime.timezone.utc),
            )
            for name, data in self.objects.items()
            if not prefix or name.startswith(prefix)
        ]

    def delete(self, remote_name):
        self.objects.pop(remote_name, None)
        self.deleted.append(remote_name)


class RemoteBackupTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.backup_dir = self.root / "backups"
        self.backup_dir.mkdir()
        self.override = override_settings(
            BACKUP_ENCRYPTION_KEY=KEY,
            BACKUP_ENCRYPTION_KEY_PREVIOUS="",
            BACKUP_DIR=str(self.backup_dir),
            BASE_DIR=str(self.root),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        currency = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري", "symbol": "ج.م"})[0]
        self.company = Company.objects.create(name="شركة الرفع", currency=currency)
        self.settings_obj = services.get_backup_settings(self.company)
        self.settings_obj.remote_enabled = True
        self.settings_obj.remote_backend = remote.BACKEND_S3
        self.settings_obj.remote_config = {
            "endpoint_url": "https://s3.example.test",
            "bucket": "erp",
            "access_key": "AK",
            "secret_key": "SK",
        }
        self.settings_obj.save()

    # -- أدوات --
    def _encrypted_backup(self, name="erp-v3-auto-backup-c1-20261225_010000.dump"):
        plain = self.root / "plain.bin"
        plain.write_bytes(b"PGDMP" + b"x" * 500)
        path = self.backup_dir / name
        crypto.encrypt_file(plain, path)
        services.write_backup_checksum(path)
        return path

    def _upload(self, path, keep=7):
        return remote.upload_backup(self.company, path, prefix="erp-v3-auto-backup-", keep=keep)

    # -- الاختبارات --
    def test_upload_success_uploads_checksum_and_verifies(self):
        path = self._encrypted_backup()
        target = FakeTarget()
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(path)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["verified"])
        self.assertIn(path.name, target.objects)
        self.assertIn(path.name + ".sha256", target.objects)
        # البصمة المرفوعة هي بصمة الملف المحلي نفسه.
        self.assertEqual(target.objects[path.name + ".sha256"].decode().splitlines()[0], services._sha256_file(path))
        self.assertEqual(self.settings_obj.__class__.objects.get(pk=self.settings_obj.pk).last_remote_status, "OK")

    def test_refuses_unencrypted_file(self):
        path = self.backup_dir / "erp-v3-auto-backup-c1-20261225_010000.dump"
        path.write_bytes(b"PGDMP not encrypted")
        target = FakeTarget()
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(path)
        self.assertFalse(result["ok"])
        self.assertIn("غير مشفّر", result["error"])
        self.assertEqual(target.objects, {})
        self.assertTrue(path.is_file())

    def test_refuses_key_file_even_if_encrypted(self):
        plain = self.root / "plain.bin"
        plain.write_bytes(b"key material")
        path = self.backup_dir / "backup_encryption.key"
        crypto.encrypt_file(plain, path)
        target = FakeTarget()
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(path)
        self.assertFalse(result["ok"])
        self.assertIn("مفتاح", result["error"])
        self.assertEqual(target.objects, {})

    def test_upload_failure_does_not_touch_local_backup(self):
        path = self._encrypted_backup()
        before = path.read_bytes()
        target = FakeTarget(fail_upload=True)
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(path)
        self.assertFalse(result["ok"])
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(Path(str(path) + ".sha256").is_file())
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.last_remote_status, "FAILED")
        self.assertIn("الشبكة مقطوعة", self.settings_obj.last_remote_error)

    def test_checksum_mismatch_after_upload_fails(self):
        path = self._encrypted_backup()
        target = FakeTarget(corrupt_download=True)
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(path)
        self.assertFalse(result["ok"])
        self.assertFalse(result["verified"])
        self.assertIn("بصمة", result["error"])
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.last_remote_status, "FAILED")

    def test_remote_retention_keeps_keep_n(self):
        objects = {}
        target = FakeTarget()
        for index in range(4):
            name = f"erp-v3-auto-backup-c{self.company.pk}-2026122{index}_010000-abc{index}.dump"
            objects[name] = b"old"
            target.objects[name] = b"old"
            target.modified[name] = datetime.datetime(2026, 12, 20 + index, tzinfo=datetime.timezone.utc)
            target.objects[name + ".sha256"] = b"hash"
        new_path = self._encrypted_backup(f"erp-v3-auto-backup-c{self.company.pk}-20261225_010000-new0.dump")
        with patch.object(remote, "build_target", return_value=target):
            result = self._upload(new_path, keep=2)
        self.assertTrue(result["ok"], result)
        remaining = sorted(name for name in target.objects if name.endswith(".dump"))
        self.assertEqual(len(remaining), 2)
        self.assertIn(new_path.name, remaining)
        # البصمة تُحذف مع نسختها فقط.
        for deleted in target.deleted:
            if deleted.endswith(".dump"):
                self.assertNotIn(deleted + ".sha256", target.objects)

    def test_disabled_by_default_makes_no_attempt(self):
        self.settings_obj.remote_enabled = False
        self.settings_obj.save()
        path = self._encrypted_backup()
        with patch.object(remote, "build_target") as build:
            result = self._upload(path)
        self.assertFalse(result["configured"])
        build.assert_not_called()

    def test_auto_backup_records_remote_failure_without_failing(self):
        """فشل الوجهة الخارجية لا يفشل النسخة المحلية في مسار النسخة التلقائية."""
        path = self._encrypted_backup()
        target = FakeTarget(fail_upload=True)
        with patch.object(remote, "build_target", return_value=target):
            result = services.remote_upload(self.company, path, prefix="erp-v3-auto-backup-", keep=5)
        self.assertFalse(result["ok"])
        self.assertTrue(path.is_file())

    def test_backend_config_validation_reports_missing_fields(self):
        with self.assertRaises(remote.RemoteError):
            remote.validate_config(remote.BACKEND_S3, {"bucket": "erp"})
        # إعداد كامل يمر بلا استثناء.
        remote.validate_config(
            remote.BACKEND_S3,
            {
                "endpoint_url": "https://s3.example.test",
                "bucket": "erp",
                "access_key": "AK",
                "secret_key": "SK",
            },
        )

    def test_remote_failed_alert_appears_in_dashboard_alerts(self):
        from alerts.services import collect_alerts
        from retail.tests import make_company

        company, _branch, _user = make_company()
        settings_obj = services.get_backup_settings(company)
        settings_obj.last_remote_status = "FAILED"
        settings_obj.last_remote_error = "رفضت الوجهة الطلب (403)"
        settings_obj.save()
        kinds = {alert["kind"] for alert in collect_alerts(company)["alerts"]}
        self.assertIn("backup_remote_failed", kinds)


class RemoteSettingsApiTests(TestCase):
    """شاشة الإعدادات: الأسرار لا تعود للواجهة، والحفظ يتحقق من الإعداد."""

    def setUp(self):
        from rest_framework.test import APIClient
        from permissions.services import seed_default_roles
        from retail.tests import make_company

        self.company, self.branch, self.user = make_company()
        seed_default_roles(self.company)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_put_remote_keeps_hidden_secret_and_get_masks_it(self):
        response = self.client.put(
            "/api/backup/settings/",
            {
                "remote": {
                    "enabled": True,
                    "backend": "s3",
                    "config": {
                        "endpoint_url": "https://s3.example.test",
                        "bucket": "erp",
                        "access_key": "AK",
                        "secret_key": "SK",
                    },
                }
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["remote"]["enabled"])
        self.assertNotIn("secret_key", response.data["remote"].get("config", {}))
        # حفظ ثانٍ بقيمة مخفية لا يمحو السر المحفوظ.
        self.client.put(
            "/api/backup/settings/",
            {"remote": {"enabled": True, "backend": "s3", "config": {"secret_key": "********"}}},
            format="json",
        )
        settings_obj = services.read_backup_settings(self.company)
        self.assertEqual(settings_obj.remote_config.get("secret_key"), "SK")

    def test_put_remote_rejects_incomplete_config(self):
        response = self.client.put(
            "/api/backup/settings/",
            {"remote": {"enabled": True, "backend": "s3", "config": {"bucket": "erp"}}},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("عنوان الخدمة", response.data["detail"])

    def test_notification_settings_masked_and_test_button(self):
        response = self.client.put(
            "/api/backup/settings/",
            {
                "notify": {
                    "enabled": True,
                    "smtp_enabled": True,
                    "smtp_host": "smtp.example.test",
                    "smtp_port": 587,
                    "smtp_user": "user",
                    "smtp_password": "secret-pass",
                    "smtp_from": "erp@example.test",
                    "to": "owner@example.test",
                }
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["notify"]["smtp_password_set"])
        self.assertNotIn("secret-pass", str(response.data))
        with patch("backup.alerting.send_test", return_value={"ok": True, "channels": "email", "error": ""}):
            test_response = self.client.post("/api/backup/settings/test-notification/", {}, format="json")
        self.assertEqual(test_response.status_code, 200, test_response.data)
