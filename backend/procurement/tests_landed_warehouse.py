"""تكاليف إضافية على فاتورة إذن استلام وبمخازن متعددة.

- FIFO: الطبقة مصدرها بند إذن الاستلام في مخزن الإذن، لا بند
  الفاتورة — وكانت التكلفة تذهب كلها لتكلفة المبيعات.
- AVG: المتوسط والكمية المتبقية من صف مخزن الاستلام بعينه، لا
  أول صف مخزون للمنتج في الفرع.
- التشغيلة: تكلفة وحدتها ترتفع بالتكلفة الإضافية فيُقيَّم عجز
  جردها بالتكلفة الكاملة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost, reverse_landed_cost
from procurement.tests import make_company
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product, ProductBatch, Stock, StockCostLayer, StockCountLine, StockCountSession
from retail.services import count_session_variances
from warehouses.models import Warehouse


class LandedWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-B", name="مخزن ب", is_default=False
        )
        cls.seq = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def _product(self, sku, method="FIFO", tracking="NONE"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tracking_mode=tracking,
        )

    def _grn_invoice(self, product, *, received="10", invoiced="10", warehouse=None, batch_number=""):
        """أمر + إذن استلام مرحّل + فاتورة مرتبطة مرحّلة."""
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            quantity=Decimal(received),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=warehouse or self.wh_b,
            number=f"GRN-{self.seq}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(received),
            unit_cost=Decimal("100"),
            batch_number=batch_number,
            expiry_date=self.today + datetime.timedelta(days=365) if batch_number else None,
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-{self.seq}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal(invoiced),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
            batch_number=batch_number,
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, grl

    def _landed(self, invoice, amount="100"):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-{self.seq}",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return post_landed_cost(doc, user=self.user)

    def _journal(self, doc, code):
        lines = doc.journal_entry.lines.filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def test_fifo_grn_layer_in_receipt_warehouse_raised(self):
        product = self._product("FIFO-GRN")
        # رصيد أقدم في مخزن آخر للمنتج نفسه لا يُمسّ.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("40"),
            source_type="opening",
            source_id="a",
            warehouse=self.wh_a,
        )
        invoice, grl = self._grn_invoice(product)
        doc = self._landed(invoice, "100")

        layer_b = StockCostLayer.objects.get(source_type="goods_receipt_line", source_id=str(grl.pk))
        self.assertEqual(layer_b.warehouse_id, self.wh_b.pk)
        self.assertEqual(layer_b.unit_cost, Decimal("110.0000"))
        layer_a = StockCostLayer.objects.get(warehouse=self.wh_a, product=product)
        self.assertEqual(layer_a.unit_cost, Decimal("40.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("1100.00"))
        # كل التكلفة مخزون — لا شيء لتكلفة المبيعات.
        self.assertEqual(self._journal(doc, "1200"), Decimal("100"))
        self.assertEqual(self._journal(doc, "5000"), Decimal("0"))
        alloc = doc.allocations.get()
        self.assertEqual(alloc.warehouse_id, self.wh_b.pk)
        self.assertEqual(alloc.remaining_quantity, Decimal("10"))
        self.assertEqual(alloc.consumed_quantity, Decimal("0"))

        reverse_landed_cost(doc, user=self.user)
        layer_b.refresh_from_db()
        self.assertEqual(layer_b.unit_cost, Decimal("100.0000"))

    def test_fifo_partial_invoicing_splits_layer(self):
        product = self._product("FIFO-PART")
        invoice, grl = self._grn_invoice(product, received="10", invoiced="6")
        doc = self._landed(invoice, "60")

        layers = list(
            StockCostLayer.objects.filter(source_type="goods_receipt_line", source_id=str(grl.pk)).order_by("unit_cost")
        )
        # المفوتر 6 ارتفع وحده؛ غير المفوتر 4 بقي بتكلفة الاستلام.
        self.assertEqual(
            [(layer.quantity, layer.unit_cost) for layer in layers],
            [
                (Decimal("4.000"), Decimal("100.0000")),
                (Decimal("6.000"), Decimal("110.0000")),
            ],
        )
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("1060.00"))
        self.assertEqual(self._journal(doc, "1200"), Decimal("60"))
        self.assertEqual(self._journal(doc, "5000"), Decimal("0"))

        reverse_landed_cost(doc, user=self.user)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("1000.00"))

    def test_avg_multi_warehouse_only_receipt_warehouse(self):
        product = self._product("AVG-WH", method="AVG")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="opening",
            source_id="a",
            warehouse=self.wh_a,
        )
        invoice, _grl = self._grn_invoice(product)
        # صرف 4 من مخزن الاستلام قبل التكلفة: المتبقي 6 منه وحده.
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("4"),
            source_type="test",
            source_id="sale",
            warehouse=self.wh_b,
        )
        doc = self._landed(invoice, "100")

        stock_a = Stock.objects.get(warehouse=self.wh_a, product=product)
        stock_b = Stock.objects.get(warehouse=self.wh_b, product=product)
        self.assertEqual(stock_a.average_cost, Decimal("50.0000"))
        self.assertEqual(stock_b.average_cost, Decimal("110.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("660.00"))
        # 6 متبقية × 10 مخزون، و4 مصروفة × 10 تكلفة مبيعات.
        self.assertEqual(self._journal(doc, "1200"), Decimal("60"))
        self.assertEqual(self._journal(doc, "5000"), Decimal("40"))
        alloc = doc.allocations.get()
        self.assertEqual(alloc.warehouse_id, self.wh_b.pk)
        self.assertEqual(alloc.remaining_quantity, Decimal("6"))

        reverse_landed_cost(doc, user=self.user)
        stock_a.refresh_from_db()
        stock_b.refresh_from_db()
        self.assertEqual(stock_a.average_cost, Decimal("50.0000"))
        self.assertEqual(stock_b.average_cost, Decimal("100.0000"))

    def test_batch_cost_raised_and_count_shortage_valued_at_full_cost(self):
        product = self._product("BATCH-LC", tracking="BATCH")
        invoice, _grl = self._grn_invoice(product, batch_number="LOT-1")
        batch = ProductBatch.objects.get(product=product, batch_number="LOT-1")
        self.assertEqual(batch.unit_cost, Decimal("100.0000"))

        doc = self._landed(invoice, "100")
        batch.refresh_from_db()
        self.assertEqual(batch.unit_cost, Decimal("110.0000"))
        alloc = doc.allocations.get()
        self.assertEqual(alloc.batch_number, "LOT-1")
        self.assertEqual(alloc.batch_unit_delta, Decimal("10.0000"))

        # عجز جرد وحدة واحدة يُقيَّم 110 لا 100.
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number="CNT-1",
            count_date=self.today,
            status=StockCountSession.Status.REVIEW,
        )
        StockCountLine.objects.create(
            session=session,
            product=product,
            batch=batch,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("9"),
        )
        rows = count_session_variances(session)
        self.assertEqual(rows[0]["unit_cost"], "110.0000")
        self.assertEqual(rows[0]["difference_value"], "-110.00")

        reverse_landed_cost(doc, user=self.user)
        batch.refresh_from_db()
        self.assertEqual(batch.unit_cost, Decimal("100.0000"))
