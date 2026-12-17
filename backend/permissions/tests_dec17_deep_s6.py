"""بنود المراجعة العميقة (١٧ ديسمبر) — القسم ٦.

البند ٢: المشرف العام كان يتجاوز فحص تفعيل الوحدة، فوحدة معطّلة للشركة
ترد 200 للمشرف العام و403 لمالك الشركة على المورد نفسه. تعطيل الوحدة قيد
على الشركة (ترخيص/نطاق عمل) لا صلاحية شخص، فلا يتجاوزه المشرف العام.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.tests_branch_scoping import make_company
from modules.models import CompanyModule
from modules.services import activate_activity

CITIES_URL = "/api/logistics/cities/"


class SuperuserRespectsDisabledModuleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.owner = make_company()
        activate_activity(self.company, "logistics")
        self.superuser = User.objects.create_superuser(
            username="root-deep-s6",
            password="pass12345",
            email="root@example.test",
        )

    def _get(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(CITIES_URL, {"company": self.company.pk})

    def _set_active(self, active):
        CompanyModule.objects.filter(company=self.company, module__code="logistics").update(is_active=active)

    def test_module_enabled_both_pass(self):
        self.assertEqual(self._get(self.owner).status_code, 200)
        self.assertEqual(self._get(self.superuser).status_code, 200)

    def test_superuser_is_refused_on_disabled_module_like_the_owner(self):
        self._set_active(False)
        owner_response = self._get(self.owner)
        superuser_response = self._get(self.superuser)
        self.assertEqual(owner_response.status_code, 403)
        # العيب: المشرف العام كان يرد 200 على الوحدة المعطّلة نفسها.
        self.assertEqual(superuser_response.status_code, 403, superuser_response.content)

    def test_superuser_can_still_reach_the_modules_screen(self):
        # شاشة الوحدات من وحدات النواة: تبقى مفتوحة للمشرف العام كي يعيد التفعيل.
        client = APIClient()
        client.force_authenticate(user=self.superuser)
        response = client.get("/api/modules/available/", {"company": self.company.pk})
        self.assertEqual(response.status_code, 200, response.content)
