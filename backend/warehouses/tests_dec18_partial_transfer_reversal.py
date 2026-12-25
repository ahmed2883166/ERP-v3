"""M-091 — إرجاع جزئي رسمي لتحويل: يعود من الطبقة المنقولة بترتيبها،
والباقي يفضل في المستند الأصلي، والجزء غير المستلم يظل في العابر."""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer


class PartialTransferReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.source = Warehouse.objects.create(company=self.company, branch=self.branch, code="P-SRC", name="مصدر")
        self.dest = Warehouse.objects.create(company=self.company, branch=self.branch, code="P-DST", name="وجهة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف جزئي",
            sku="PART-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            warehouse=self.source,
            created_by=self.user,
            movement_date=datetime.date(2026, 12, 1),
        )

    def _transfer(self, quantity, number):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.source,
            to_warehouse=self.dest,
            number=number,
            transfer_date=datetime.date(2026, 12, 18),
            created_by=self.user,
        )
        line = WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=quantity)
        return transfer, line

    def test_partial_reversal_returns_only_the_requested_quantity_from_the_moved_layer(self):
        transfer, line = self._transfer(Decimal("6"), "WT-PART-1")
        post_warehouse_transfer(transfer, created_by=self.user)

        reversal = reverse_warehouse_transfer(
            transfer, created_by=self.user, reason="إرجاع جزء", quantities={line.pk: Decimal("2")}
        )

        self.assertEqual(reversal.lines.get().quantity, Decimal("2"))
        self.assertEqual(reversal.lines.get().reverses_line_id, line.pk)
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.dest).quantity, Decimal("4")
        )
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.source).quantity, Decimal("6")
        )
        moved = StockCostLayer.objects.filter(
            company=self.company, product=self.product, warehouse=self.source, unit_cost=Decimal("100")
        )
        self.assertEqual(sum((layer.quantity for layer in moved), Decimal("0")), Decimal("6"))
        self.assertEqual(transfer.lines.get().source_layer_dates, transfer.lines.get().source_layer_dates)

    def test_second_partial_reversal_returns_the_rest_and_then_stops(self):
        transfer, line = self._transfer(Decimal("6"), "WT-PART-2")
        post_warehouse_transfer(transfer, created_by=self.user)
        reverse_warehouse_transfer(transfer, created_by=self.user, reason="جزء", quantities={line.pk: Decimal("2")})

        second = reverse_warehouse_transfer(transfer, created_by=self.user, reason="الباقي")

        self.assertEqual(second.lines.get().quantity, Decimal("4"))
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.dest).quantity, Decimal("0")
        )
        with self.assertRaisesMessage(ValueError, "معكوس بالكامل"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="زيادة")

    def test_partial_reversal_cannot_exceed_the_remaining_quantity(self):
        transfer, line = self._transfer(Decimal("6"), "WT-PART-3")
        post_warehouse_transfer(transfer, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ", quantities={line.pk: Decimal("9")})
