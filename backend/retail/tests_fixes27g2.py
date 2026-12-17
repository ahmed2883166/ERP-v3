"""fixes27 G2: قيد فريد بند فاتورة البيع مع سلامة التشغيلات."""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import Product, ProductBatch, SalesInvoice, SalesInvoiceLine


class Fixes27G2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="F27G2-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="SI-F27G2",
            invoice_date=timezone.localdate(),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.invoice.refresh_from_db()
        self.product.refresh_from_db()

    def _line(self, batch=None, quantity="1"):
        return SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            batch=batch,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
        )

    def test_duplicate_without_batch_refused(self):
        self._line()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._line()

    def test_same_product_different_batches_allowed_same_batch_refused(self):
        batch_a = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="A",
            quantity=Decimal("10"),
        )
        batch_b = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="B",
            quantity=Decimal("10"),
        )
        self._line(batch=batch_a, quantity="2")
        self._line(batch=batch_b, quantity="3")
        self.assertEqual(self.invoice.lines.count(), 2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._line(batch=batch_a)
