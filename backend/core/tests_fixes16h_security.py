"""اختبارات fixes16h: صلاحيات رفض افتراضي، CORS، إعداد أولي، نسيان كلمة المرور."""

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from core.models import Company, User


def _setup_payload(username="admin", company="شركة"):
    return {
        "company": {"name": company, "currency_code": "EGP"},
        "admin": {"username": username, "password": "Pass-1234-x"},
        "activities": [],
    }


class ModulePermissionDenyByDefaultTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="norole", password="Pass-1234-x")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_allowlisted_me_and_available_modules(self):
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        self.assertEqual(self.client.get("/api/modules/available/").status_code, 200)

    def test_unmapped_view_denied_by_default(self):
        from rest_framework.test import APIRequestFactory
        from rest_framework.views import APIView

        from permissions.permissions import ModulePermission

        request = APIRequestFactory().get("/api/anything/")
        request.user = self.user
        # View بلا permission_map/required_permission يُرفض افتراضيًا
        self.assertFalse(ModulePermission().has_permission(request, APIView()))
        exempt = APIView()
        exempt.module_permission_exempt = True
        self.assertTrue(ModulePermission().has_permission(request, exempt))

    def test_unmapped_action_denied(self):
        # إجراء غير مربوط في ViewSet يُرفض افتراضيًا (رفض لا سماح).
        # ملاحظة: destroy في AssetCountViewSet صار مربوطًا بـassets:delete،
        # فلم يبق صالحًا كدليل على «إجراء غير مربوط»؛ والمسار التفصيلي منذ
        # م١٠ يرد 404 لرقم غير موجود، و404 لا يثبت رفض الصلاحية.
        from rest_framework import viewsets
        from rest_framework.test import APIRequestFactory

        from permissions.permissions import ModulePermission

        class _ViewSetWithoutMap(viewsets.ViewSet):
            pass

        view = _ViewSetWithoutMap()
        view.action = "destroy"
        request = APIRequestFactory().delete("/api/anything/1/")
        request.user = self.user
        self.assertFalse(ModulePermission().has_permission(request, view))

        # وعلى مستوى الـHTTP: الحذف على المورد لا ينجح (لا 2xx).
        resp = self.client.delete("/api/assets/counts/1/")
        self.assertGreaterEqual(resp.status_code, 400, resp.content)


class CorsSettingsTests(TestCase):
    def _import_settings(self, **env):
        base = {
            **os.environ,
            "DATABASE_URL": "postgres://erp:erp@localhost:5432/erp_v3",
            "SECRET_KEY": "x" * 50,
            "ALLOWED_HOSTS": "example.com",
            # مفتاح الحقول إلزامي في الإنتاج (حارس settings) — الاختبار يقرأ
            # إعدادات الإنتاج، فيمرّره كما يمرّره .env الحقيقي.
            "FIELD_ENCRYPTION_KEY": "cors-settings-test-key-not-a-real-fernet-key",
        }
        # ملف مفتاح معزول بنفس مفتاح البيئة: بدون عزل يُقرأ ملف المفتاح
        # الحقيقي للمشروع، واختلافه عن مفتاح الاختبار يوقف التشغيل في الإنتاج
        # (وهذا هو السلوك الصحيح الذي نختبره في مكان آخر).
        key_file = Path(tempfile.mkdtemp(prefix="cors-key-")) / "field_encryption.key"
        key_file.write_text(base["FIELD_ENCRYPTION_KEY"] + "\n", encoding="utf-8")
        base["FIELD_ENCRYPTION_KEY_FILE"] = str(key_file)
        base.pop("CORS_ALLOWED_ORIGINS", None)
        base.update(env)
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import erp_v3.settings as s;"
                "print(getattr(s,'CORS_ALLOW_ALL_ORIGINS',False), getattr(s,'CORS_ALLOWED_ORIGINS',[]))",
            ],
            cwd=os.path.join(os.path.dirname(__file__), ".."),
            env=base,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_production_requires_explicit_origins(self):
        result = self._import_settings(DEBUG="false")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CORS_ALLOWED_ORIGINS", result.stderr)

    def test_production_star_refused_and_explicit_ok(self):
        self.assertNotEqual(self._import_settings(DEBUG="false", CORS_ALLOWED_ORIGINS="*").returncode, 0)
        ok = self._import_settings(DEBUG="false", CORS_ALLOWED_ORIGINS="https://erp.example.com")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("False ['https://erp.example.com']", ok.stdout)

    def test_debug_allow_all(self):
        result = self._import_settings(DEBUG="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("True", result.stdout)


class SetupConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_setup_creates_one_company(self):
        cache.clear()
        barrier = threading.Barrier(2)
        results = []

        def attempt(username):
            try:
                client = APIClient()
                barrier.wait(timeout=10)
                resp = client.post(
                    "/api/setup/",
                    _setup_payload(username=username, company=f"شركة {username}"),
                    format="json",
                    REMOTE_ADDR="10.9.9.9",
                )
                results.append(resp.status_code)
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt, args=(f"admin{i}",)) for i in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(results), [201, 403], results)
        self.assertEqual(Company.objects.count(), 1)


