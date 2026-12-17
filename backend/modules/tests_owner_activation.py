"""تفعيل الموديولات والأنشطة: مالك الشركة أو المشرف العام وحده، والترخيص يُفحص.

قرار المالك (16 ديسمبر 2026):
  * المشرف العام بلا قيود.
  * تحته مدير الشركة: يدير شركته ولا يفعّل وحدة ولا نشاطًا.
  * حساب الإعداد **ليس** مشرفًا عامًا (`is_superuser=False` في `core/views.py`)،
    فهو مالك الشركة (`Company.owner`) — والحالتان لازم تكونا مغطّيتين.
  * كل تفعيل يمرّ بحارسين: نطاق الشركة (`assert_company_wide_admin`) ثم
    الملكية (`assert_owner`). فحص الترخيص نفسه في `modules/services.py`.
"""

from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from core import entitlements
from core.models import Company, User
from core.permissions import assert_company_wide_admin
from modules.models import Module
from modules.tests import make_company
from permissions.services import assign_role, seed_default_roles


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


class ActivationOwnershipTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private, cls.public_pem = _new_keypair()

    def setUp(self):
        self.company, self.owner = make_company()
        self.company.owner = self.owner
        self.company.save(update_fields=["owner"])
        branch = self.company.branches.filter(is_main=True).first()
        self.manager = User.objects.create_user(
            username="manager",
            password="Pass-1234-manager",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        roles = seed_default_roles(self.company)
        assign_role(self.manager, roles["admin"], self.company, branch)
        self.superuser = User.objects.create_superuser(username="root", password="Pass-1234-root")
        self.client = APIClient()
        self._pem = entitlements.PUBLIC_KEY_PEM
        entitlements.PUBLIC_KEY_PEM = self.public_pem
        self._tmp = tempfile.TemporaryDirectory()
        self.license_path = Path(self._tmp.name) / "license" / "license.json"

    def tearDown(self):
        entitlements.PUBLIC_KEY_PEM = self._pem
        self._tmp.cleanup()

    # ---- أدوات ----
    def _activate_activity(self, activity: str):
        return self.client.post(
            f"/api/modules/activate-activity/?company={self.company.pk}",
            {"company": self.company.pk, "activity": activity},
            format="json",
        )

    def _activate_module(self, code: str):
        return self.client.post(
            f"/api/modules/activate/?company={self.company.pk}",
            {"company": self.company.pk, "code": code},
            format="json",
        )

    def _deactivate_module(self, code: str):
        return self.client.post(
            f"/api/modules/deactivate/?company={self.company.pk}",
            {"company": self.company.pk, "code": code},
            format="json",
        )

    def _save_license(self, **claims):
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        body = {"customer": "مالك البرنامج", "edition": "client", "issued": "2026-01-01", "expires": "", "machine": ""}
        body.update(claims)
        self.license_path.write_text(_sign(self.private, body), encoding="utf-8")

    def _module_of_activity(self, activity: str) -> str:
        module = Module.objects.filter(activity__code=activity, is_core=False).order_by("code").first()
        self.assertIsNotNone(module, f"لا موديول للنشاط {activity}")
        return module.code

    # ---- ١) الحالة الحرجة: مالك الشركة مش سوبر يوزر → التفعيل شغال ----
    def test_company_owner_without_superuser_can_activate(self):
        self.assertFalse(self.owner.is_superuser)
        self.assertEqual(self.company.owner_id, self.owner.pk)
        self.client.force_authenticate(self.owner)
        code = self._module_of_activity("retail")
        self.assertEqual(self._activate_module(code).status_code, 200)
        self.assertEqual(self._activate_activity("restaurant").status_code, 200)
        self.assertEqual(self._deactivate_module(code).status_code, 200)

    # ---- ٢) مدير الشركة (مش مالك) → 403 على الثلاثة ----
    def test_company_manager_cannot_activate_activity(self):
        self.client.force_authenticate(self.manager)
        resp = self._activate_activity("retail")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مالك البرنامج", str(resp.data["detail"]))

    def test_company_manager_cannot_activate_module(self):
        self.client.force_authenticate(self.manager)
        resp = self._activate_module(self._module_of_activity("retail"))
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مالك البرنامج", str(resp.data["detail"]))

    def test_company_manager_cannot_deactivate_module(self):
        self.client.force_authenticate(self.manager)
        resp = self._deactivate_module(self._module_of_activity("retail"))
        self.assertEqual(resp.status_code, 403, resp.content)

    # ---- ٣) الملكية وحدها لا تكفي: لازم نطاق الشركة كمان ----
    def test_owner_scoped_to_one_branch_is_still_refused(self):
        branch = self.company.branches.filter(is_main=True).first()
        plain = User.objects.create_user(
            username="branch_owner",
            password="Pass-1234-branch",
            role=User.Role.VIEWER,
            company=self.company,
            branch=branch,
        )
        self.company.owner = plain
        self.company.save(update_fields=["owner"])
        with self.assertRaises(PermissionDenied):
            assert_company_wide_admin(plain, self.company, action="تفعيل الموديولات")

    # ---- ٤) المشرف العام: بلا قيود في الوضعين ----
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_superuser_activates_in_owner_mode(self):
        self.client.force_authenticate(self.superuser)
        code = self._module_of_activity("retail")
        self.assertEqual(self._activate_module(code).status_code, 200)
        self.assertEqual(self._activate_activity("restaurant").status_code, 200)
        self.assertEqual(self._deactivate_module(code).status_code, 200)

    def test_superuser_activates_in_license_mode_with_valid_key(self):
        self._save_license(activities=["retail", "restaurant"])
        self.client.force_authenticate(self.superuser)
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)):
            code = self._module_of_activity("retail")
            self.assertEqual(self._activate_module(code).status_code, 200)
            self.assertEqual(self._activate_activity("restaurant").status_code, 200)
            self.assertEqual(self._deactivate_module(code).status_code, 200)

    def test_superuser_has_no_branch_or_user_limit(self):
        self._save_license(activities=["retail"], branches=1, users=1)
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)):
            entitlements.assert_can_add_branch(self.company, user=self.superuser)
            entitlements.assert_can_add_user(self.company, user=self.superuser)
            with self.assertRaises(entitlements.EntitlementError):
                entitlements.assert_can_add_branch(self.company)

    # ---- ٥) الترخيص عند التفعيل (وضع الترخيص) ----
    def test_activity_outside_license_is_refused(self):
        self._save_license(activities=["retail"])
        self.client.force_authenticate(self.owner)
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)):
            resp = self._activate_activity("restaurant")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مشمول", str(resp.data["detail"]))

    def test_activity_inside_license_is_allowed(self):
        self._save_license(activities=["retail"])
        self.client.force_authenticate(self.owner)
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)):
            resp = self._activate_activity("retail")
        self.assertEqual(resp.status_code, 200, resp.content)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_owner_mode_allows_any_activity_without_license_file(self):
        self.assertFalse(self.license_path.exists())
        self.client.force_authenticate(self.owner)
        self.assertEqual(self._activate_activity("restaurant").status_code, 200)


