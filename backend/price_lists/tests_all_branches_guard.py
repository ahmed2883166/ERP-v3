"""حارس «كل الفروع» على كتابة قوائم الأسعار (بند في مراجعة ERP-v3).

قوائم الأسعار تعمل لكل الفروع (بلا حقل فرع)، وكانت كتابتها تكفيها
price_lists:create/edit/delete وحدها — فمدير فرع واحد يغيّر أسعار
الشركة كلها ويجعل قائمته الافتراضية. الآن الكتابة تحتاج صلاحية كل
الفروع كأكواد الضرائب والإعدادات المحاسبية، والقراءة (وحلّ السعر)
تبقى كما هي.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, get_user_permissions, seed_default_roles
from price_lists.models import PriceList
from retail.models import Product

LISTS_URL = "/api/price_lists/price-lists/"


class PriceListAllBranchesGuardTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الأسعار", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # محاسب فرع: عنده price_lists:create/edit بلا صلاحية كل الفروع.
        self.accountant = self._user("acc2", self.other_branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        self.client = APIClient()
        self.price_list = PriceList.objects.create(company=self.company, name="قائمة الشركة", kind=PriceList.Kind.SALE)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def test_branch_accountant_has_price_list_write_but_not_branch_all(self):
        perms = get_user_permissions(self.accountant, self.company, self.other_branch)
        self.assertIn("price_lists:edit", perms)
        self.assertNotIn("branch:all", perms)

    def test_branch_accountant_can_read_and_resolve(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get(LISTS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(f"{LISTS_URL}resolve/", {"kind": "SALE", "product": self.product.pk})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_accountant_cannot_create_price_list(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(LISTS_URL, {"name": "قائمة فرعية", "kind": "SALE"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(PriceList.objects.filter(name="قائمة فرعية").exists())

    def test_branch_accountant_cannot_edit_or_delete_price_list(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.patch(f"{LISTS_URL}{self.price_list.pk}/", {"name": "اسم معدل"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.delete(f"{LISTS_URL}{self.price_list.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(PriceList.objects.filter(pk=self.price_list.pk).exists())

    def test_branch_accountant_cannot_set_default_or_touch_lines(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"{LISTS_URL}{self.price_list.pk}/set-default/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.price_list.refresh_from_db()
        self.assertFalse(self.price_list.is_default)
        resp = self.client.post(
            f"{LISTS_URL}{self.price_list.pk}/lines/", {"product": self.product.pk, "price": "90"}, format="json"
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(self.price_list.lines.exists())

    def test_admin_can_still_write(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(LISTS_URL, {"name": "قائمة جديدة", "kind": "SALE"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        new_id = resp.data["id"]
        resp = self.client.post(f"{LISTS_URL}{new_id}/set-default/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"{LISTS_URL}{new_id}/lines/", {"product": self.product.pk, "price": "90"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
