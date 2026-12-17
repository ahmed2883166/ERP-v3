"""تاريخ حركة المخزون من تاريخ المستند: ترتيب FIFO والتكلفة.

استلام مؤرخ في الماضي يُرحَّل متأخرًا يجب أن يُصرف قبل استلام أقدم منه
ترحيلًا وأحدث تاريخًا، وأن تظهر حركته بتاريخ مستنده. والمستند بلا تاريخ
يبقى على السلوك القديم: ترتيب وتاريخ الترحيل نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_goods_receipt
from reports.tests_stock_ledger import make_company
from retail.costing import consume_stock, receive_stock
from retail.models import Product, StockCostLayer, StockMovement


class DocumentMovementDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = timezone.localdate()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="أسمنت", sku="CEM-D", purchase_price=Decimal("100"), cost_method="FIFO"
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _receive_via_grn(self, suffix, receipt_date, unit_cost, quantity="10"):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{suffix}",
            order_date=receipt_date,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-{suffix}",
            receipt_date=receipt_date,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=self.product,
            received_quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
        )
        post_goods_receipt(grn, user=self.user)
        return grn

    def test_late_posted_backdated_receipt_keeps_document_date(self):
        old_date = self.today - datetime.timedelta(days=10)
        self._receive_via_grn("B", self.today, "200")
        self._receive_via_grn("A", old_date, "100")

        movement = StockMovement.objects.get(source_type="goods_receipt_line", unit_cost=Decimal("100.0000"))
        self.assertEqual(movement.movement_date, old_date)
        self.assertEqual(timezone.localtime(movement.created_at).date(), self.today)

    def test_fifo_consumes_oldest_document_first_even_if_posted_last(self):
        old_date = self.today - datetime.timedelta(days=10)
        # الأحدث تاريخًا يُرحَّل أولًا، ثم الأقدم تاريخًا يُرحَّل متأخرًا.
        self._receive_via_grn("B", self.today, "200")
        self._receive_via_grn("A", old_date, "100")

        cogs = consume_stock(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5"))

        # 5 × 100 (المستند الأقدم تاريخًا) لا 5 × 200.
        self.assertEqual(cogs, Decimal("500.00"))
        old_layer = StockCostLayer.objects.get(unit_cost=Decimal("100.0000"))
        self.assertEqual(old_layer.received_date, old_date)
        self.assertEqual(old_layer.quantity, Decimal("5.000"))

    def test_documents_without_date_keep_posting_order(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("200"),
        )
        self.assertTrue(StockMovement.objects.filter(movement_date__isnull=True).exists())
        self.assertTrue(StockCostLayer.objects.filter(received_date__isnull=True).exists())

        cogs = consume_stock(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5"))

        # بلا تاريخ مستند: الترتيب بالإنشاء كما كان — الطبقة الأولى (100) أولًا.
        self.assertEqual(cogs, Decimal("500.00"))
