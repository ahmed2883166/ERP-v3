"""مرتجع مورّد لا يُخرج تشغيلة أو سيريال استُلم على فاتورة مورّد آخر.

التشغيلة والسيريال رصيد فرع: تمرير رقم تشغيلة (أو سيريال) استُلم على
فاتورة مورد آخر كان يُنقص رصيدها ويُعلّم السيريال «مرتجعًا للمورّد»،
فيخرج من مخزون المورد الأول ويُخفَّض من ذمة المورد الثاني بلا بضاعة
تعود إليه. الحارس قبل أي حركة مخزون: المرتجع يعيد ما استُلم على بند
الفاتورة المرتبط نفسه.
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
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from retail.models import Product, ProductBatch, ProductSerial, Stock


class ReturnTrackingScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier_a = create_supplier_with_opening(company=cls.company, name="مورّد أ", opening_balance=0)
        cls.supplier_b = create_supplier_with_opening(company=cls.company, name="مورّد ب", opening_balance=0)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier_a.refresh_from_db()
        self.supplier_b.refresh_from_db()

    def _purchase(self, *, sku, supplier, tag, tracking_mode, batch_number="", serials=None, quantity="4"):
        """فاتورة شراء بإذن استلام لصنف متتبع — تعيد (الفاتورة، بندها)."""
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tracking_mode=tracking_mode,
        )
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PO-{tag}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal(quantity), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_order=order,
            number=f"GRN-{tag}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            batch_number=batch_number,
            serial_numbers=list(serials or []),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PI-{tag}",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
            goods_receipt_line=grl,
        )
        post_purchase_invoice(invoice, user=self.user)
        return product, invoice, line

    def _return(self, *, invoice, line, tag, batch=None, serials=None):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=invoice.supplier,
            purchase_invoice=invoice,
            number=f"PR-{tag}",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=line.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            invoice_line=line,
            batch=batch,
            serial_numbers=list(serials or []),
        )
        return pr

    def test_batch_from_another_supplier_receipt_is_rejected(self):
        product, invoice_a, line_a = self._purchase(
            sku="TRK-BATCH-1", supplier=self.supplier_a, tag="A", tracking_mode="BATCH", batch_number="B-A"
        )
        _, _, line_b = self._purchase(
            sku="TRK-BATCH-2", supplier=self.supplier_b, tag="B", tracking_mode="BATCH", batch_number="B-B"
        )
        # تشغيلة المورّد ب على فاتورة المورّد أ — لا.
        foreign_batch = ProductBatch.objects.get(
            company=self.company, branch=self.branch, product=line_b.product, batch_number="B-B"
        )
        own_batch = ProductBatch.objects.get(
            company=self.company, branch=self.branch, product=product, batch_number="B-A"
        )
        pr = self._return(invoice=invoice_a, line=line_a, tag="BATCH", batch=foreign_batch)
        with self.assertRaisesMessage(ValueError, "لا تخص استلام بند فاتورة الشراء"):
            post_purchase_return(pr, user=self.user)
        # لا حركة ولا قيد: الرصيدان كما هما والحالة مسودة.
        pr.refresh_from_db()
        own_batch.refresh_from_db()
        foreign_batch.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertIsNone(pr.journal_entry_id)
        self.assertEqual(own_batch.quantity, Decimal("4"))
        self.assertEqual(foreign_batch.quantity, Decimal("4"))
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse__isnull=True)
        self.assertEqual(stock.quantity, Decimal("4"))

        # تشغيلتها هي تُقبل ويُرحَّل القيد.
        pr_ok = self._return(invoice=invoice_a, line=line_a, tag="BATCH-OK", batch=own_batch)
        post_purchase_return(pr_ok, user=self.user)
        pr_ok.refresh_from_db()
        own_batch.refresh_from_db()
        self.assertEqual(pr_ok.status, PurchaseReturn.Status.POSTED)
        self.assertEqual(own_batch.quantity, Decimal("3"))

    def test_serial_from_another_supplier_receipt_is_rejected(self):
        product, invoice_a, line_a = self._purchase(
            sku="TRK-SER-1",
            supplier=self.supplier_a,
            tag="SA",
            tracking_mode="SERIAL",
            serials=["SN-A1", "SN-A2"],
            quantity="2",
        )
        self._purchase(
            sku="TRK-SER-2",
            supplier=self.supplier_b,
            tag="SB",
            tracking_mode="SERIAL",
            serials=["SN-B1", "SN-B2"],
            quantity="2",
        )
        foreign_serial = ProductSerial.objects.get(company=self.company, serial_number="SN-B1")
        pr = self._return(invoice=invoice_a, line=line_a, tag="SER", serials=["SN-B1"])
        with self.assertRaisesMessage(ValueError, "لم يُستلم على بند فاتورة الشراء"):
            post_purchase_return(pr, user=self.user)
        foreign_serial.refresh_from_db()
        self.assertEqual(foreign_serial.status, ProductSerial.Status.AVAILABLE)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse__isnull=True)
        self.assertEqual(stock.quantity, Decimal("2"))

        # سيريال الفاتورة نفسها يُقبل ويُعلَّم مرتجعًا للمورّد.
        pr_ok = self._return(invoice=invoice_a, line=line_a, tag="SER-OK", serials=["SN-A1"])
        post_purchase_return(pr_ok, user=self.user)
        own = ProductSerial.objects.get(company=self.company, serial_number="SN-A1")
        self.assertEqual(own.status, ProductSerial.Status.RETURNED)
