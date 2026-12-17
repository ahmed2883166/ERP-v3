"""حراسة أرقام بنود مرتجع المبيعات وقت الحفظ.

نفس حراسة بنود الفاتورة: كمية أو سعر أو خصم سالب، أو خصم أكبر من قيمة
البند، أو نسبة ضريبة مستحيلة — تُرفض عند الحفظ (400 برسالة عربية) ولا
تُحفظ لتعكس المخزون والذمم في الاتجاه الخطأ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesReturn, Stock
from retail.tests import make_company


class SalesReturnLineNumberGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("100"))
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, line):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "return_date": self.today,
            "lines": [line],
        }
        return self.client.post("/api/retail/returns/", body, format="json")

    def test_negative_quantity_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "-1", "unit_price": "100"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("كمية المرتجع", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_negative_unit_price_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "unit_price": "-100"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سعر الوحدة", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_negative_tax_rate_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "-14"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_tax_rate_above_ceiling_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "500"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة لا تتجاوز", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_negative_line_discount_rejected_at_save(self):
        resp = self._create(
            {"product": self.product.pk, "quantity": "1", "unit_price": "100", "discount_amount": "-50"}
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خصم البند لا يكون سالبًا", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_line_discount_above_line_value_rejected_at_save(self):
        resp = self._create(
            {"product": self.product.pk, "quantity": "1", "unit_price": "100", "discount_amount": "150"}
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خصم البند أكبر من قيمته", str(resp.data))
        self.assertFalse(SalesReturn.objects.filter(company=self.company).exists())

    def test_valid_return_still_created_with_correct_totals(self):
        resp = self._create(
            {
                "product": self.product.pk,
                "quantity": "2",
                "unit_price": "100",
                "tax_rate": "14",
                "discount_amount": "20",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        self.assertEqual(sales_return.subtotal, Decimal("180.00"))
        self.assertEqual(sales_return.tax_total, Decimal("25.20"))
        self.assertEqual(sales_return.total, Decimal("205.20"))
