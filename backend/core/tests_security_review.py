"""اختبارات انحدار لمراجعة الأمان الخارجية — البند SEC-05.

(أ) رموز DRF كانت بلا عمر: من سرق رمزًا بقي داخلا إلى الأبد. العمر الآن
    AUTH_TOKEN_TTL_DAYS (افتراضيًا 30 يومًا) ويُفرض في طبقة المصادقة،
    والدخول بعد الانتهاء يُصدر رمزًا جديدًا (لا يعيد المنتهي).
(ب) إعدادات النقل الآمن (كوكيز Secure + HSTS + تحويل HTTPS) تُضبط في
    مسار الإنتاج فقط: لا مع DEBUG=true ولا أثناء الاختبارات.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from retail.tests import make_company

BACKEND_DIR = str(Path(settings.BASE_DIR))

SECURE_SETTINGS_SCRIPT = """
import importlib, json, os, sys

base = sys.argv[1]
sys.path.insert(0, base)
mod = importlib.import_module("erp_v3.settings")

NAMES = ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_HSTS_SECONDS", "SECURE_SSL_REDIRECT")


def snapshot():
    return {name: getattr(mod, name, None) for name in NAMES}


def reload_clean():
    for name in NAMES:
        if hasattr(mod, name):
            delattr(mod, name)
    importlib.reload(mod)
    return snapshot()


result = {}
os.environ["DEBUG"] = "true"
result["debug_true"] = reload_clean()

os.environ["DEBUG"] = "false"
os.environ["TRUST_PROXY"] = "true"
result["prod_behind_proxy"] = reload_clean()

os.environ.pop("TRUST_PROXY")
result["prod_no_proxy"] = reload_clean()

os.environ["DEBUG"] = "true"
result["debug_true_again"] = reload_clean()

