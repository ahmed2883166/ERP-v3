"""CAR-11 (منخفض): سيريال التحويل المشحون يتبع فرع الوجهة.

عند الشحن تنتقل الكمية إلى مخزن عبور فرع الوجهة، بينما السيريال كان يبقى
في فرع المصدر — فتنقسم تقارير الفرعين بين مخزون في فرع وسيريال في آخر،
ويظهر ذلك صريحًا في تحويل عابر لرأس السنة.
"""

from decimal import Decimal

from retail.models import ProductSerial, Stock, StockTransfer

from .tests_fixes14_transfer import WarehouseTransferScenarioTests


class SerialFollowsTransitBranchTests(WarehouseTransferScenarioTests):
    def test_serial_moves_to_destination_branch_when_shipped(self):
        product = self._serial_product()
        transfer, _line = self._transfer(product, 2, serial_numbers=["S1", "S2"])
        from retail.services import ship_stock_transfer

        ship_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.IN_TRANSIT)
        serial = ProductSerial.objects.get(serial_number="S1")
        self.assertEqual(serial.status, ProductSerial.Status.IN_TRANSIT)
        # الكمية في مخزن عبور فرع الوجهة، والسيريال في فرع الوجهة نفسه.
        in_transit = Stock.objects.get(branch=self.branch2, warehouse=transfer.transit_warehouse, product=product)
        self.assertEqual(in_transit.quantity, Decimal("2.000"))
        self.assertEqual(serial.branch_id, self.branch2.pk)
        # ولا سيريال «في الطريق» بفرع المصدر.
        self.assertFalse(
            ProductSerial.objects.filter(branch=self.branch, status=ProductSerial.Status.IN_TRANSIT).exists()
        )

    def test_receive_keeps_serial_in_destination_branch(self):
        from retail.services import receive_stock_transfer, ship_stock_transfer

        product = self._serial_product()
        transfer, line = self._transfer(product, 2, serial_numbers=["S1", "S2"])
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "2", "serial_numbers": ["S1", "S2"]}],
            receipt_date=self.today,
            created_by=self.user,
        )
        for number in ("S1", "S2"):
            serial = ProductSerial.objects.get(serial_number=number)
            self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)
            self.assertEqual(serial.branch_id, self.branch2.pk)
