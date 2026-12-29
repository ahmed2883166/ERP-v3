"""حارس هجرة 0083 — ترحيل تاريخ حركة التحويلات القديمة من تاريخ مستندها.

الهجرة كانت متجرَّبة يدويًا فقط؛ هذا التست يثبّتها: حركة تحويل قديمة بلا
`movement_date` تُملأ بتاريخ مستندها (تحويل مخزون / استلام تحويل / تحويل
مخازن)، والحركة التي لها تاريخ لا تُلمس.
"""

import datetime
import importlib
from decimal import Decimal

from django.apps import apps as django_apps
from django.test import TestCase

from core.models import Branch
from retail.models import Product, StockTransfer, StockMovement
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer


class BackfillTransferMovementDatesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BF1", name="مخزن أول", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company, name="صنف هجرة", sku="BF-1", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )

    def _movement(self, **kwargs):
        return StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.wh1,
            quantity=Decimal("1"),
            unit_cost=Decimal("10"),
            **kwargs,
        )

    def test_backfill_fills_dates_from_the_documents_and_keeps_existing_ones(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_warehouse=self.wh1,
            transfer_date=datetime.date(2020, 5, 10),
            number="TRF-OLD-1",
        )
        movement = self._movement(
            kind=StockMovement.Kind.TRANSFER_OUT, source_type="stock_transfer", source_id=transfer.number
        )
        kept = self._movement(
            kind=StockMovement.Kind.SALE,
            source_type="sales_invoice",
            source_id="INV-1",
            movement_date=datetime.date(2021, 1, 1),
        )
        warehouse_transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh1,
            to_warehouse=self.wh1,
            transfer_date=datetime.date(2020, 6, 1),
            number="WT-OLD-1",
        )
        warehouse_movement = self._movement(
            kind=StockMovement.Kind.TRANSFER_OUT, source_type="warehouse_transfer", source_id=warehouse_transfer.number
        )

        migration = importlib.import_module("retail.migrations.0083_backfill_transfer_movement_dates")
        migration.forwards(django_apps, None)

        movement.refresh_from_db()
        kept.refresh_from_db()
        warehouse_movement.refresh_from_db()
        self.assertEqual(movement.movement_date, datetime.date(2020, 5, 10))
        self.assertEqual(warehouse_movement.movement_date, datetime.date(2020, 6, 1))
        self.assertEqual(kept.movement_date, datetime.date(2021, 1, 1))