class SetupCreatesCompanyOwnerTests(TestCase):
    """/api/setup/ لم يُكسر، وحسابه مالك الشركة وبلا صلاحيات المشرف العام."""

    def _payload(self):
        return {
            "company": {"name": "شركة الإعداد", "currency_code": "EGP"},
            "admin": {"username": "first", "password": "Pass-1234-first", "first_name": "أول"},
            "activities": ["retail", "restaurant"],
        }

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_setup_without_license_in_owner_mode(self):
        resp = APIClient().post("/api/setup/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_setup_admin_is_company_owner_and_not_superuser(self):
        resp = APIClient().post("/api/setup/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get(name="شركة الإعداد")
        admin = User.objects.get(username="first")
        self.assertEqual(company.owner_id, admin.pk)
        self.assertFalse(admin.is_superuser)
        self.assertTrue(admin.is_staff)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_setup_admin_can_activate_with_its_own_token(self):
        resp = APIClient().post("/api/setup/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get(name="شركة الإعداد")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + resp.data["token"])
        code = Module.objects.filter(activity__code="retail", is_core=False).order_by("code").first().code
        out = client.post(
            f"/api/modules/activate/?company={company.pk}",
            {"company": company.pk, "code": code},
            format="json",
        )
        self.assertEqual(out.status_code, 200, out.content)

    def test_setup_requires_valid_key_in_license_mode(self):
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=True):
            resp = APIClient().post("/api/setup/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


class NoBackdoorActivationTests(SimpleTestCase):
    """منع الرجوع للخلف: كل مسار HTTP يفعّل أو يوقف موديول يمرّ من الحارسين."""

    def test_every_activation_route_is_owner_only(self):
        from modules.urls import urlpatterns

        names = {"activate", "deactivate", "activate-activity"}
        seen = set()
        for pattern in urlpatterns:
            view_class = getattr(pattern.callback, "view_class", None)
            if getattr(pattern, "name", "") in names:
                self.assertIsNotNone(view_class)
                self.assertTrue(
                    getattr(view_class, "owner_only", False),
                    f"المسار {pattern.name} لا يمرّ على assert_owner",
                )
                seen.add(pattern.name)
        self.assertEqual(seen, names)

    def test_no_other_http_view_activates_modules(self):
        backend = Path(__file__).resolve().parents[1]
        allowed = {backend / "modules" / "views.py", backend / "core" / "views.py"}
        offenders = []
        for path in backend.glob("*/views.py"):
            if path in allowed:
                continue
            text = path.read_text(encoding="utf-8")
            for needle in ("activate_module(", "deactivate_module(", "activate_activity("):
                if needle in text:
                    offenders.append(f"{path.name}: {needle}")
        self.assertEqual(offenders, [], "تفعيل موديول/نشاط من خارج modules/views.py: " + ", ".join(offenders))

    def test_company_wide_guard_runs_before_owner_guard(self):
        """الحارسان معًا: نطاق الشركة أولًا، ثم الملكية — لا أحدهما بدل الآخر."""
        source = (Path(__file__).resolve().parents[1] / "modules" / "views.py").read_text(encoding="utf-8")
        wide = [i for i in range(len(source)) if source.startswith("assert_company_wide_admin(", i)]
        owner = [i for i in range(len(source)) if source.startswith("assert_owner(request.user", i)]
        self.assertEqual(len(wide), 3, "نطاق الشركة لازم يتحقق في المسارات الثلاثة")
        self.assertEqual(len(owner), 3, "فحص الملكية لازم يتحقق في المسارات الثلاثة")
        for index, (wide_at, owner_at) in enumerate(zip(wide, owner), start=1):
            self.assertLess(wide_at, owner_at, f"المسار {index}: نطاق الشركة لازم يسبق فحص الملكية")

    def test_license_check_lives_in_services(self):
        """فحص الترخيص على مستوى الخدمة: أي مسار تفعيل يمرّ عليه، لا الواجهات وحدها."""
        source = (Path(__file__).resolve().parents[1] / "modules" / "services.py").read_text(encoding="utf-8")
        self.assertIn("assert_activity_allowed", source)
