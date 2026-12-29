"""عكس التحويل: طبقات التحويل نفسها، وكل الكمية ترجع بما فيها العجز.

العيب الأول (مراجعة أحمد): العكس كان يبني تحويلًا عكسيًا ويصرف من الوجهة
بـFIFO عام — يسحب أقدم طبقة (٨٠) ويترك طبقة التحويل (١٠٠): الكمية صح
والتكلفة غلط.

العيب الثاني: تحويل مشحون ١٠ ومستلم ٧ وأُغلق بعجز ٣ — العكس كان يرجّع ٧
فقط، والـ٣ تبقى معلقة في المخزن العابر بلا مستند يلمّها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import (
    post_stock_transfer,
    receive_stock_transfer,
    reverse_stock_transfer,
    ship_stock_transfer,
)
from retail.tests import make_company


class TransferReversalLayerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة طبقات", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )

    def _receive(self, product, branch, qty, cost):
        self._seq += 1
        receive_stock(
            company=self.company,
            branch=branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"tl-{self._seq}",
        )

    def _qty(self, branch, product):
        return sum((row.quantity for row in Stock.objects.filter(branch=branch, product=product)), Decimal("0"))

    def _value(self, branch, product):
        return sum((row.book_value for row in Stock.objects.filter(branch=branch, product=product)), Decimal("0"))

    def _transfer(self, product, qty, one_step=True):
        self._seq += 1
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-LAY-{self._seq}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(str(qty)))
        if one_step:
            post_stock_transfer(transfer, created_by=self.user)
        return transfer, line

    def test_reversal_consumes_the_transfer_layers_not_the_oldest(self):
        """الوجهة فيها ٥ بـ٨٠، والتحويل ٥ بـ١٠٠ ⇒ العكس يسحب الـ١٠٠."""
        product = self._product("TR-LAY-1")
        self._receive(product, self.branch, 5, 100)
        self._receive(product, self.branch2, 5, 80)

        transfer, _line = self._transfer(product, 5)
        self.assertEqual(self._qty(self.branch2, product), Decimal("10"))
        self.assertEqual(self._value(self.branch2, product), Decimal("900.00"))

        reverse_stock_transfer(transfer, created_by=self.user, reason="عكس")

        # المتبقي في الوجهة: ٥ وحدات بتكلفة ٨٠ كما كانت قبل التحويل.
        self.assertEqual(self._qty(self.branch2, product), Decimal("5"))
        self.assertEqual(self._value(self.branch2, product), Decimal("400.00"), "العكس سحب طبقة قديمة بدل طبقة التحويل")
        layers = list(
            StockCostLayer.objects.filter(branch=self.branch2, product=product, quantity__gt=0).order_by("id")
        )
        self.assertEqual([(layer.quantity, layer.unit_cost) for layer in layers], [(Decimal("5"), Decimal("80.00"))])
        # والمصدر استرجع ٥ بتكلفتها.
        self.assertEqual(self._qty(self.branch, product), Decimal("5"))
        self.assertEqual(self._value(self.branch, product), Decimal("500.00"))

    def test_reversal_returns_the_shortfall_from_the_transit_warehouse(self):
        """١٠ مشحونة، ٧ مستلمة، عجز ٣: العكس يرجّع الـ١٠ كلهم للمصدر."""
        product = self._product("TR-LAY-2")
        self._receive(product, self.branch, 10, 100)
        transfer, line = self._transfer(product, 10, one_step=False)
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "7"}],
            receipt_date=self.today,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED_WITH_DISCREPANCY)
        self.assertEqual(self._qty(self.branch2, product), Decimal("7"))

        reverse_stock_transfer(transfer, created_by=self.user, reason="عكس التحويل بعجز")

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.REVERSED)
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"), "بضاعة بقيت في الوجهة")
        self.assertEqual(self._qty(self.branch, product), Decimal("10"), "الكمية لم ترجع كاملة للمصدر")
        transit_qty = sum(
            (
                row.quantity
                for row in Stock.objects.filter(branch=self.branch, warehouse_id=transfer.transit_warehouse_id)
            ),
            Decimal("0"),
        )
        self.assertEqual(transit_qty, Decimal("0"), "بضاعة عالقة في المخزن العابر")
        self.assertEqual(self._value(self.branch, product), Decimal("1000.00"))
        control = get_account(self.company, "1200")
        net = sum((row.debit - row.credit for row in control.journal_lines.all()), Decimal("0"))
        self.assertEqual(net, Decimal("1000.00"), "رصيد 1200 لا يطابق قيمة المخزون")