class SetupRateLimitTests(TestCase):
    def test_setup_rate_limited_per_ip(self):
        cache.clear()
        client = APIClient()
        codes = [
            client.post(
                "/api/setup/",
                {"company": {"name": ""}, "admin": {}, "activities": []},
                format="json",
                REMOTE_ADDR="10.8.8.8",
            ).status_code
            for _ in range(11)
        ]
        self.assertEqual(codes[:10], [400] * 10)
        self.assertEqual(codes[10], 429)


class ForgotPasswordIpAndMailTests(TestCase):
    def setUp(self):
        cache.clear()
        from retail.tests import make_company

        _, _, self.user = make_company()
        self.user.email = "admin@example.com"
        self.user.save(update_fields=["email"])

    def _forgot(self, remote, forwarded=None):
        extra = {"REMOTE_ADDR": remote}
        if forwarded:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return APIClient().post("/api/auth/forgot-password/", {"identifier": "admin"}, format="json", **extra)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_untrusted_forwarded_for_ignored_in_limit(self):
        # تزوير XFF متغير من عميل مباشر لا يهرب من حد المعرّف+IP
        for i in range(6):
            resp = self._forgot("10.1.1.1", forwarded=f"1.2.3.{i}")
            self.assertEqual(resp.status_code, 200)
        from django.core import mail

        self.assertEqual(len(mail.outbox), 5)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        TRUSTED_PROXY_IPS=["10.0.0.0/8"],
    )
    def test_trusted_proxy_forwarded_for_is_client_ip(self):
        for i in range(6):
            self._forgot("10.1.1.1", forwarded=f"1.2.3.{i}")
        from django.core import mail

        # كل عميل حقيقي مختلف خلف البروكسي الموثوق له حده المستقل
        self.assertEqual(len(mail.outbox), 6)

    def test_mail_failure_logged_not_swallowed(self):
        with (
            mock.patch("notifications.services.send_notification_email", return_value=False) as send,
            self.assertLogs("core.views", level="ERROR") as logs,
        ):
            resp = self._forgot("10.2.2.2")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(send.called)
        self.assertTrue(any("فشل إرسال بريد" in line for line in logs.output))


class FieldEncryptionKeyTests(TestCase):
    """مفتاح الحقول: التطابق يعمل، والاختلاف في الإنتاج يوقف التشغيل."""

    KEY = "ZmllbGQtZW5jcnlwdGlvbi10ZXN0LWtleS0wMDAwMDAwMDAwMDAwMDA="
    OTHER = "b3RoZXItZmllbGQtZW5jcnlwdGlvbi10ZXN0LWtleS0wMDAwMDAwMDAwMDAwMA=="

    def _key_file(self, content):
        directory = Path(tempfile.mkdtemp(prefix="field-key-"))
        path = directory / "field_encryption.key"
        path.write_text(content + "\n", encoding="utf-8")
        return path

    def test_matching_env_and_file_keys_work(self):
        from core.encryption_key import resolve_field_encryption_key

        path = self._key_file(self.KEY)
        key, origin = resolve_field_encryption_key(self.KEY, path=path)
        self.assertEqual(key, self.KEY)
        self.assertEqual(origin, "env")
        self.assertEqual(path.read_text(encoding="utf-8").strip(), self.KEY)

    def test_mismatched_keys_stop_production(self):
        from django.core.exceptions import ImproperlyConfigured

        from core.encryption_key import resolve_field_encryption_key

        path = self._key_file(self.OTHER)
        with override_settings(DEBUG=False):
            with self.assertRaises(ImproperlyConfigured) as caught:
                resolve_field_encryption_key(self.KEY, path=path)
        message = str(caught.exception)
        self.assertIn("FIELD_ENCRYPTION_KEY", message)
        self.assertIn(str(path), message)
        self.assertEqual(path.read_text(encoding="utf-8").strip(), self.OTHER)

    def test_mismatch_in_development_uses_env_key(self):
        from core.encryption_key import resolve_field_encryption_key

        path = self._key_file(self.OTHER)
        with override_settings(DEBUG=True):
            key, origin = resolve_field_encryption_key(self.KEY, path=path)
        self.assertEqual((key, origin), (self.KEY, "env"))
