"""بند M-089 — عكس تحويل مخزون مرحّل/مستلم بمستند مربوط بالأصل.

التحويل المرحّل كان يُعالج بتحويل يدوي معاكس بلا ارتباط. الآن reverse
ينشئ تحويلًا بالاتجاه المعاكس بنفس البنود والتشغيلات ويرحّله، فترجع
الكمية والقيد معًا، ويُرفض: مسودة، في الطريق، مستلم جزئيًا، معكوس
سابقًا، أو بلا سبب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.costing import receive_stock
from retail.models import Product, Stock, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer, reverse_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


class StockTransferReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="TRV-A", name="المصدر", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="TRV-B", name="الوجهة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="TRV-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="TRV",
            warehouse=self.wh_a,
        )

    def _quantity(self, warehouse):
        row = Stock.objects.filter(company=self.company, branch=self.branch, product=self.product, warehouse=warehouse)
        return row.first().quantity if row.first() else Decimal("0")

    def _transfer(self, number="TRF-REV-1"):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number=number,
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("4"))
        post_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        return transfer

    def test_reversal_moves_stock_back_and_links_original(self):
        transfer = self._transfer()
        self.assertEqual(self._quantity(self.wh_a), Decimal("6"))
        self.assertEqual(self._quantity(self.wh_b), Decimal("4"))
        reversal = reverse_stock_transfer(transfer, reason="تحويل بالخطأ", created_by=self.user)
        reversal.refresh_from_db()
        self.assertEqual(reversal.reverses_id, transfer.pk)
        self.assertEqual(self._quantity(self.wh_a), Decimal("10"))
        self.assertEqual(self._quantity(self.wh_b), Decimal("0"))
        # تحويل داخل الفرع نفسه لا يولّد قيد 1200 (إجمالي الفرع لا يتغير)؛
        # الأثر المخزوني هو الدليل هنا.

    def test_draft_transfer_cannot_be_reversed(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="TRF-REV-2",
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        with self.assertRaisesMessage(ValueError, "لا يُعكس"):
            reverse_stock_transfer(transfer, reason="خطأ", created_by=self.user)

    def test_double_reversal_is_rejected(self):
        transfer = self._transfer("TRF-REV-3")
        reverse_stock_transfer(transfer, reason="خطأ", created_by=self.user)
        with self.assertRaisesMessage(ValueError, "معكوس بالفعل"):
            reverse_stock_transfer(transfer, reason="مرة تانية", created_by=self.user)

    def test_api_returns_the_reversal(self):
        transfer = self._transfer("TRF-REV-4")
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/retail/transfers/{transfer.pk}/reverse/", {"reason": "خطأ"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._quantity(self.wh_a), Decimal("10"))
