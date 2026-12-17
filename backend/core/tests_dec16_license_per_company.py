"""حدود الترخيص (الفروع/المستخدمون) تُحسب لكل شركة — بند ٤/١١.

التقرير لاحظ أن الحد يُطبَّق لكل شركة لا على الجهاز كله. القرار: يبقى
كذلك — الحد في ترخيص الجهاز سقف لكل شركة على حدة، لا مجموعًا مشتركًا،
وهذا هو السلوك الصحيح لنظام يُباع لعدة شركات على نسخة واحدة.
الاختبار يثبت السلوك بالكود: شركتان، كل واحدة بحدها.
"""

from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import TestCase, override_settings

from core import entitlements
from core.models import Branch, Company, User
from core.services import create_company_with_setup
from core.testing import unique_company_name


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


class LicenseLimitsPerCompanyTests(TestCase):
    @classmethod
    def setUpClass(cls):
        # item CI: setUpTestData يقرأ cls.public_pem، والمفتاح كان يُولَّد بعد
        # super() فكان setUpTestData يفشل ويترك override_settings مُفعّلًا
        # على الشارد كله (كل الاختبارات التالية تسقط بـ403 «لا يوجد ترخيص»).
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
        # الاسترجاع على مستوى الصنف: tearDown لكل اختبار كان يطفئ الحارس بعد
        # الاختبار الأول فتعمل بقية اختبارات الصنف بلا ترخيص.
        cls.addClassCleanup(cls._restore_license_env)
        super().setUpClass()

    @classmethod
    def _restore_license_env(cls):
        entitlements.PUBLIC_KEY_PEM = cls._pem
        cls._patch.disable()
        cls._tmp.cleanup()

    @classmethod
    def setUpTestData(cls):
        cls.first = create_company_with_setup(name=unique_company_name())
        cls.second = create_company_with_setup(name=unique_company_name())

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.first.refresh_from_db()
        self.second.refresh_from_db()

    def _save_license(self, **limits):
        claims = {
            "customer": "عميل الاختبار",
            "edition": "client",
            "issued": "2026-01-01",
            "expires": "",
            "machine": "",
        }
        claims.update(limits)
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(_sign(self.private, claims), encoding="utf-8")

    def test_branch_limit_applies_to_each_company_separately(self):
        self._save_license(branches=2)
        # الشركة الأولى وصلت حدها (فرع رئيسي + فرع).
        Branch.objects.create(company=self.first, name="فرع ثانٍ")
        with self.assertRaisesMessage(entitlements.EntitlementError, "فرعًا"):
            entitlements.assert_can_add_branch(self.first)
        # الشركة الثانية لها حدها المستقل: فرعها الرئيسي وحده.
        self.assertEqual(Branch.objects.filter(company=self.second).count(), 1)
        entitlements.assert_can_add_branch(self.second)
        Branch.objects.create(company=self.second, name="فرع ثانٍ")
        with self.assertRaisesMessage(entitlements.EntitlementError, "فرعًا"):
            entitlements.assert_can_add_branch(self.second)
        # ولا يزال الحد لكل شركة: الأولى لم تُستهلك بحساب الثانية.
        self.assertEqual(Branch.objects.filter(company=self.first).count(), 2)

    def test_user_limit_applies_to_each_company_separately(self):
        self._save_license(users=1)
        User.objects.create_user(username="u-first", password="x", company=self.first)
        with self.assertRaisesMessage(entitlements.EntitlementError, "مستخدمًا"):
            entitlements.assert_can_add_user(self.first)
        # الشركة الثانية بلا مستخدمين بعد: حدها كامل.
        self.assertFalse(User.objects.filter(company=self.second, is_active=True).exists())
        entitlements.assert_can_add_user(self.second)
        User.objects.create_user(username="u-second", password="x", company=self.second)
        with self.assertRaisesMessage(entitlements.EntitlementError, "مستخدمًا"):
            entitlements.assert_can_add_user(self.second)
        self.assertEqual(User.objects.filter(company=self.first, is_active=True).count(), 1)

    def test_limits_are_per_company_not_shared_machine_wide(self):
        """شركتان بمستخدم واحد لكل منهما لا تتجاوزان حدًّا مشتركًا."""
        self._save_license(users=2)
        for index in range(2):
            User.objects.create_user(username=f"a-{index}", password="x", company=self.first)
        # الأولى استهلكت الحد كله.
        with self.assertRaisesMessage(entitlements.EntitlementError, "مستخدمًا"):
            entitlements.assert_can_add_user(self.first)
        # الثانية ما زالت فارغة ولم تُحسب عليها مستخدمو الأولى.
        self.assertEqual(Company.objects.count(), 2)
        entitlements.assert_can_add_user(self.second)
