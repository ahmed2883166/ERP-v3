"""بند ٢ (متوسط) — حركات التحويل بلا تاريخ حركة: التقرير التاريخي غلط.

التحويل كان ينشئ حركات TRANSFER_IN/OUT بلا `movement_date`، فتُقرأ بتاريخ
إنشائها (يوم التنفيذ) لا بتاريخ المستند — فتحويل مايو 2020 يظهر في تقرير
2026، وتقرير 31/12/2020 يُظهر مخزن الوجهة صفرًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.models import Product, Stock, StockCostLayer, StockMovement, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


class TransferMovementDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="MD1", name="مخزن أول", is_default=True
        )
        cls.wh2 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="MD2", name="مخزن ثانٍ", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تاريخ الحركة",
            sku="MD-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh1,
            product=cls.product,
            quantity=Decimal("50"),
        )
        StockCostLayer.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh1,
            product=cls.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="seed-md-1",
        )

    def _post_transfer(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_warehouse=self.wh1,
            to_warehouse=self.wh2,
            transfer_date=datetime.date(2026, 11, 20),
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("20"))
        return post_stock_transfer(transfer, created_by=self.user)

    def test_every_transfer_movement_carries_the_document_date(self):
        transfer = self._post_transfer()

        movements = StockMovement.objects.filter(source_id=transfer.number)
        self.assertTrue(movements.exists())
        self.assertEqual(
            sorted({movement.movement_date for movement in movements}),
            [datetime.date(2026, 11, 20)],
        )

    def test_historical_ledger_sees_the_quantity_in_the_destination_on_that_date(self):
        from reports.services import stock_ledger

        transfer = self._post_transfer()
        ledger = stock_ledger(self.company, date_to=datetime.date(2026, 11, 20), page_size=None)
        rows = {(row["product_id"], row["warehouse_id"]): Decimal(row["quantity"]) for row in ledger["valuation"]}

        self.assertEqual(rows.get((self.product.pk, self.wh2.pk)), Decimal("20"))
        self.assertEqual(rows.get((self.product.pk, self.wh1.pk)), Decimal("30"))
        self.assertEqual(transfer.status, StockTransfer.Status.POSTED)
