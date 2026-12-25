"""مسار الإعداد `/api/setup/`: الترخيص يُثبَّت بعد نجاح الإنشاء فقط.

القاعدة (قرار أحمد، ١٧ ديسمبر ٢٠٢٦): بيانات العميل لا تُحبس مقابل فلوس، لكن
مفتاحًا لا تكتمل به التهيئة لا يُترك على الجهاز. لذلك المسار:

    parse_key (تحقق) ← فحوص الإدخال ← stage_key (ملف مؤقت) ← إنشاء الشركة
    ← commit_key (آخر خطوة)

ولو فشل الإنشاء: `discard_key`، والملف الرسمي لم يُلمس، فترخيص سليم سابق يبقى.

هذه اختبارات قاعدة بيانات (TestCase) — تُشغَّل على PostgreSQL في CI.
"""

import base64
import datetime
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import entitlements, license_gate
from core.models import Company

URL = "/api/setup/"


def _keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private, public_pem


def _key(private, **overrides):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    claims = {
        "customer": "شركة الاختبار",
        "edition": "client",
        "issued": datetime.date.today().isoformat(),
        "expires": (datetime.date.today() + datetime.timedelta(days=30)).isoformat(),
        "machine": "",
        "activities": ["retail"],
    }
    claims.update(overrides)
    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = base64.b64encode(private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))).decode("ascii")
    return json.dumps({"payload": payload, "signature": signature}, ensure_ascii=False)


def _payload(license_text, **overrides):
    data = {
        "company": {"name": "شركة الإعداد", "currency_code": "EGP", "country": "EG"},
        "admin": {"username": "setupadmin", "password": "Pass-1234-x", "first_name": "مدير"},
        "activities": ["retail"],
        "prevent_self_approval": True,
        "license": license_text,
    }
    data.update(overrides)
    return data


class SetupLicenseStagingTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.json"
        self.private, public_pem = _keypair()
        # المفتاح العام يُقرأ من موضعين: `entitlements` (التحقق من المفتاح
        # المُدخل) و`license_key` (تقييم الملف على القرص). زرع واحد فقط كان
        # يجعل الإعداد ينجح والملف المُثبَّت يُقرأ «توقيع غير صحيح».
        from core import license_key

        patcher = mock.patch.object(entitlements, "PUBLIC_KEY_PEM", public_pem)
        patcher.start()
        key_patcher = mock.patch.object(license_key, "PUBLIC_KEY_PEM", public_pem)
        key_patcher.start()
        self.addCleanup(key_patcher.stop)
        self.addCleanup(patcher.stop)
        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)
        self.client_api = APIClient()

    def _settings(self):
        # TESTING=False حتى يُفرض الترخيص كما في التشغيل الحقيقي؛ والمسار
        # `/api/setup/` مسموح في وضع القراءة فقط، فالوسيط لا يحجبه.
        return override_settings(
            TESTING=False,
            DEBUG=False,
            LICENSE_ENFORCEMENT=True,
            LICENSE_FILE=str(self.license_path),
            LICENSE_MACHINE_ID="",
        )

    def _staged_leftovers(self):
        if not self.license_path.parent.is_dir():
            return []
        return [p.name for p in self.license_path.parent.iterdir() if p.name.startswith(".license-")]

    def test_successful_setup_installs_the_licence(self):
        with self._settings():
            response = self.client_api.post(URL, _payload(_key(self.private)), format="json")
            self.assertEqual(response.status_code, 201, response.content[:400])
            self.assertTrue(Company.objects.exists())
            self.assertTrue(self.license_path.is_file(), "الترخيص لم يُثبَّت بعد نجاح الإعداد")
            self.assertEqual(self._staged_leftovers(), [], "بقي ملف ترخيص مؤقت بعد النجاح")
            # الفحص داخل نفس الإعدادات: خارجه LICENSE_FILE يرجع للمسار
            # الافتراضي، فتُقرأ «حالة» ملف آخر لا الترخيص المُثبَّت للتو.
            status = license_gate.license_status(force=True)
            self.assertTrue(status["ok"], status)

    def test_failed_setup_leaves_no_licence_behind(self):
        with self._settings():
            with mock.patch("core.views.create_company_with_setup", side_effect=RuntimeError("فشل التهيئة")):
                with self.assertRaises(RuntimeError):
                    self.client_api.post(URL, _payload(_key(self.private)), format="json")
        self.assertFalse(self.license_path.exists(), "إعداد فاشل ترك ترخيصًا على الجهاز")
        self.assertEqual(self._staged_leftovers(), [], "إعداد فاشل ترك ملف ترخيص مؤقت")

    def test_failed_setup_keeps_a_previous_valid_licence(self):
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(_key(self.private), encoding="utf-8")
        before = self.license_path.read_bytes()
        with self._settings():
            with mock.patch("core.views.create_company_with_setup", side_effect=RuntimeError("فشل التهيئة")):
                with self.assertRaises(RuntimeError):
                    self.client_api.post(URL, _payload(_key(self.private)), format="json")
        self.assertEqual(self.license_path.read_bytes(), before, "ترخيص سليم سابق تغيّر بعد إعداد فاشل")

    def test_invalid_licence_is_refused_before_any_write(self):
        with self._settings():
            response = self.client_api.post(URL, _payload("ليس ترخيصًا"), format="json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Company.objects.exists())
        self.assertFalse(self.license_path.exists())
        self.assertEqual(self._staged_leftovers(), [])
