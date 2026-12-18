"""اختبارات بنود الترخيص في مراجعة ١٨ ديسمبر (٩، ٢٠، ٣٩).

ما تثبته هذه الاختبارات:

  * **بند ٢٠** — الترخيص المنتهي لا يحبس البيانات: البوابة تسمح بالقراءة
    والنسخ والاسترجاع، وتمنع الكتابة وحدها. الحدود (فروع/مستخدمون/أنشطة)
    تُفحص فحصًا كاملًا في كل مرة، فترخيص منتهٍ لا يمنح صفوفًا جديدة.
  * **بند ٣٩** — حفظ مفتاح الترخيص ذرّي، ولا يُثبَّت إلا بعد نجاح الإعداد،
    ومدير الشركة لا يملك طريقًا لتركيب ترخيص أوسع.
  * **بند ٩** — لا يُقبل أي ملف ترخيص بتوقيع غير صيغة الباك إند (ECDSA).

الفحص مستقل عن DEBUG: التفعيل بـLICENSE_ENFORCEMENT وحده، والاختبارات
تُفعّله صراحةً بـoverride_settings (TESTING=True يتخطاه افتراضيًا مثل البوابة).
"""

from __future__ import annotations

import base64
import json
import tempfile
from unittest import mock
from datetime import date, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import entitlements, licensing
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


def _claims(**extra) -> dict:
    claims = {"customer": "عميل الاختبار", "edition": "client", "issued": "2026-01-01", "expires": "", "machine": ""}
    claims.update(extra)
    return claims


def _yesterday() -> str:
    return (date.today() - timedelta(days=1)).isoformat()


class _LicenseTestCase(TestCase):
    """أساس مشترك: مفتاح اختبار وحارسه ومسار ترخيص في مجلد مؤقت."""

    @classmethod
    def setUpClass(cls):
        # المفتاح والحارس قبل super(): setUpTestData يقرأ cls.public_pem، وفشله
        # يترك override_settings مُفعّلًا على الشارد كله.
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

    def setUp(self):
        from core import license_gate

        # قاعدة البيانات تُرجَع بعد كل اختبار، أما ملفات القرص فلا: ترخيص
        # ثبّته اختبار سابق كان يبقى فيرى الاختبار التالي ترخيصًا لا يتوقعه.
        self._clean_license_dir()
        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)
        self.addCleanup(self._clean_license_dir)

    def _clean_license_dir(self):
        if self.license_path.parent.is_dir():
            for leftover in self.license_path.parent.iterdir():
                if leftover.is_file():
                    leftover.unlink(missing_ok=True)

    def _write_license(self, **claims):
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(_sign(self.private, _claims(**claims)), encoding="utf-8")

    def _company(self, name=None):
        return create_company_with_setup(
            name=name or unique_company_name(),
            currency_code="EGP",
            country="EG",
            activities=["retail"],
        )


class ExpiredLicenseTests(_LicenseTestCase):
    """بند ٢٠ — الانتهاء يعني قراءة فقط، ولا يفتح بابًا لحدود جديدة."""

    def test_expired_license_refuses_new_branch(self):
        company = self._company()
        self._write_license(expires=_yesterday(), branches=5)
        with self.assertRaises(entitlements.EntitlementError) as caught:
            entitlements.assert_can_add_branch(company)
        self.assertIn("انتهى الترخيص", str(caught.exception))
        self.assertIn("القراءة فقط", str(caught.exception))

    def test_expired_license_refuses_new_user(self):
        company = self._company()
        self._write_license(expires=_yesterday(), users=5)
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_can_add_user(company)

    def test_expired_license_refuses_activity_activation(self):
        self._write_license(expires=_yesterday(), activities="retail")
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_activity_allowed("retail")

    def test_valid_license_still_limits_normally(self):
        """التشديد لم يتحول إلى رفض دائم: ترخيص سليم يمرّ بحدوده.

        الإعداد ينشئ الفرع الرئيسي، فالحد ٢ يسمح بإضافة فرع واحد ثم يمنع.
        """
        company = self._company()
        self._write_license(branches=2, activities="retail")
        entitlements.assert_can_add_branch(company)
        Branch.objects.create(company=company, name="فرع ثانٍ", is_main=False)
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_can_add_branch(company)

    def test_machine_bound_license_on_another_machine_is_refused(self):
        company = self._company()
        self._write_license(machine="machine-aaa", branches=5)
        with override_settings(LICENSE_MACHINE_ID="machine-bbb"):
            with self.assertRaises(entitlements.EntitlementError):
                entitlements.assert_can_add_branch(company)


