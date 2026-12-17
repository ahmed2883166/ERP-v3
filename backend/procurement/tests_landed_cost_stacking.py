"""عكس تكلفة إضافية ومستند آخر لسه مرحّل على نفس الطبقة/المتوسط.

بند ٦ (مراجعة أحمد، ١٥/١٢/٢٠٢٦): عكس مستند تكاليف إضافية كان يعيد
تكلفة الوحدة إلى القيمة المحفوظة قبله (old_unit_cost) بدل طرح نصيبه
هو، فيمحو تعديل مستند لاحق لا يزال مرحّلًا: قيمة المخزون تصير 1,000
بدل 1,100 بينما قيد المستند التاني لسه مثبت على 1200.

الإصلاح: العكس يطرح فرق المستند نفسه (new − old) فيبقى أثر اللاحق،
وعكس المستندين بأي ترتيب ينتهي إلى القيمة الأصلية ويطابق 1200.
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
from retail.costing import stock_value
from retail.models import Product, Stock, StockCostLayer
from warehouses.models import Warehouse


class LandedCostStackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-S", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _product(self, sku, method):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tracking_mode=Product.TrackingMode.NONE,
        )

    def _grn_invoice(self, product):
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-S{self.seq}",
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
            warehouse=self.wh,
            number=f"GRN-S{self.seq}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-S{self.seq}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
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
            number=f"LC-S{self.seq}",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return post_landed_cost(doc, user=self.user)

    def test_fifo_reversing_first_document_keeps_the_second(self):
        product = self._product("STK-F", "FIFO")
        invoice, grl = self._grn_invoice(product)
        first = self._landed(invoice, "100")
        second = self._landed(invoice, "100")
        layer = StockCostLayer.objects.get(source_type="goods_receipt_line", source_id=str(grl.pk))
        self.assertEqual(layer.unit_cost, Decimal("120.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1200.00"))

        reverse_landed_cost(first, user=self.user)
        layer.refresh_from_db()
        # قبل الإصلاح: 100.0000 (أثر المستند التاني يُمحى) والقيمة 1000.
        self.assertEqual(layer.unit_cost, Decimal("110.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1100.00"))

        reverse_landed_cost(second, user=self.user)
        layer.refresh_from_db()
        self.assertEqual(layer.unit_cost, Decimal("100.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))

    def test_fifo_reversing_in_opposite_order_ends_the_same(self):
        product = self._product("STK-R", "FIFO")
        invoice, grl = self._grn_invoice(product)
        first = self._landed(invoice, "100")
        second = self._landed(invoice, "100")
        reverse_landed_cost(second, user=self.user)
        layer = StockCostLayer.objects.get(source_type="goods_receipt_line", source_id=str(grl.pk))
        self.assertEqual(layer.unit_cost, Decimal("110.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1100.00"))
        reverse_landed_cost(first, user=self.user)
        layer.refresh_from_db()
        self.assertEqual(layer.unit_cost, Decimal("100.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))

    def test_avg_reversing_first_document_keeps_the_second(self):
        product = self._product("STK-A", "AVG")
        invoice, _grl = self._grn_invoice(product)
        first = self._landed(invoice, "100")
        second = self._landed(invoice, "100")
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.wh)
        self.assertEqual(stock.average_cost, Decimal("120.0000"))
        reverse_landed_cost(first, user=self.user)
        stock.refresh_from_db()
        # قبل الإصلاح: 100.0000 بدل 110.
        self.assertEqual(stock.average_cost, Decimal("110.0000"))
        reverse_landed_cost(second, user=self.user)
        stock.refresh_from_db()
        self.assertEqual(stock.average_cost, Decimal("100.0000"))
