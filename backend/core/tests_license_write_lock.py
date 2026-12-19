"""قفل الكتابة على نشاط خارج الترخيص — العرض والتصدير والطباعة تفضل شغالة.

القرار: الترخيص يحمي الشركة من تشغيل موديول مش مدفوع، لا من قراءة بياناتها.
فبعد تجديد ترخيص من غير نشاط، بياناته تبقى مقروءة ومصدَّرة ومطبوعة،
وتُقفل الإضافة والتعديل — على المشرف العام كمان، لأن القيد على الشركة.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.request import Request as DRFRequest
from rest_framework.test import APIRequestFactory

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.permissions import ModulePermission


class _View:
    def __init__(self, module_code):
        self.required_permission = (module_code, "create")


class LicenseWriteLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(cls.company)
        for activity in ("retail", "medical"):
            activate_activity(cls.company, activity)
        cls.user = User.objects.create_user(
            username="lock-user", password="x", role=User.Role.ADMIN, company=cls.company
        )
        cls.boss = User.objects.create_superuser(username="lock-root", password="x", email="r@example.com")

    def _request(self, method, user):
        factory = APIRequestFactory()
        request = getattr(factory, method.lower())("/api/medical/patients/")
        drf = DRFRequest(request)
        drf.user = user
        return drf

    def _check(self, method, module_code, user=None):
        permission = ModulePermission()
        return permission.has_permission(self._request(method, user or self.boss), _View(module_code))

    def test_write_outside_license_is_refused_with_a_clear_message(self):
        with mock.patch("core.entitlements.allowed_activities_now", return_value={"retail"}):
            self.assertFalse(self._check("post", "medical"))
            permission = ModulePermission()
            permission.has_permission(self._request("post", self.boss), _View("medical"))
            self.assertIn("لا يتضمن نشاط", permission.message)
            self.assertIn("العرض والتصدير والطباعة متاحة", permission.message)

    def test_read_outside_license_still_works(self):
        with mock.patch("core.entitlements.allowed_activities_now", return_value={"retail"}):
            self.assertTrue(self._check("get", "medical"))

    def test_write_inside_license_is_unaffected(self):
        with mock.patch("core.entitlements.allowed_activities_now", return_value={"retail"}):
            self.assertTrue(self._check("post", "retail"))

    def test_superuser_is_not_exempt_from_the_license_lock(self):
        with mock.patch("core.entitlements.allowed_activities_now", return_value={"retail"}):
            self.assertFalse(self._check("post", "medical", user=self.boss))

    def test_no_activity_restriction_leaves_writes_open(self):
        with mock.patch("core.entitlements.allowed_activities_now", return_value=None):
            self.assertTrue(self._check("post", "medical"))
