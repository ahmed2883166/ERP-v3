"""حراسة أرقام فاتورة الشراء وقت الحفظ.

السلوك المطلوب: نسبة ضريبة سالبة أو مستحيلة تُرفض عند الحفظ (400 برسالة
عربية)، لا تُقبل ثم يُرفض الترحيل بـ«قيد غير متوازن». وفاتورة بلا بنود
تُرفض عند الحفظ، لا تُنشأ ثم تتعطل عند الترحيل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.tests import make_company
from retail.models import Product, Stock


class PurchaseInvoiceLineNumberGuardTests(TestCase):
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
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("0"))
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورد", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, lines):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": lines,
        }
        return self.client.post("/api/purchasing/invoices/", body, format="json")

    def test_negative_tax_rate_rejected_at_save(self):
        resp = self._create([{"product": self.product.pk, "quantity": "1", "unit_cost": "100", "tax_rate": "-14"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة", str(resp.data))
        self.assertFalse(PurchaseInvoice.objects.filter(company=self.company).exists())

    def test_tax_rate_above_ceiling_rejected_at_save(self):
        resp = self._create([{"product": self.product.pk, "quantity": "1", "unit_cost": "100", "tax_rate": "500"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("نسبة الضريبة لا تتجاوز", str(resp.data))
        self.assertFalse(PurchaseInvoice.objects.filter(company=self.company).exists())

    def test_invoice_without_lines_rejected_at_save(self):
        resp = self._create([])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بندًا واحدًا", str(resp.data))
        self.assertFalse(PurchaseInvoice.objects.filter(company=self.company).exists())

    def test_valid_invoice_still_posts(self):
        resp = self._create([{"product": self.product.pk, "quantity": "2", "unit_cost": "100", "tax_rate": "14"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.subtotal, Decimal("200.00"))
        self.assertEqual(invoice.tax_total, Decimal("28.00"))
        self.assertEqual(invoice.total, Decimal("228.00"))
        posted = self.client.post(f"/api/purchasing/invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertIsNotNone(invoice.journal_entry_id)
