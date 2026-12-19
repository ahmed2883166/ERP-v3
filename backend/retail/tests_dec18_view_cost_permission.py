"""صلاحية عرض التكلفة (retail:view_cost) — قرار ١٨/١٢/٢٠٢٦.

قبلها كان أي مستخدم retail يرى متوسط التكلفة وقيمة المخزون. الآن:
المدير والمحاسب والمدير المالي فقط، ومن لا يملكها يُعاد له الحقل
`null` لا صفرًا — صفر يعني «تكلفة صفر» وهو رقم كاذب.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.models import User
from permissions.models import Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from retail.serializers import StockSerializer
from retail.tests import make_company
from warehouses.models import Warehouse


class ViewCostPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.roles = seed_default_roles(cls.company)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="VC-W", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="VC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.stock = Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.warehouse,
            product=cls.product,
            quantity=Decimal("10"),
            average_cost=Decimal("50"),
            average_cost_initialized=True,
        )

    def _user_with_role(self, code, username):
        user = User.objects.create_user(
            username=username, password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(user, self.roles[code], self.company, self.branch)
        return user

    def _average_cost_for(self, user):
        request = APIRequestFactory().get("/retail/stock/")
        request = Request(request)
        # بعد اللف: DRF يعيد المصادقة من الطلب الأصلي ويطرح المستخدم اليدوي.
        request.user = user
        serializer = StockSerializer(self.stock, context={"request": request})
        return serializer.data["average_cost"]

    def test_admin_accountant_and_finance_manager_see_the_cost(self):
        for code, username in (("admin", "vc-admin"), ("accountant", "vc-acc"), ("finance_manager", "vc-fm")):
            with self.subTest(role=code):
                user = self._user_with_role(code, username)
                self.assertEqual(Decimal(str(self._average_cost_for(user))), Decimal("50"))

    def test_viewer_and_sales_get_null_not_zero(self):
        for code, username in (("viewer", "vc-viewer"), ("sales", "vc-sales")):
            with self.subTest(role=code):
                user = self._user_with_role(code, username)
                self.assertIsNone(self._average_cost_for(user))

    def test_finance_manager_role_exists_with_its_arabic_name(self):
        role = Role.objects.get(company=self.company, code="finance_manager")
        self.assertEqual(role.name_ar, "مدير مالي")
        codes = {rp.permission.code for rp in RolePermission.objects.filter(role=role).select_related("permission")}
        self.assertIn("retail:view_cost", codes)

    def test_viewer_role_does_not_hold_the_cost_permission(self):
        codes = {
            rp.permission.code
            for rp in RolePermission.objects.filter(role=self.roles["viewer"]).select_related("permission")
        }
        self.assertNotIn("retail:view_cost", codes)
