"""سيارات 11 / NCAR-2 (دفعة 4): فرع سجل السيارة يتبع التحويل.

السيريال كان ينتقل لفرع الوجهة عند الشحن/الاستلام/النقل المباشر
و``Vehicle.branch`` يبقى في فرع المصدر، فيرفض حارس البيع بيعها
من فاتورة الوجهة «مسجلة في فرع آخر».
"""

from cartrade.models import Vehicle
from retail.services import post_stock_transfer, receive_stock_transfer, ship_stock_transfer

from .tests_fixes14_transfer import WarehouseTransferScenarioTests


class VehicleBranchFollowsTransferTests(WarehouseTransferScenarioTests):
    def _vehicle(self, product, chassis):
        return Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            chassis_number=chassis,
            make="Mercedes",
            model_name="Actros",
        )

    def test_shipped_then_received_vehicle_moves_branch(self):
        product = self._serial_product()
        vehicle = self._vehicle(product, "S1")
        transfer, line = self._transfer(product, 2, serial_numbers=["S1", "S2"])

        ship_stock_transfer(transfer, created_by=self.user)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.branch_id, self.branch2.pk)

        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "2", "serial_numbers": ["S1", "S2"]}],
            receipt_date=self.today,
            created_by=self.user,
        )
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.branch_id, self.branch2.pk)
        self.assertEqual(vehicle.status, Vehicle.Status.AVAILABLE)

    def test_one_step_transfer_moves_vehicle_branch(self):
        product = self._serial_product()
        vehicle = self._vehicle(product, "S1")
        transfer, _line = self._transfer(product, 1, serial_numbers=["S1"])

        post_stock_transfer(transfer, created_by=self.user)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.branch_id, self.branch2.pk)

    def test_sold_vehicle_record_is_not_moved(self):
        product = self._serial_product()
        vehicle = self._vehicle(product, "S1")
        vehicle.status = Vehicle.Status.SOLD
        vehicle.save(update_fields=["status"])
        transfer, _line = self._transfer(product, 1, serial_numbers=["S1"])

        post_stock_transfer(transfer, created_by=self.user)
        vehicle.refresh_from_db()
        # سجل مباع تاريخي — لا يُنقل فرعه ولو تحرك سيرياله (كسر NCAR-1 منفصل).
        self.assertEqual(vehicle.branch_id, self.branch.pk)
