"""اختبارات حدود الترخيص: إنشاء شركة بمفتاح موقّع، وحدود الفروع والمستخدمين.

الفحص مستقل عن DEBUG: التفعيل بـLICENSE_ENFORCEMENT وحده، والاختبارات
تُفعّله صراحةً بـoverride_settings (TESTING=True يتخطاه افتراضيًا مثل البوابة).
"""

from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import entitlements
from core.models import Branch, Company, User


def _new_keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )
    return private, public_pem


def _sign(private, claims: dict) -> str:
    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    document = {
        "payload": payload,
        "signature": base64.b64encode(signature).decode("ascii"),
        "format": "admrail-license-v1",
    }
    return json.dumps(document, ensure_ascii=False)


def _claims(**extra) -> dict:
    claims = {"customer": "عميل الاختبار", "edition": "client", "issued": "2026-01-01", "expires": "", "machine": ""}
    claims.update(extra)
    return claims


class LicenseEntitlementTests(TestCase):
    @classmethod
    def setUpClass(cls):
        # item CI: المفتاح والحارس قبل super() — نفس سبب الشارد: setUpTestData
        # يقرأ cls.public_pem، وفشله يترك override_settings مُفعّلًا للشارد كله.
        cls.private, cls.public_pem = _new_keypair()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.license_path = Path(cls._tmp.name) / "license" / "license.json"
        cls._patch = override_settings(
            TESTING=False,
            LICENSE_ENFORCEMENT=True,
            LICENSE_FILE=str(cls.license_path),
        )
        cls._patch.enable()
        cls._pem = entitlements.PUBLIC_KEY_PEM
        entitlements.PUBLIC_KEY_PEM = cls.public_pem
        cls.addClassCleanup(cls._restore_license_env)
        super().setUpClass()

    @classmethod
    def _restore_license_env(cls):
        entitlements.PUBLIC_KEY_PEM = cls._pem
        cls._patch.disable()
        cls._tmp.cleanup()

    def _setup_payload(self, activities=None, **company):
        body = {
            "company": {"name": "شركة الترخيص", "currency_code": "EGP", **(company or {})},
            "admin": {"username": "admin", "password": "Pass-1234-x", "first_name": "أحمد"},
            "activities": activities or ["retail"],
        }
        return body

    # 1) بلا مفتاح: 403 ولا شركة
    def test_setup_without_license_is_refused(self):
        resp = APIClient().post("/api/setup/", self._setup_payload(), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مفتاح الترخيص", resp.data["detail"])
        self.assertFalse(Company.objects.exists())

    # 2) مفتاح معدّل: 403
    def test_tampered_license_is_refused(self):
        key = _sign(self.private, _claims(branches=1))
        document = json.loads(key)
        payload = json.loads(document["payload"])
        payload["branches"] = 99  # تعديل بلا توقيع جديد
        document["payload"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        body = self._setup_payload()
        body["license"] = json.dumps(document, ensure_ascii=False)
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("توقيع", resp.data["detail"])
        self.assertFalse(Company.objects.exists())

    # 3) مفتاح سليم: ينشئ، ويحفظ الملف، ويقيّد الأنشطة
    def test_valid_license_creates_company_and_limits_activities(self):
        key = _sign(self.private, _claims(activities=["retail"], branches=2, users=5))
        body = self._setup_payload(activities=["retail"])
        body["license"] = key
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(Company.objects.filter(name="شركة الترخيص").exists())
        self.assertTrue(self.license_path.is_file())

    def test_activity_outside_license_is_refused(self):
        key = _sign(self.private, _claims(activities=["retail"]))
        body = self._setup_payload(activities=["retail", "restaurant"])
        body["license"] = key
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("restaurant", resp.data["detail"])

    # 4) حد الفروع
    def test_branch_limit_is_enforced(self):
        key = _sign(self.private, _claims(branches=2))
        body = self._setup_payload()
        body["license"] = key
        setup = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(setup.status_code, 201, setup.content)
        company = Company.objects.get(name="شركة الترخيص")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + setup.data["token"])
        existing = Branch.objects.filter(company=company).count()
        made = 0
        while existing + made < 2:
            made += 1
            ok = client.post("/api/core/branches/", {"name": "فرع " + str(made)}, format="json")
            self.assertEqual(ok.status_code, 201, ok.content)
        resp = client.post("/api/core/branches/", {"name": "فرع زايد"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(Branch.objects.filter(company=company).count(), 2)

    # 5) حد المستخدمين
    def test_user_limit_is_enforced(self):
        key = _sign(self.private, _claims(users=1))
        body = self._setup_payload()
        body["license"] = key
        setup = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(setup.status_code, 201, setup.content)
        company = Company.objects.get(name="شركة الترخيص")
        self.assertEqual(User.objects.filter(company=company, is_active=True).count(), 1)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + setup.data["token"])
        resp = client.post(
            "/api/core/users/",
            {"username": "second", "password": "Pass-1234-y", "first_name": "ثاني"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # 6) بلا حدود في الترخيص القديم: لا تقييد
    def test_old_license_without_limits_does_not_restrict(self):
        key = _sign(self.private, _claims())
        body = self._setup_payload(activities=["retail", "restaurant"])
        body["license"] = key
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    # 7) مفتاح منتهٍ: 403
    def test_expired_license_is_refused(self):
        key = _sign(self.private, _claims(expires="2020-01-01"))
        body = self._setup_payload()
        body["license"] = key
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("منتهي", resp.data["detail"])

    # 8) الترخيص متوقف: الإنشاء يعمل بلا مفتاح (حزمة المالك)
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_enforcement_off_allows_setup_without_key(self):
        resp = APIClient().post("/api/setup/", self._setup_payload(activities=["retail", "restaurant"]), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    # 9) وضع المالك «بدون ترخيص»: كل الأنشطة مقبولة، والفروع والمستخدمون بلا حد
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_owner_mode_accepts_every_activity(self):
        from modules.services import VALID_ACTIVITIES

        every = sorted(VALID_ACTIVITIES)
        self.assertGreater(len(every), 1)
        resp = APIClient().post("/api/setup/", self._setup_payload(activities=every), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_owner_mode_has_no_branch_or_user_limits(self):
        setup = APIClient().post("/api/setup/", self._setup_payload(), format="json")
        self.assertEqual(setup.status_code, 201, setup.content)
        company = Company.objects.get(name="شركة الترخيص")
        self.assertFalse(entitlements.enforcement_on())
        # الفحصان المباشران لا يرفعان أبدًا في وضع المالك
        for _ in range(6):
            entitlements.assert_can_add_branch(company)
            entitlements.assert_can_add_user(company)
        # ونفس النتيجة من المسار الحقيقي: إنشاء فروع فوق أي حد معتاد
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + setup.data["token"])
        for index in range(1, 5):
            ok = client.post("/api/core/branches/", {"name": "فرع " + str(index)}, format="json")
            self.assertEqual(ok.status_code, 201, ok.content)
        self.assertGreaterEqual(Branch.objects.filter(company=company).count(), 5)
