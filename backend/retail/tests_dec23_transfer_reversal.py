"""بند ٩ جزئي (جرد ٢٣ ديسمبر) — لا عكس مربوط لتحويل الفرع.

التحويل المرحّل/المستلم كان بلا `reversal_of` وبلا نقطة عكس: تصحيحه
يستلزم تحويلًا يدويًا معاكسًا بلا رابط ولا منع تكرار. العكس الآن مستند
مستقل يشير للأصل، والأصل يصير REVERSED فلا يُعكس مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, Stock, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer, receive_stock_transfer, reverse_stock_transfer, ship_stock_transfer
from retail.tests import make_company


class StockTransferReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة عكس", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def _product(self, sku="D23-REV"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )

    def _receive(self, product, qty, cost):
        self._seq += 1
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"rev-{self._seq}",
        )

    def _transfer(self, product, qty, one_step=True):
        self._seq += 1
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-REV-{self._seq}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(str(qty)))
        if one_step:
            post_stock_transfer(transfer, created_by=self.user)
        return transfer, line

    def _qty(self, branch, product):
        rows = Stock.objects.filter(branch=branch, product=product)
        return sum((row.quantity for row in rows), Decimal("0"))

    def test_reversing_a_posted_transfer_returns_the_goods(self):
        product = self._product()
        self._receive(product, 10, 100)
        transfer, _line = self._transfer(product, 4)
        self.assertEqual(self._qty(self.branch2, product), Decimal("4"))

        reversal = reverse_stock_transfer(transfer, created_by=self.user, reason="تحويل خاطئ")

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.REVERSED)
        self.assertEqual(reversal.reversal_of_id, transfer.pk)
        self.assertEqual(reversal.status, StockTransfer.Status.POSTED)
        self.assertEqual(reversal.from_branch_id, self.branch2.pk)
        self.assertEqual(reversal.to_branch_id, self.branch.pk)
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"))
        self.assertEqual(self._qty(self.branch, product), Decimal("10"))
        self.assertEqual(self._qty(self.branch, product) + self._qty(self.branch2, product), Decimal("10"))

    def test_a_transfer_is_reversed_once(self):
        product = self._product("D23-REV-ONCE")
        self._receive(product, 10, 100)
        transfer, _line = self._transfer(product, 3)
        reverse_stock_transfer(transfer, created_by=self.user, reason="خطأ")
        with self.assertRaisesMessage(ValueError, "معكوس بالفعل"):
            reverse_stock_transfer(transfer, created_by=self.user, reason="مرة تانية")

    def test_reversal_requires_a_reason(self):
        product = self._product("D23-REV-REASON")
        self._receive(product, 10, 100)
        transfer, _line = self._transfer(product, 2)
        with self.assertRaisesMessage(ValueError, "سبب عكس التحويل"):
            reverse_stock_transfer(transfer, created_by=self.user, reason="  ")

    def test_in_transit_transfer_is_not_reversible(self):
        product = self._product("D23-REV-TRANSIT")
        self._receive(product, 10, 100)
        transfer, _line = self._transfer(product, 2, one_step=False)
        ship_stock_transfer(transfer, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "ما زال في الطريق"):
            reverse_stock_transfer(transfer, created_by=self.user, reason="خطأ")

    def test_received_transfer_reverses_only_the_received_quantity(self):
        product = self._product("D23-REV-PARTIAL")
        self._receive(product, 10, 100)
        transfer, line = self._transfer(product, 5, one_step=False)
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "5"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED)

        reverse_stock_transfer(transfer, created_by=self.user, reason="مرتجع للمصدر")

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.REVERSED)
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"))
        self.assertEqual(self._qty(self.branch, product), Decimal("10"))
