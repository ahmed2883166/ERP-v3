"""بند ٥ (جرد ٢٣ ديسمبر) — استلام التحويل يخلط طبقات الشحنات.

شحنتان لنفس الصنف في المخزن العابر معًا (تحويلان مشحونان)، والاستلام
بترتيب معاكس لترتيب الشحن: كان الاستلام يستهلك أقدم طبقة في العابر
(تكلفة الشحنة الأولى) بدل طبقات شحنته هو، فتخرج تكلفة الشحنة الثانية
في الوجهة بتكلفة الأولى. الاختبار يثبت أن كل استلام يأخذ تكلفته.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import receive_stock_transfer, ship_stock_transfer
from retail.tests import make_company


class TransferReceiptLayerSourceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة عابر", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def _product(self, sku, method="FIFO"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
        )

    def _receive(self, product, qty, cost, branch=None):
        self._seq += 1
        return receive_stock(
            company=self.company,
            branch=branch or self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"dec23-{self._seq}",
        )

    def _transfer(self, product, qty):
        self._seq += 1
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-D23-{self._seq}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(str(qty)))
        return transfer, line

    def _receive_all(self, transfer, line):
        return receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": str(line.quantity)}],
            receipt_date=self.today,
            created_by=self.user,
        )

    def _dest_layers(self, product):
        """طبقات الاستلام في فرع الوجهة (لا طبقات العابر)."""
        return list(
            StockCostLayer.objects.filter(
                company=self.company,
                branch=self.branch2,
                product=product,
                source_type="stock_transfer_receipt",
            ).order_by("id")
        )

    def test_receiving_the_second_shipment_first_keeps_its_own_cost(self):
        product = self._product("D23-FIFO")
        self._receive(product, 10, 100)
        self._receive(product, 10, 500)
        first, first_line = self._transfer(product, 10)
        second, second_line = self._transfer(product, 10)
        ship_stock_transfer(first, created_by=self.user)
        ship_stock_transfer(second, created_by=self.user)

        # الاستلام بالعكس: الشحنة الثانية أولًا.
        self._receive_all(second, second_line)
        second_cost = sum((layer.quantity * layer.unit_cost for layer in self._dest_layers(product)), Decimal("0"))
        self.assertEqual(second_cost, Decimal("5000"))

        self._receive_all(first, first_line)
        total_cost = sum((layer.quantity * layer.unit_cost for layer in self._dest_layers(product)), Decimal("0"))
        self.assertEqual(total_cost, Decimal("6000"))

    def test_receiving_the_second_shipment_first_keeps_its_own_cost_avg(self):
        """AVG: الشحنة تُقيَّم بمتوسط فرع المصدر لحظة شحنها، والاستلام
        يجب أن يأخذ متوسط شحنتها هي — لا أقدم طبقة في العابر."""
        product = self._product("D23-AVG", method="AVG")
        self._receive(product, 10, 100)
        first, first_line = self._transfer(product, 10)
        ship_stock_transfer(first, created_by=self.user)
        self._receive(product, 10, 500)
        second, second_line = self._transfer(product, 10)
        ship_stock_transfer(second, created_by=self.user)

        self._receive_all(second, second_line)
        second_cost = sum((layer.quantity * layer.unit_cost for layer in self._dest_layers(product)), Decimal("0"))
        self.assertEqual(second_cost, Decimal("5000"))

        self._receive_all(first, first_line)
        total_cost = sum((layer.quantity * layer.unit_cost for layer in self._dest_layers(product)), Decimal("0"))
        self.assertEqual(total_cost, Decimal("6000"))