class ReadOnlyModeKeepsPermissionsTests(_LicenseTestCase):
    """وضع القراءة فقط لا يمنح صلاحية: كل مسار مسموح يبقى بمصادقته ونطاق شركته."""

    def setUp(self):
        super().setUp()
        # البوابة تتخطى نفسها في تشغيل الاختبارات؛ نضع sys.argv في ظرف الخادم
        # الحقيقي وإلا لاختُبر شيء غير البوابة (وهو ما أعطى 401 هنا).
        argv = mock.patch("sys.argv", ["manage.py", "runserver", "127.0.0.1:8000"])
        argv.start()
        self.addCleanup(argv.stop)

    def _client(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    def test_allowed_backup_route_still_requires_authentication(self):
        """البوابة تمرّر الطلب ولا تضع مستخدمًا: الرد من الصلاحية لا من الترخيص."""
        self._expired_license()
        response = self._client().post("/api/backup/company-backups/")
        self.assertIn(response.status_code, (401, 403))
        self.assertNotEqual((response.json() or {}).get("code"), "license_read_only")

    def test_company_backup_list_is_scoped_to_the_users_company(self):
        """نطاق الشركة يبقى محفوظًا: قائمة النسخ لا تعبر إلى شركة أخرى.

        مستخدم شركة أولى بصلاحية النسخ لا يرى نسخة الشركة الثانية إطلاقًا —
        أي أن تمرير البوابة للطلب لم يفتح بابًا بين الشركات.
        """
        from backup.models import CompanyBackup
        from backup.tests_company_backup import make_second_company
        from retail.tests import make_company

        self._write_license(branches=5, users=5)
        company, _branch, admin = make_company()
        other, _other_branch, _other_admin = make_second_company("lic")
        CompanyBackup.objects.create(company=other, filename="other.bak", size_bytes=10)
        response = self._client(admin).get("/api/backup/company-backups/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["results"], [])
        self.assertEqual(CompanyBackup.objects.filter(company=company).count(), 0)

    def test_reset_is_refused_before_permissions_run(self):
        self._expired_license()
        response = self._client().post("/api/backup/reset/request/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual((response.json() or {}).get("code"), "license_read_only")

    def _expired_license(self):
        from core import license_gate

        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)
        self._write_license(expires=_yesterday())


class LicenseFileWritesTests(_LicenseTestCase):
    """بند ٣٩ — حفظ المفتاح ذرّي، ولا يبقى مفتاح لإعداد لم يكتمل."""

    def test_stage_and_commit_installs_the_license(self):
        staged = entitlements.stage_key(_sign(self.private, _claims(branches=2)))
        self.assertTrue(staged.is_file())
        self.assertFalse(self.license_path.exists())
        entitlements.commit_key(staged)
        self.assertTrue(self.license_path.is_file())
        self.assertFalse(staged.exists())
        self.assertFalse(list(self.license_path.parent.glob(".license-*.tmp")))

    def test_discard_leaves_no_license_and_no_temp_file(self):
        staged = entitlements.stage_key(_sign(self.private, _claims(branches=2)))
        entitlements.discard_key(staged)
        self.assertFalse(self.license_path.exists())
        self.assertFalse(staged.exists())

    def test_save_key_leaves_no_temp_file_behind(self):
        entitlements.save_key(_sign(self.private, _claims(branches=2)))
        self.assertTrue(self.license_path.is_file())
        self.assertEqual(list(self.license_path.parent.glob(".license-*.tmp")), [])

    def test_save_key_refuses_a_tampered_key_and_writes_nothing(self):
        document = json.loads(_sign(self.private, _claims(branches=1)))
        payload = json.loads(document["payload"])
        payload["branches"] = 99
        document["payload"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.save_key(json.dumps(document, ensure_ascii=False))
        self.assertFalse(self.license_path.exists())


class SetupLicenseOrderTests(_LicenseTestCase):
    """بند ٣٩ — الترخيص يُثبَّت بعد نجاح الإعداد، ولا يُستهلك في إعداد فاشل."""

    def _payload(self, **company):
        return {
            "company": {"name": unique_company_name(), "currency_code": "EGP", **(company or {})},
            "admin": {"username": "admin", "password": "Pass-1234-x", "first_name": "أحمد"},
            "activities": ["retail"],
            "license": _sign(self.private, _claims(branches=3, activities="retail")),
        }

    def test_failed_setup_leaves_no_license_on_disk(self):
        body = self._payload(prevent_self_approval="نعم")  # قيمة غير منطقية → ٤٠٠
        response = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(Company.objects.exists())
        self.assertFalse(self.license_path.exists(), "ترخيص بقي على الجهاز بعد إعداد فاشل")
        self.assertEqual(list(self.license_path.parent.glob(".license-*.tmp")), [])

    def test_successful_setup_installs_the_license(self):
        response = APIClient().post("/api/setup/", self._payload(), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(self.license_path.is_file())
        status = licensing.evaluate_file(self.license_path, public_key_pem=self.public_pem)
        self.assertTrue(status.ok, status.message)


class ManagerCannotRaiseLimitsTests(_LicenseTestCase):
    """بند ٣٩ — مدير الشركة يرى الحدود ولا يملك رفعها."""

    def test_setup_is_closed_once_a_company_exists(self):
        self._write_license(branches=1, users=1, activities="retail")
        company = self._company()
        manager = User.objects.filter(company=company).first()
        client = APIClient()
        client.force_authenticate(manager)
        # طريق تركيب ترخيص أوسع من داخل البرنامج: مسدود بعد الإعداد.
        response = client.post(
            "/api/setup/",
            {
                "company": {"name": unique_company_name(), "currency_code": "EGP"},
                "admin": {"username": "other", "password": "Pass-1234-x"},
                "activities": ["retail"],
                "license": _sign(self.private, _claims(branches=99, users=99)),
            },
            format="json",
        )
        self.assertIn(response.status_code, (400, 403))
        self.assertEqual(Company.objects.count(), 1)
        # والملف لم يتغيّر: ما زال الحد القديم.
        status = licensing.evaluate_file(self.license_path, public_key_pem=self.public_pem)
        self.assertEqual(status.license.claims.get("branches"), 1)

    def test_manager_cannot_add_a_branch_beyond_the_license(self):
        self._write_license(branches=1, users=1, activities="retail")
        company = self._company()
        manager = User.objects.filter(company=company).first()
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_can_add_branch(company, user=manager)


class FailedSetupRollbackTests(_LicenseTestCase):
    """فشل التفعيل **بعد** التحقق من الترخيص: تراجع كامل بلا أثر جانبي.

    الإعداد يمشي: تحقق من المفتاح ← تجهيز ملف مؤقت ← إنشاء الشركة ← تفعيل
    الموديولات ← تثبيت الترخيص. فلو فشل التفعيل: قاعدة البيانات تتراجع
    (transaction.atomic)، والملف الرسمي **لم يُلمس**، والملف المؤقت يُحذف —
    فلا شركة، ولا ترخيص جديد فعّال، وترخيص سليم سابق يبقى كما هو.
    """

    def _payload(self, **claims):
        return {
            "company": {"name": unique_company_name(), "currency_code": "EGP"},
            "admin": {"username": "admin", "password": "Pass-1234-x", "first_name": "أحمد"},
            "activities": ["retail"],
            "license": _sign(self.private, _claims(**claims)),
        }

    def _fail_during_activation(self):
        return mock.patch("modules.services.activate_activity", side_effect=RuntimeError("boom"))

    def test_failed_activation_installs_no_license(self):
        with self._fail_during_activation():
            with self.assertRaises(RuntimeError):
                APIClient().post("/api/setup/", self._payload(branches=3, activities="retail"), format="json")
        self.assertFalse(Company.objects.exists())
        self.assertFalse(self.license_path.exists(), "ترخيص جديد بقي فعّالًا بعد إعداد فاشل")
        self.assertEqual(list(self.license_path.parent.glob(".license-*.tmp")), [])
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.verified_license()

    def test_failed_activation_keeps_the_previous_license(self):
        previous = _sign(self.private, _claims(customer="الترخيص القديم", branches=1))
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(previous, encoding="utf-8")
        before = self.license_path.read_bytes()
        with self._fail_during_activation():
            with self.assertRaises(RuntimeError):
                APIClient().post("/api/setup/", self._payload(branches=99), format="json")
        self.assertEqual(self.license_path.read_bytes(), before, "ترخيص سليم سابق اتغيّر بعد إعداد فاشل")
        status = licensing.evaluate_file(self.license_path, public_key_pem=self.public_pem)
        self.assertTrue(status.ok)
        self.assertEqual(status.license.claims.get("branches"), 1)
        self.assertEqual(list(self.license_path.parent.glob(".license-*.tmp")), [])

    def test_successful_setup_replaces_the_previous_license(self):
        """النجاح وحده هو الذي يستبدل الترخيص — والاستبدال ذرّي."""
        previous = _sign(self.private, _claims(customer="القديم", branches=1))
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(previous, encoding="utf-8")
        response = APIClient().post("/api/setup/", self._payload(branches=4, activities="retail"), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        status = licensing.evaluate_file(self.license_path, public_key_pem=self.public_pem)
        self.assertTrue(status.ok)
        self.assertEqual(status.license.claims.get("branches"), 4)


class LegacyFormatIsRefusedTests(_LicenseTestCase):
    """بند ٩ — صيغة أداة PowerShell القديمة (RSA) لا تُقبل كترخيص."""

    def test_rsa_style_license_is_refused(self):
        legacy = {
            "format": "erp-v3-license/1",
            "alg": "RS256",
            "key_id": "erp-v3-rsa",
            "payload": json.dumps({"customer": "عميل", "expires_on": "2030-01-01"}, ensure_ascii=False),
            "signature": base64.b64encode(b"\x00" * 256).decode("ascii"),
        }
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        status = licensing.evaluate_file(self.license_path, public_key_pem=self.public_pem)
        self.assertFalse(status.ok)
        self.assertEqual(status.reason, "invalid")
        with self.assertRaises(entitlements.EntitlementError):
            entitlements.assert_activity_allowed("retail")
