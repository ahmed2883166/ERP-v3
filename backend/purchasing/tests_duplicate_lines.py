"""بنود مكررة في فاتورة شراء واحدة: المنع بنطاق محدد."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.tests import make_company
from retail.models import Product


class DuplicateInvoiceLinesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد التكرار", opening_balance=0)
        cls.batched = Product.objects.create(
            company=cls.company,
            name="صنف متتبع",
            sku="BATCH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.plain = Product.objects.create(
            company=cls.company,
            name="صنف عادي",
            sku="PLAIN-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.batched.refresh_from_db()
        self.plain.refresh_from_db()

    def _invoice(self, lines):
        return self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "lines": lines,
            },
            format="json",
        )

    def _line(self, product, quantity, unit_cost="50", tax_rate="0", batch=""):
        line = {
            "product": product.pk,
            "quantity": quantity,
            "unit_cost": unit_cost,
            "tax_rate": tax_rate,
        }
        if batch:
            line["batch_number"] = batch
        return line

    def test_exact_duplicate_is_rejected_naming_both_lines(self):
        resp = self._invoice(
            [
                self._line(self.batched, "2", batch="B1"),
                self._line(self.batched, "2", batch="B1"),
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.content, "utf-8")
        self.assertIn("السطر 2", message)
        self.assertIn("السطر 1", message)

    def test_same_product_different_batch_is_accepted(self):
        resp = self._invoice(
            [
                self._line(self.batched, "2", batch="B1"),
                self._line(self.batched, "2", batch="B2"),
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_same_product_different_price_is_accepted(self):
        resp = self._invoice(
            [
                self._line(self.batched, "2", unit_cost="50", batch="B1"),
                self._line(self.batched, "2", unit_cost="55", batch="B1"),
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_same_product_different_quantity_only_is_rejected(self):
        resp = self._invoice(
            [
                self._line(self.plain, "2"),
                self._line(self.plain, "7"),
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.content, "utf-8")
        self.assertIn("السطر 2", message)
        self.assertIn("السطر 1", message)

    def test_same_product_different_tax_rate_is_accepted(self):
        resp = self._invoice(
            [
                self._line(self.plain, "2", tax_rate="0"),
                self._line(self.plain, "2", tax_rate="14"),
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_single_line_invoice_still_saves(self):
        resp = self._invoice([self._line(self.plain, "3")])
        self.assertEqual(resp.status_code, 201, resp.content)
