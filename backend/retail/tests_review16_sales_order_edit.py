"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 9:
تعديل أمر بيع مؤكد بعد فوترته كان يعيد إنشاء البنود فتصفّر invoiced_quantity،
فتُفوتر الكمية نفسها مرتين (أو يُفرَّغ الأمر بـlines=[]).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesOrder, SalesOrderLine
from retail.services import convert_order_to_invoice
from retail.tests import make_company


class ConfirmedOrderLineEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="SO-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _order(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        SalesOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        return order

    def test_edit_lines_after_partial_invoice_is_rejected(self):
        order = self._order()
        convert_order_to_invoice(order, created_by=self.user)
        order.refresh_from_db()
        self.assertEqual(order.lines.get().invoiced_quantity, Decimal("5"))

        response = self.client.patch(
            f"/api/retail/orders/{order.pk}/",
            {"lines": [{"product": self.product.pk, "quantity": "5", "unit_price": "20", "tax_rate": "0"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(order.lines.get().invoiced_quantity, Decimal("5"))

    def test_emptying_lines_is_rejected(self):
        order = self._order()
        response = self.client.patch(f"/api/retail/orders/{order.pk}/", {"lines": []}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(order.lines.count(), 1)

    def test_edit_before_any_invoice_still_allowed(self):
        order = self._order()
        response = self.client.patch(
            f"/api/retail/orders/{order.pk}/",
            {"lines": [{"product": self.product.pk, "quantity": "3", "unit_price": "20", "tax_rate": "0"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(order.lines.get().quantity, Decimal("3"))
