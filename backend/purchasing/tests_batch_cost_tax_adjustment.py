"""fixes13-H: تكلفة التشغيلة تُحدَّث عند رسملة ضريبة غير قابلة
بفاتورة لاحقة للاستلام، فلا يبقى فرق جردها على تكلفة الاستلام.

سيناريو: استلام إذن 10×100 تشغيلة B1، فاتورة بضريبة غير قابلة
100 تُرسمل على المخزون (10/وحدة) — تكلفة B1 تصبح 110، وتشغيلة
أخرى B2 لا تُمسّ، وفرق جرد نقص وحدتين من B1 = ‎-220 لا ‎-200.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, ProductBatch, StockCountLine, StockCountSession
from retail.services import count_session_variances
from retail.tracking import receive_batch
from tax.services import seed_tax_codes


class BatchCostTaxAdjustmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        codes = {c.code: c for c in seed_tax_codes(cls.company)}
        cls.code_sched = codes["VAT-5-SCHEDULE"]  # غير قابلة للاسترداد

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()

    def _scenario(self, sku, method):
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tracking_mode="BATCH",
        )
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{sku}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-{sku}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            batch_number="B1",
        )
        post_goods_receipt(grn, user=self.user)
        batch_b1 = ProductBatch.objects.get(
            company=self.company, branch=self.branch, product=product, batch_number="B1"
        )
        self.assertEqual(batch_b1.unit_cost, Decimal("100"))
        # تشغيلة أخرى لنفس المنتج — لا يجب أن يمسّها تعديل ضريبة B1.
        batch_b2 = receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="B2",
            expiry_date=None,
            quantity=Decimal("5"),
            unit_cost=Decimal("200"),
        )
        inv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-{sku}",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=inv,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("10"),
            tax_code=self.code_sched,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(inv, user=self.user)
        batch_b1.refresh_from_db()
        batch_b2.refresh_from_db()
        # 100 ضريبة على 10 وحدات = +10/وحدة على B1 فقط.
        self.assertEqual(batch_b1.unit_cost, Decimal("110.0000"))
        self.assertEqual(batch_b2.unit_cost, Decimal("200.0000"))
        # فرق الجرد بعد الفاتورة بالتكلفة المعدّلة لا القديمة.
        session = StockCountSession.objects.create(
            company=self.company, branch=self.branch, number=f"CNT-{sku}", count_date=self.today
        )
        StockCountLine.objects.create(
            session=session,
            product=product,
            batch=batch_b1,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )
        rows = count_session_variances(session)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["unit_cost"], "110.0000")
        self.assertEqual(rows[0]["difference_value"], "-220.00")

    def test_fifo_batch_cost_raised_by_tax_invoice(self):
        self._scenario("BC13-FIFO", "FIFO")

    def test_avg_batch_cost_raised_by_tax_invoice(self):
        self._scenario("BC13-AVG", "AVG")
