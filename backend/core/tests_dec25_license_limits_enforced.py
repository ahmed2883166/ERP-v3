"""حدود الترخيص من الـAPI: فرع زيادة، مستخدم زيادة، نشاط غير مرخّص، وإعادة التفعيل.

القاعدة التي يفحصها هذا الملف (طلب أحمد، ٢٥ ديسمبر): الترخيص **يفرض حدوده
على السيرفر**، ومدير الشركة لا يرفعها ولا يعدّل الترخيص، والترخيص المنتهي
يوقف الكتابة ويُبقي القراءة والتصدير.

الفحص مستقل عن DEBUG: التفعيل بـLICENSE_ENFORCEMENT وحده، والاختبارات
تُفعّله صراحةً (TESTING=False) مثل tests_license_entitlements.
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

from core import entitlements, license_gate, licensing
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


class LicenseLimitsEnforcedTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private, cls.public_pem = _new_keypair()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.license_path = Path(cls._tmp.name) / "license" / "license.json"
        cls._patch = override_settings(
            TESTING=False,
            LICENSE_ENFORCEMENT=True,
            LICENSE_FILE=str(cls.license_path),
        )
        cls._patch.enable()
        cls._entitlements_pem = entitlements.PUBLIC_KEY_PEM
        cls._gate_pem = license_gate.license_key.PUBLIC_KEY_PEM
        entitlements.PUBLIC_KEY_PEM = cls.public_pem
        license_gate.license_key.PUBLIC_KEY_PEM = cls.public_pem
        cls.addClassCleanup(cls._restore_license_env)
        super().setUpClass()

    @classmethod
    def _restore_license_env(cls):
        entitlements.PUBLIC_KEY_PEM = cls._entitlements_pem
        license_gate.license_key.PUBLIC_KEY_PEM = cls._gate_pem
        cls._patch.disable()
        cls._tmp.cleanup()

    def setUp(self):
        license_gate.reset_cache()

    def tearDown(self):
        license_gate.reset_cache()

    # ---------- أدوات ----------
    def _install(self, claims: dict) -> str:
        """يكتب ترخيصًا موقّعًا في مساره ويُفرغ كاش البوابة."""
        document = _sign(self.private, claims)
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(document, encoding="utf-8")
        license_gate.reset_cache()
        return document

    def _setup(self, claims: dict, activities=None) -> tuple[APIClient, Company]:
        """إعداد شركة بمفتاح موقّع، وإرجاع عميل مسجّل دخوله بمدير الشركة."""
        key = self._install(claims)
        body = {
            "company": {"name": "شركة الحدود", "currency_code": "EGP"},
            "admin": {"username": "admin", "password": "Pass-1234-x", "first_name": "مدير"},
            "activities": activities or ["retail"],
            "license": key,
        }
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + resp.data["token"])
        return client, Company.objects.get(name="شركة الحدود")

    def _new_user(self, client, username: str):
        return client.post(
            "/api/core/users/",
            {"username": username, "password": "Pass-1234-y", "first_name": username},
            format="json",
        )

    # ---------- ١) فرع زيادة مرفوض من الـAPI ----------
    def test_extra_branch_is_refused_by_the_api(self):
        client, company = self._setup(_claims(branches=1))
        self.assertEqual(Branch.objects.filter(company=company).count(), 1)  # الفرع الرئيسي
        resp = client.post("/api/core/branches/", {"name": "فرع زايد"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        # الرسالة تقول الحد والمسجَّل — لا «ممنوع» غامضة.
        self.assertIn("1", str(resp.data["detail"]))
        self.assertIn("فرع", str(resp.data["detail"]))
        self.assertEqual(Branch.objects.filter(company=company).count(), 1)

    # ---------- ٢) مستخدم زيادة مرفوض من الـAPI ----------
    def test_extra_user_is_refused_by_the_api(self):
        client, company = self._setup(_claims(users=1))
        self.assertEqual(User.objects.filter(company=company, is_active=True).count(), 1)
        resp = self._new_user(client, "second")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("1", str(resp.data["detail"]))
        self.assertEqual(User.objects.filter(company=company).count(), 1)

    # ---------- ٣) نشاط غير مرخّص مرفوض من الـAPI ----------
    def test_unlicensed_activity_is_refused_by_the_api(self):
        client, company = self._setup(_claims(activities=["retail"]), activities=["retail"])
        resp = client.post("/api/modules/activate-activity/", {"activity": "restaurant"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = str(resp.data["detail"])
        # الرسالة تسمّي المرفوض **والمسموح** — باسميهما العربي، كما في الشاشة.
        self.assertIn("مطعم", detail)
        self.assertIn("تجارة وتجزئة", detail)
        self.assertNotIn("restaurant", company.activities or [])

    # ---------- ٤) الحدود المرخّصة تُعدّى بلا رفض حتى تبلغ الحد ----------
    def test_licensed_limits_allow_up_to_the_limit_then_refuse(self):
        client, company = self._setup(_claims(branches=3, users=3), activities=["retail", "restaurant"])
        # فرعان إضافيان مسموحان (المجموع ٣ مع الرئيسي)
        for index in (1, 2):
            ok = client.post("/api/core/branches/", {"name": f"فرع {index}"}, format="json")
            self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(Branch.objects.filter(company=company).count(), 3)
        self.assertEqual(client.post("/api/core/branches/", {"name": "فرع رابع"}, format="json").status_code, 403)
        # مستخدمان إضافيان مسموحان (المجموع ٣ مع المدير)
        for index in (1, 2):
            ok = self._new_user(client, f"user{index}")
            self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(User.objects.filter(company=company, is_active=True).count(), 3)
        self.assertEqual(self._new_user(client, "user3").status_code, 403)
        # والنشاط المرخّص يُفعّل بلا رفض
        ok = client.post("/api/modules/activate-activity/", {"activity": "restaurant"}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)

    # ---------- ٥) إعادة تفعيل حساب فوق الحد مرفوضة (مسار بديل للمستخدم الزيادة) ----------
    def test_reactivating_a_user_beyond_the_limit_is_refused(self):
        client, company = self._setup(_claims(users=2))
        self.assertEqual(self._new_user(client, "second").status_code, 201)
        second = User.objects.get(username="second")
        # إيقافه يفرّغ مقعده، فيُقبل مستخدم جديد
        self.assertEqual(
            client.patch(f"/api/core/users/{second.pk}/", {"is_active": False}, format="json").status_code, 200
        )
        self.assertEqual(self._new_user(client, "third").status_code, 201)
        self.assertEqual(User.objects.filter(company=company, is_active=True).count(), 2)
        # إعادة تفعيل الموقوف بعد ملء المقعد: كانت تمرّ بلا فحص
        resp = client.patch(f"/api/core/users/{second.pk}/", {"is_active": True}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("2", str(resp.data["detail"]))
        second.refresh_from_db()
        self.assertFalse(second.is_active)
        self.assertEqual(User.objects.filter(company=company, is_active=True).count(), 2)

    # ---------- ٦) مدير الشركة لا يعدّل الترخيص ولا يرفع حدوده ----------
    def test_company_manager_cannot_raise_the_limits(self):
        client, company = self._setup(_claims(users=1, branches=1))
        # أ) لا مسار لإعادة الإعداد وتركيب مفتاح جديد: الشركة موجودة
        again = APIClient().post(
            "/api/setup/",
            {
                "company": {"name": "شركة ثانية", "currency_code": "EGP"},
                "admin": {"username": "admin2", "password": "Pass-1234-z"},
                "activities": ["retail"],
                "license": _sign(self.private, _claims(users=99, branches=99)),
            },
            format="json",
        )
        self.assertEqual(again.status_code, 403, again.content)
        self.assertEqual(Company.objects.count(), 1)
        # ب) الأنشطة لا تُكتب من شاشة الشركة (مسارها التفعيل الذي يفحص الترخيص)
        patch = client.patch(
            f"/api/core/companies/{company.pk}/", {"activities": ["retail", "restaurant"]}, format="json"
        )
        self.assertEqual(patch.status_code, 400, patch.content)
        # ج) تعديل ملف الترخيص بزيادة الحدود يُبطل التوقيع: لا حدود أعلى، بل قراءة فقط
        tampered = json.loads(self.license_path.read_text(encoding="utf-8"))
        payload = json.loads(tampered["payload"])
        payload["users"] = 99
        payload["branches"] = 99
        tampered["payload"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        self.license_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        license_gate.reset_cache()
        with self.assertRaises(licensing.LicenseError):
            licensing.parse_license(self.license_path.read_bytes(), public_key_pem=self.public_pem)
        status = license_gate.status_payload()
        self.assertFalse(status["ok"])
        self.assertTrue(status["read_only"])
        # والنتيجة العملية: لا فرع جديد ولا مستخدم جديد
        self.assertEqual(client.post("/api/core/branches/", {"name": "فرع"}, format="json").status_code, 403)
        self.assertEqual(self._new_user(client, "extra").status_code, 403)

    # ---------- ٧) ترخيص منتهٍ: يرفض العمليات برسالة واضحة ويُبقي القراءة والتصدير ----------
    def test_expired_license_refuses_writes_and_keeps_reading(self):
        client, company = self._setup(_claims())
        # استبدال الترخيص بمنتهٍ (بعد وجود الشركة): البرنامج لا يقع، يصير قراءة فقط
        self._install(_claims(expires="2020-01-01"))
        reading = client.get("/api/core/branches/")
        self.assertEqual(reading.status_code, 200, reading.content)
        # البرنامج لا يقع: الحالة تُقرأ وتقول قراءة فقط بسبب الانتهاء.
        status = license_gate.status_payload()
        self.assertFalse(status["ok"])
        self.assertTrue(status["read_only"])
        self.assertEqual(status["reason"], "expired")
        blocked = client.post("/api/core/branches/", {"name": "فرع جديد"}, format="json")
        self.assertEqual(blocked.status_code, 403, blocked.content)
        self.assertIn("انتهى الترخيص", str(blocked.data["detail"]))
        # والوسيط نفسه يمنع الكتابة على بيانات العمل (اختباراته في tests_license_gate)
        self.assertFalse(license_gate.read_only_allows("POST", "/api/core/branches/"))
        # التصدير والنسخ الاحتياطي مفتوحان في وضع القراءة فقط (حق العميل في بياناته)
        self.assertTrue(license_gate.read_only_allows("POST", "/api/import_export/export/"))
        self.assertTrue(license_gate.read_only_allows("GET", "/api/backup/download/"))
        self.assertTrue(license_gate.read_only_allows("POST", "/api/backup/restore/"))
        # والتصفير (محو البيانات) ليس تصديرًا: يبقى ممنوعًا
        self.assertFalse(license_gate.read_only_allows("POST", "/api/backup/reset/request/"))
        self.assertEqual(Branch.objects.filter(company=company).count(), 1)

    # ---------- ٨) نسخة أحمد الشخصية بلا ترخيص تبقى شغالة ----------
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_personal_copy_without_a_license_keeps_working(self):
        body = {
            "company": {"name": "نسخة المالك", "currency_code": "EGP"},
            "admin": {"username": "owner", "password": "Pass-1234-x", "first_name": "أحمد"},
            "activities": ["retail", "restaurant"],
        }
        resp = APIClient().post("/api/setup/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + resp.data["token"])
        company = Company.objects.get(name="نسخة المالك")
        self.assertFalse(entitlements.enforcement_on())
        # فروع ومستخدمون فوق أي حد معتاد
        for index in range(1, 5):
            self.assertEqual(
                client.post("/api/core/branches/", {"name": f"فرع {index}"}, format="json").status_code, 201
            )
        for index in range(1, 4):
            self.assertEqual(self._new_user(client, f"owner{index}").status_code, 201)
        # وإعادة تفعيل حساب موقوف تعمل بلا حد أيضًا
        user = User.objects.get(username="owner1")
        self.assertEqual(
            client.patch(f"/api/core/users/{user.pk}/", {"is_active": False}, format="json").status_code, 200
        )
        self.assertEqual(
            client.patch(f"/api/core/users/{user.pk}/", {"is_active": True}, format="json").status_code, 200
        )
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertGreaterEqual(Branch.objects.filter(company=company).count(), 5)
