"""حراسة أرقام بنود فاتورة المبيعات وقت الحفظ.

السلوك المطلوب: أي رقم سالب أو غير منطقي في بند الفاتورة يُرفض عند الحفظ
(400 برسالة عربية واضحة)، لا يُقبل ثم يُرحّل إجماليًا خاطئًا أو يرجع 500
من داخل حساب الإجماليات. تغطية: ضريبة سالبة، خصم بند سالب، خصم بند أكبر
من قيمته، نسبة ضريبة مستحيلة، وخصم فاتورة سالب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_company


class SalesInvoiceLineNumberGuardTests(TestCase):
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

    def _create(self, line=None, **extra):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [line or {"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        body.update(extra)
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_negative_line_tax_rate_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "price": "100", "tax_rate": "-14"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_negative_line_discount_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "price": "100", "discount_amount": "-50"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خصم البند لا يكون سالبًا", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_line_discount_above_line_value_is_400_not_500(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "price": "100", "discount_amount": "150"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خصم البند أكبر من قيمته", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_tax_rate_above_ceiling_rejected_at_save(self):
        resp = self._create({"product": self.product.pk, "quantity": "1", "price": "100", "tax_rate": "500"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة لا تتجاوز", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_product_tax_rate_above_ceiling_is_rejected(self):
        resp = self.client.post(
            "/api/retail/products/",
            {
                "name": "صنف نسبة مستحيلة",
                "sku": "A9",
                "purchase_price": "50",
                "sale_price": "100",
                "tax_rate": "500",
                "cost_method": "FIFO",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة", str(resp.data))

    def test_negative_invoice_discount_is_400_not_500(self):
        resp = self._create(discount_total="-50")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الخصم", str(resp.data))
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_valid_invoice_still_created_with_correct_totals(self):
        resp = self._create(
            {"product": self.product.pk, "quantity": "2", "price": "100", "tax_rate": "14", "discount_amount": "20"}
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.subtotal, Decimal("180.00"))
        self.assertEqual(invoice.tax_total, Decimal("25.20"))
        self.assertEqual(invoice.total, Decimal("205.20"))
