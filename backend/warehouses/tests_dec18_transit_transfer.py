"""بند M-109 — تحويل المخازن يقبل المخزن العابر مصدرًا أو وجهة.

المخزن العابر مخصص للبضاعة في الطريق (تحويل شحن/استلام)؛ تحويل مخازن
منه أو إليه يحبس الكمية في العابر بلا مسار استلام. صار مرفوضًا برسالة
توجّه لمسار الشحن والاستلام.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer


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

    def test_authorized_reverse_unwinds_a_posted_legacy_transfer_to_transit(self):
        original = self._transfer(self.normal, self.transit, "WT-LEGACY-1")
        original.status = WarehouseTransfer.Status.POSTED
        original.save(update_fields=["status"])
        original.lines.update(unit_cost=Decimal("10"))
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="warehouse_transfer",
            source_id=original.number,
            warehouse=self.transit,
        )
        reversed_doc = reverse_warehouse_transfer(original, created_by=self.user, reason="إخراج تحويل قديم من العابر")
        self.assertEqual(reversed_doc.reverses_id, original.pk)
        self.assertEqual(Stock.objects.get(product=self.product, warehouse=self.transit).quantity, Decimal("0"))
        self.assertEqual(Stock.objects.get(product=self.product, warehouse=self.normal).quantity, Decimal("5"))
        self.assertEqual(
            StockCostLayer.objects.get(warehouse=self.normal, product=self.product).unit_cost, Decimal("10")
        )
        with self.assertRaisesMessage(ValueError, "هذا المستند نفسه عكس"):
            reverse_warehouse_transfer(reversed_doc, created_by=self.user, reason="محاولة إنشاء رصيد عابر جديد")

    def test_linking_a_draft_to_a_legacy_document_does_not_bypass_the_transit_guard(self):
        original = self._transfer(self.normal, self.transit, "WT-LEGACY-2")
        original.status = WarehouseTransfer.Status.POSTED
        original.save(update_fields=["status"])
        linked = self._transfer(self.transit, self.normal, "WT-LINK-1")
        linked.reverses = original
        linked.save(update_fields=["reverses"])
        with self.assertRaisesMessage(ValueError, "المخزن العابر"):
            post_warehouse_transfer(linked, created_by=self.user)
