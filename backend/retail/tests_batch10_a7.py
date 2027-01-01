"""دفعة 10 — A7: تغيير طريقة التكلفة/التتبع/كونه خدمة بعد وجود مخزون.

دفتر المخزون (الطبقات/المتوسط) بُني بطريقة تقييم معينة وقيمته رصيد
1200. تغييرها بعده يقيّم الحركات التالية بقاعدة أخرى على نفس الرصيد،
فينفصل الدفتر عن 1200 بلا قيد.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product


def make_company():
    company = create_company_with_setup(name="شركة حارس إعدادات المخزون")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ProductStockSettingsGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A7-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        cls.empty_product = Product.objects.create(
            company=cls.company,
            name="صنف بلا مخزون",
            sku="A7-2",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.empty_product.refresh_from_db()
        self.product.refresh_from_db()

    def _patch(self, product, **fields):
        return self.client.patch(f"/api/retail/products/{product.pk}/", fields, format="json")

    def test_cost_method_change_refused_with_stock(self):
        resp = self._patch(self.product, cost_method="FIFO")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.cost_method, "AVG")

    def test_service_flag_refused_with_stock(self):
        resp = self._patch(self.product, is_service=True)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_service)

    def test_tracking_mode_change_refused_with_stock(self):
        resp = self._patch(self.product, tracking_mode="BATCH")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.tracking_mode, "NONE")

    def test_change_allowed_without_stock(self):
        resp = self._patch(self.empty_product, cost_method="FIFO", tracking_mode="SERIAL")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.empty_product.refresh_from_db()
        self.assertEqual(self.empty_product.cost_method, "FIFO")
        self.assertEqual(self.empty_product.tracking_mode, "SERIAL")
