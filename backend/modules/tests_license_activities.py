"""الترخيص يفرض الأنشطة وقت التفعيل لا وقت الإعداد الأولي وحده.

قرار أحمد (16/12/2026): تفعيل نشاط أو موديول في أي وقت يمر بفحص الترخيص،
والرفض عربي واضح، ووضع «بدون ترخيص» (LICENSE_ENFORCEMENT=off) يبقى بلا سقف.
"""

import types
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.tests_branch_scoping import make_company
from modules.models import Module
from modules.services import sync_registry


def _license(activities="retail", branches=0, users=0):
    return types.SimpleNamespace(claims={"activities": activities, "branches": branches, "users": users})


class ActivityLicenseEnforcementTests(TestCase):
    def setUp(self):
        sync_registry()
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _activate_activity(self, activity):
        return self.client.post(
            "/api/modules/activate-activity/",
            {"company": self.company.pk, "activity": activity},
            format="json",
        )

    def _enforced(self, license_obj):
        return (
            override_settings(LICENSE_ENFORCEMENT=True, TESTING=False),
            # الحدود تُقرأ الآن من `verified_license`: فحص واحد (توقيع +
            # انتهاء + ربط جهاز) بدل قراءة الملف بالتوقيع وحده. الاختبار
            # يثبّت نفس الشيء: حد الفروع والمستخدمين مطبَّق.
            patch("core.entitlements.verified_license", return_value=license_obj),
        )

    def test_unlicensed_activity_is_refused(self):
        settings_override, license_patch = self._enforced(_license("retail"))
        with settings_override, license_patch:
            resp = self._activate_activity("medical")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مشمول", str(resp.data["detail"]))
        self.company.refresh_from_db()
        self.assertNotIn("medical", self.company.activities or [])

    def test_licensed_activity_activates(self):
        settings_override, license_patch = self._enforced(_license("retail"))
        with settings_override, license_patch:
            resp = self._activate_activity("retail")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_module_of_unlicensed_activity_is_refused(self):
        module = Module.objects.filter(activity__code="medical", is_available=True).first()
        self.assertIsNotNone(module, "سجل الموديولات لازم يحمل موديولًا لنشاط طبي")
        settings_override, license_patch = self._enforced(_license("retail"))
        with settings_override, license_patch:
            resp = self.client.post(
                "/api/modules/activate/",
                {"company": self.company.pk, "code": module.code},
                format="json",
            )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مشمول", str(resp.data["detail"]))

    def test_without_license_enforcement_activity_activates(self):
        with override_settings(LICENSE_ENFORCEMENT=False):
            resp = self._activate_activity("medical")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_and_user_caps_still_enforced(self):
        # الشركة فيها فرع رئيسي واحد ومستخدم نشط واحد؛ الحد 1 لكل منهما.
        settings_override, license_patch = self._enforced(_license("retail", branches=1, users=1))
        with settings_override, license_patch:
            branch_resp = self.client.post("/api/core/branches/", {"name": "فرع زائد"}, format="json")
            user_resp = self.client.post(
                "/api/core/users/",
                {"username": "extra-user", "password": "Extra!2026x", "branch": self.branch.pk},
                format="json",
            )
        self.assertEqual(branch_resp.status_code, 403, branch_resp.content)
        self.assertEqual(user_resp.status_code, 403, user_resp.content)
