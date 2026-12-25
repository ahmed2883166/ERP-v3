"""بند L-035 — دلالة subtotal صريحة: خصم البند منفصل عن خصم المستند.

الحقلان الجديدان يفصلان إجمالي البنود قبل الخصم وخصومات البنود عن
خصم المستند. الحقول المخزّنة ومنها subtotal تظل بمعناها القديم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product
from retail.tests import make_company


class LineDiscountTotalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="LDT-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def test_api_exposes_line_discount_separately(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                # آجلة: الاختبار عن خصم البند لا عن مسار النقد، والفاتورة
                # النقدية بقت تطلب حساب خزينة صريحًا (تغيير #719).
                "payment_method": "CREDIT",
                "discount_total": "20",
                "lines": [{"product": self.product.pk, "quantity": "5", "price": "100", "discount_amount": "50"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["gross_line_subtotal"]), Decimal("500.00"))
        self.assertEqual(Decimal(resp.data["line_discount_total"]), Decimal("50.00"))
        # subtotal بعد خصم البند (500 − 50)، وخصم المستند 20 منفصل.
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("450.00"))
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("20.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("430.00"))