print(json.dumps(result))
"""


class TokenExpiryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.token = Token.objects.create(user=cls.user)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.token.refresh_from_db()

    def _auth(self, key):
        return {"HTTP_AUTHORIZATION": f"Token {key}"}

    def _age(self, token, days):
        Token.objects.filter(pk=token.pk).update(created=timezone.now() - timedelta(days=days))
        token.refresh_from_db()
        return token

    def test_fresh_token_authenticates(self):
        response = self.client.get("/api/auth/me/", **self._auth(self.token.key))
        self.assertEqual(response.status_code, 200, response.content)

    def test_token_just_inside_ttl_authenticates(self):
        self._age(self.token, 29)
        response = self.client.get("/api/auth/me/", **self._auth(self.token.key))
        self.assertEqual(response.status_code, 200, response.content)

    def test_expired_token_rejected(self):
        self._age(self.token, 31)
        response = self.client.get("/api/auth/me/", **self._auth(self.token.key))
        self.assertEqual(response.status_code, 401, response.content)
        self.assertIn("انتهت صلاحية الجلسة", response.json()["detail"])
        # الصف يبقى خامدًا (لا حذف داخل المصادقة — DRF يتراجع عن المعاملة)
        # وكل استخدام له مرفوض.
        self.assertEqual(self.client.get("/api/auth/me/", **self._auth(self.token.key)).status_code, 401)

    @override_settings(AUTH_TOKEN_TTL_DAYS=7)
    def test_ttl_is_configurable(self):
        self._age(self.token, 8)
        response = self.client.get("/api/auth/me/", **self._auth(self.token.key))
        self.assertEqual(response.status_code, 401, response.content)

    @override_settings(AUTH_TOKEN_TTL_DAYS=0)
    def test_zero_ttl_disables_expiry(self):
        self._age(self.token, 400)
        response = self.client.get("/api/auth/me/", **self._auth(self.token.key))
        self.assertEqual(response.status_code, 200, response.content)

    def test_login_after_expiry_issues_new_token(self):
        old_key = self.token.key
        self._age(self.token, 31)
        response = self.client.post(
            "/api/auth/login/", {"username": self.user.username, "password": "pass1234"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        new_key = response.json()["token"]
        self.assertNotEqual(new_key, old_key)
        # الرمز المنتهي استُبدل عند الدخول لا بقي إلى جانبه.
        self.assertFalse(Token.objects.filter(key=old_key).exists())
        # الرمز الجديد يعمل، والقديم ميت.
        self.assertEqual(self.client.get("/api/auth/me/", **self._auth(new_key)).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me/", **self._auth(old_key)).status_code, 401)

    def test_login_response_shape_unchanged(self):
        response = self.client.post(
            "/api/auth/login/", {"username": self.user.username, "password": "pass1234"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json().keys()), {"token", "user"})


class SecureTransportSettingsTests(TestCase):
    def test_test_suite_is_not_affected(self):
        """الاختبارات نفسها لا تُكسر: لا كوكيز Secure ولا تحويل HTTPS فيها."""
        self.assertFalse(settings.SESSION_COOKIE_SECURE)
        self.assertFalse(settings.CSRF_COOKIE_SECURE)
        self.assertFalse(settings.SECURE_SSL_REDIRECT)
        self.assertEqual(getattr(settings, "SECURE_HSTS_SECONDS", 0), 0)

    def test_flags_follow_debug_and_proxy(self):
        """الإعدادات الحقيقية للوحدة: تُقرأ بإعادة تحميلها في عملية منفصلة."""
        env = dict(os.environ)
        # التست بيثبت سلوك الإعدادات الافتراضية، فبيثبّت البيئة بدل ما يرثها
        # من الـrunner: بدون DJANGO_SETTINGS_MODULE تموت العملية المنفصلة،
        # وDJANGO_TESTING أو اسم قاعدة يبدأ بـtest_ يخليها تحسب نفسها
        # «اختبار» فتتخطّى بلوك الإنتاج كله، وSECURE_HSTS_SECONDS أو
        # SECURE_COOKIES أو ERP_DOCKER_LAN بتغيّر الناتج أو توقف التحميل.
        env["DJANGO_SETTINGS_MODULE"] = "erp_v3.settings"
        for _name in ("DJANGO_TESTING", "SECURE_HSTS_SECONDS", "SECURE_COOKIES", "ERP_DOCKER_LAN"):
            env.pop(_name, None)
        env.pop("SECURE_SSL_REDIRECT", None)
        env["SECRET_KEY"] = "x" * 60
        env["ALLOWED_HOSTS"] = "erp.example.com"
        env["CORS_ALLOWED_ORIGINS"] = "https://erp.example.com"
        # إعدادات الإنتاج تفرض FIELD_ENCRYPTION_KEY (حارس settings) — يُمرَّر
        # كما يمرّره .env الحقيقي، وإلا وقف التحميل قبل فحص الكوكيز.
        env["FIELD_ENCRYPTION_KEY"] = "secure-transport-test-key-not-a-real-fernet-key"
        # ملف مفتاح الحقول في مجلد مؤقت: المسار الافتراضي backups/ داخل الريبو،
        # فكانت العملية المنفصلة تقرأ ملفًا كتبته تستات أخرى (أو تكتب فيه)
        # فتصير النتيجة تابعة لترتيب التشغيل وتلوّث شجرة المشروع.
        key_dir = tempfile.mkdtemp(prefix="secure-settings-key-")
        self.addCleanup(shutil.rmtree, key_dir, ignore_errors=True)
        env["FIELD_ENCRYPTION_KEY_FILE"] = str(Path(key_dir) / "field_encryption.key")
        env.setdefault("DATABASE_URL", "postgres://postgres:@/erp_v3?host=/tmp/pgdata2")
        completed = subprocess.run(
            [sys.executable, "-c", SECURE_SETTINGS_SCRIPT, BACKEND_DIR],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = json.loads(completed.stdout.strip().splitlines()[-1])

        debug = data["debug_true"]
        self.assertFalse(debug["SESSION_COOKIE_SECURE"])
        self.assertFalse(debug["CSRF_COOKIE_SECURE"])
        self.assertFalse(debug["SECURE_SSL_REDIRECT"])
        self.assertIsNone(debug["SECURE_HSTS_SECONDS"])

        prod = data["prod_behind_proxy"]
        self.assertTrue(prod["SESSION_COOKIE_SECURE"])
        self.assertTrue(prod["CSRF_COOKIE_SECURE"])
        self.assertTrue(prod["SECURE_SSL_REDIRECT"])
        self.assertEqual(prod["SECURE_HSTS_SECONDS"], 365 * 24 * 60 * 60)

        # بلا TRUST_PROXY لا تحويل HTTPS (وإلا دار الطلب في حلقة على HTTP).
        no_proxy = data["prod_no_proxy"]
        self.assertTrue(no_proxy["SESSION_COOKIE_SECURE"])
        self.assertFalse(no_proxy["SECURE_SSL_REDIRECT"])

        self.assertFalse(data["debug_true_again"]["SESSION_COOKIE_SECURE"])
        self.assertFalse(data["debug_true_again"]["SECURE_SSL_REDIRECT"])
