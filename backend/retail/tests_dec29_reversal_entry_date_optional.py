"""تاريخ عكس اختياري لدوال العكس: يُمرَّر فيسري على القيد وحركة المخزون.

`reverse_purchase_return` و`reverse_goods_receipt` و`reverse_stock_transfer`
لم تكن تقبل تاريخ عكس أصلًا، فكانت ترحّل دايمًا بتاريخ اليوم. الآن تقبل
`entry_date` اختياريًا، وبلا تمريره يبقى السلوك القديم كما هو.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_goods_receipt, reverse_goods_receipt
from purchasing.tests import make_company
from retail.costing import receive_stock
from retail.models import Product, StockMovement, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer, reverse_stock_transfer


class ReversalEntryDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد تاريخ", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تاريخ",
            sku="REV-DATE-OPT",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
        )
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع تاريخ", is_main=False)

    def setUp(self):
        self.product.refresh_from_db()

    def test_goods_receipt_reversal_uses_the_given_date(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-DATE-1",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal("5"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-DATE-1",
            receipt_date=self.today,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=self.product,
            received_quantity=Decimal("5"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        reversal_date = datetime.date(2026, 2, 20)

        reverse_goods_receipt(grn, user=self.user, entry_date=reversal_date)

        movements = StockMovement.objects.filter(
            company=self.company, source_type="goods_receipt_reverse"
        ) | StockMovement.objects.filter(company=self.company, source_type="goods_receipt_line_reverse")
        self.assertTrue(movements.exists())
        self.assertEqual({row.movement_date for row in movements}, {reversal_date})
        grn.refresh_from_db()
        self.assertEqual(grn.reversal_entry.entry_date, reversal_date)

    def test_transfer_reversal_uses_the_given_date(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="rev-date-opt",
        )
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number="TRF-DATE-1",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("2"))
        post_stock_transfer(transfer, created_by=self.user)
        reversal_date = datetime.date(2026, 2, 20)

        reversal = reverse_stock_transfer(transfer, created_by=self.user, reason="تاريخ", entry_date=reversal_date)

        self.assertEqual(reversal.transfer_date, reversal_date)
        movements = StockMovement.objects.filter(company=self.company, source_type="stock_transfer")
        self.assertIn(reversal_date, {row.movement_date for row in movements})
