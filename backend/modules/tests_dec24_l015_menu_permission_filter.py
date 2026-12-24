"""L-015: قوائم التنقل تُصفّى على السيرفر بصلاحية المستخدم.

العيب كما ورد في الفهرس: «معلومات مرجعية لأي مسجّل: حالة موديولات شركته
وقوائم بلا فلترة خادمية».

حالة موديولات الشركة اتظبطت قبل كده (`modules/views.py::_resolve_company`:
`?company=` لم يعد يقرأ شركة أخرى). اللي بقي: القوائم. `get_company_menus`
كانت تُبنى للشركة بلا المستخدم، فأي مسجّل — ولو بصلاحية واحدة — يستلم
أسماء كل شاشات الشركة المفعّلة، والتضييق في الواجهة وحدها ليس حاجزًا.

الإصلاح: `get_company_menus(company, user=...)` تُسقط قوائم الموديول
الذي لا يملك المستخدم صلاحية عرضه (view)، والمشرف العام يرى الكل.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from modules.services import get_company_menus
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.tests import make_company

MENUS_URL = "/api/modules/my-menus/"


class MenuPermissionFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        # كاشير: صلاحية عرض التجزئة وحدها. كود فريد لأن `seed_default_roles`
        # في `make_company()` تنشئ دور «cashier» أصلًا (وصفوفه لها صلاحياتها).
        cashier_role = Role.objects.create(company=cls.company, code="l015_cashier", name_ar="كاشير")
        RolePermission.objects.create(
            role=cashier_role,
            permission=Permission.objects.get(module__code="retail", action="view"),
        )
        RolePermission.objects.create(
            role=cashier_role,
            permission=Permission.objects.get(module__code="core", action="view"),
        )
        cls.cashier = User.objects.create_user(
            username="cashier-1",
            password="pass12345",
            role=User.Role.SALES,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.cashier, cashier_role, cls.company, cls.branch)

    def _menus(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get(MENUS_URL, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_company_menu_has_hr_entries_at_all(self):
        """ضمان أن الاختبار ليس فارغًا: الشركة عندها قوائم موارد بشرية فعلًا."""
        modules = {menu["module"] for menu in get_company_menus(self.company)}
        self.assertIn("hr", modules)

    def test_cashier_does_not_receive_hr_menus(self):
        menus = self._menus(self.cashier)
        self.assertTrue(menus, "القائمة رجعت فاضية — الشركة بلا قوائم مفعّلة؟")
        self.assertNotIn("hr", {menu["module"] for menu in menus})

    def test_cashier_receives_the_menus_he_can_open(self):
        menus = self._menus(self.cashier)
        self.assertIn("retail", {menu["module"] for menu in menus})

    def test_company_manager_still_receives_every_menu(self):
        modules = {menu["module"] for menu in self._menus(self.admin)}
        self.assertIn("hr", modules)
        self.assertIn("retail", modules)

    def test_superuser_receives_every_menu(self):
        superuser = User.objects.create_superuser(
            username="root-menus", password="pass12345", company=self.company, branch=self.branch
        )
        modules = {menu["module"] for menu in self._menus(superuser)}
        self.assertIn("hr", modules)
