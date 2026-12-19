"""بند L-041 — الصرف بالصلاحية (FEFO) بتاريخ المستند، والبيع يختار التشغيلة تلقائيًا.

الجزءان:
١) صرف التشغيلات (صرف مواد/دواء) كان يستبعد المنتهية بتاريخ اليوم لا بتاريخ
   المستند، فيرفض صرفًا بأثر رجعي في يوم كان فيه الصنف ساريًا.
٢) بند بيع لمنتج متتبع بالتشغيلة بلا تشغيلة كان يُرفض دائمًا؛ الآن يأخذ أقدم
   تشغيلة سارية بتاريخ المستند (FEFO) ما دامت تكفي الكمية، وما لا تكفيه
   تشغيلة واحدة يُرفض برسالة تسمّي التشغيلات بدل شقّ البند صامتًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from retail.tracking import consume_tracked_stock

TODAY = datetime.date.today()


class BatchFefoDocumentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="دواء تشغيلة",
            sku="FEFO-DOC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.old = self._batch("OLD", TODAY - datetime.timedelta(days=30), "5", "50")
        self.new = self._batch("NEW", TODAY + datetime.timedelta(days=60), "5", "60")
        self.customer = create_customer_with_opening(company=self.company, name="عميل FEFO", opening_balance=0)

    def _batch(self, number, expiry, quantity, cost):
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=number,
            expiry_date=expiry,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
            source_type="test",
            source_id=f"seed-{number}",
            batch=batch,
        )
        return batch

    def _invoice(self, invoice_date, quantity="1"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=invoice_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_sale_without_batch_picks_oldest_batch_valid_on_document_date(self):
        invoice = self._invoice(TODAY - datetime.timedelta(days=45))
        post_sales_invoice(invoice, created_by=self.user)
        line = invoice.lines.get()
        self.assertEqual(line.batch_id, self.old.pk)
        self.old.refresh_from_db()
        self.assertEqual(self.old.quantity, Decimal("4"))

    def test_sale_skips_batch_expired_at_document_date(self):
        invoice = self._invoice(TODAY - datetime.timedelta(days=10))
        post_sales_invoice(invoice, created_by=self.user)
        line = invoice.lines.get()
        self.assertEqual(line.batch_id, self.new.pk)
        self.old.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual(self.old.quantity, Decimal("5"))
        self.assertEqual(self.new.quantity, Decimal("4"))

    def test_quantity_spanning_batches_is_rejected_with_batch_numbers(self):
        invoice = self._invoice(TODAY, quantity="8")
        with self.assertRaises(ValueError) as ctx:
            post_sales_invoice(invoice, created_by=self.user)
        self.assertIn("NEW", str(ctx.exception))
        self.old.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual(self.old.quantity, Decimal("5"))
        self.assertEqual(self.new.quantity, Decimal("5"))

    def test_internal_issue_uses_document_date_for_expiry(self):
        """صرف بأثر رجعي في يوم كان فيه الصنف ساريًا: يُصرف من الأقدم."""
        consume_tracked_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            on_date=TODAY - datetime.timedelta(days=45),
        )
        self.old.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual(self.old.quantity, Decimal("3"))
        self.assertEqual(self.new.quantity, Decimal("5"))

    def test_internal_issue_rejects_expired_at_document_date(self):
        with self.assertRaises(ValueError) as ctx:
            consume_tracked_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("7"),
                on_date=TODAY,
            )
        self.assertIn("غير كاف", str(ctx.exception))
        self.old.refresh_from_db()
        self.assertEqual(self.old.quantity, Decimal("5"))
