"""بند M-109 — تحويل المخازن يقبل المخزن العابر مصدرًا أو وجهة.

المخزن العابر مخصص للبضاعة في الطريق (تحويل شحن/استلام)؛ تحويل مخازن
منه أو إليه يحبس الكمية في العابر بلا مسار استلام. صار مرفوضًا برسالة
توجّه لمسار الشحن والاستلام.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer


class TransitWarehouseTransferTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.normal = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="TRN-N", name="مخزن عادي", is_default=True
        )
        self.transit = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="TRN-T", name="مخزن عابر", is_transit=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تحويل",
            sku="TRN-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _transfer(self, source, destination, number):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=source,
            to_warehouse=destination,
            number=number,
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("5"))
        return transfer

    def test_transit_destination_is_rejected(self):
        transfer = self._transfer(self.normal, self.transit, "WT-TRN-1")
        with self.assertRaisesMessage(ValueError, "المخزن العابر"):
            post_warehouse_transfer(transfer, created_by=self.user)

    def test_transit_source_is_rejected(self):
        transfer = self._transfer(self.transit, self.normal, "WT-TRN-2")
        with self.assertRaisesMessage(ValueError, "المخزن العابر"):
            post_warehouse_transfer(transfer, created_by=self.user)
