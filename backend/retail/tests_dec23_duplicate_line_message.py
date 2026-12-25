"""بند ١٢ (جرد ٢٣ ديسمبر) — رسالة البند المكرر في تحويل أمر البيع.

«بند مكرر في التحويل — اجمع كميته في سطر واحد» لا تقول أي بند، والمستخدم
أمام عشرات البنود. الرسالة الآن تسمّي الصنف وتوضّح الأثر (فواتير مرتين).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, SalesOrder, SalesOrderLine
from retail.tests import make_company


class DuplicateConvertLineMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف الفحص المكرر",
            sku="D23-DUP",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )

    def test_duplicate_order_line_is_refused_with_the_product_name(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=None,
            number="SO-D23-DUP",
            order_date=self.today,
        )
        line = SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("10"), unit_price=Decimal("100")
        )
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.post(
            f"/api/retail/orders/{order.pk}/convert_to_invoice/",
            {"lines": [{"line": line.pk, "quantity": "5"}, {"line": line.pk, "quantity": "5"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("صنف الفحص المكرر", str(response.content, "utf-8"))
