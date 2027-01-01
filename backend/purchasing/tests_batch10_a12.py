"""دفعة 10 — A12: أمر الشراء لا يمرر كمية البند لحل سعر شريحة الكمية.

قائمة أسعار شراء بشرائح: 1–9 بـ100، 10+ بـ90. أمر بكمية 10 بلا سعر
صريح كان يأخذ 100 (شريحة الوحدة) بدل 90.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules, deactivate_module
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from price_lists.models import PriceList, PriceListLine
from purchasing.models import PurchaseOrder
from retail.models import Product


def make_company():
    company = create_company_with_setup(name="شركة شريحة كمية الشراء")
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


class PurchaseOrderTierPriceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A12-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        cls.price_list = PriceList.objects.create(
            company=cls.company, name="شراء", kind=PriceList.Kind.PURCHASE, is_default=True
        )
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, price=Decimal("100"), min_quantity=Decimal("1")
        )
        PriceListLine.objects.create(
            price_list=cls.price_list, product=cls.product, price=Decimal("90"), min_quantity=Decimal("10")
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _order(self):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": "10", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return PurchaseOrder.objects.get(pk=resp.data["id"])

    def test_order_line_uses_quantity_tier(self):
        order = self._order()
        self.assertEqual(order.lines.get().unit_cost, Decimal("90"))
        self.assertEqual(order.total, Decimal("900"))

    def test_order_falls_back_to_product_cost_when_price_lists_disabled(self):
        deactivate_module(self.company, "price_lists")
        order = self._order()
        self.assertEqual(order.lines.get().unit_cost, self.product.purchase_price)
        self.assertEqual(order.total, Decimal("1000"))
