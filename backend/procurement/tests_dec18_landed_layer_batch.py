"""بند وكيل C — مستند تكاليف إضافية يفصل طبقة استلام فيها كمية غير مفوترة.

كانت الطبقة المنفصلة تُنشأ بلا تشغيلة وبلا تاريخ استلام: فطبقات البند
غير موسومة، وصرف التشغيلة لا يجد تكلفتها فيأخذها من تشغيلة أخرى،
وترتيب FIFO يخرج من تاريخ المستند. الاختبار يثبت أن التفصيل الجديد
يحمل تشغيلة الأصل وتاريخ استلامه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost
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
from retail.models import Product, ProductBatch, StockCostLayer
from warehouses.models import Warehouse


class LandedCostLayerBatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-LB", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _batch_product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _grn(self, product, *, received="10", invoiced="6", batch_number="LB-1"):
        """إذن استلام 10 ثم فاتورة بـ6 فقط: الطبقة 10 والبند المفوتر 6."""
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-LB{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal(received), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh,
            number=f"GRN-LB{self.seq}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(received),
            unit_cost=Decimal("100"),
            batch_number=batch_number,
            expiry_date=self.today + datetime.timedelta(days=180),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-LB{self.seq}",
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

    def _landed(self, invoice, amount="60"):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-LB{self.seq}",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return post_landed_cost(doc, user=self.user)

    def test_split_layer_keeps_the_original_batch_and_receipt_date(self):
        product = self._batch_product("LB-BATCH-1")
        invoice, grl = self._grn(product)
        batch = ProductBatch.objects.get(company=self.company, product=product, batch_number="LB-1")
        original = StockCostLayer.objects.get(
            company=self.company, product=product, source_type="goods_receipt_line", source_id=str(grl.pk)
        )
        self.assertEqual(original.batch_id, batch.pk)
        self.assertEqual(original.received_date, self.today)

        self._landed(invoice)

        layers = list(
            StockCostLayer.objects.filter(
                company=self.company, product=product, source_type="goods_receipt_line", source_id=str(grl.pk)
            ).order_by("id")
        )
        self.assertEqual(len(layers), 2)
        self.assertEqual([layer.batch_id for layer in layers], [batch.pk, batch.pk])
        self.assertEqual([layer.received_date for layer in layers], [self.today, self.today])
        # الكمية كلها محفوظة: 6 مفوترة بسعر جديد + 4 كما هي.
        self.assertEqual(sum(layer.quantity for layer in layers), Decimal("10.000"))
        self.assertEqual(sorted(layer.unit_cost for layer in layers), sorted([original.unit_cost, Decimal("110.0000")]))
