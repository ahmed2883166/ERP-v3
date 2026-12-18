"""تحويل بين فرعين لصنف متتبع بالتشغيلة، ثم عكسه.

العيب الذي يغلقه هذا الملف: التحويل بين فرعين ينقل الكمية إلى تشغيلة
مستقلة في فرع الوجهة (معرّف مختلف، رقم التشغيلة نفسه). المستند العكسي
كان يُبنى بتشغيلة الأصل، و`post_warehouse_transfer` يمرّرها إلى
`transfer_stock` كأنها تشغيلة فرع المصدر — بينما طبقات الكمية المنقولة
موسومة بتشغيلة فرع الوجهة — فيُرفض العكس بـ«عدم كفاية طبقات تكلفة
التشغيلة» رغم أن الكمية موجودة في المخزن.

الاختبار الموجود للعكس بين فرعين (`tests_transfer_reversal.py`) يستخدم
صنفًا غير متتبع، فلا يغطي الحالة.
"""

import datetime
import itertools
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer

_SEQ = itertools.count(1)


def _batch_product(company, sku):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
        tracking_mode=Product.TrackingMode.BATCH,
    )


class CrossBranchBatchTransferReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BTA", name="مخزن الأصل", is_default=True
        )
        cls.wh_c = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="BTC", name="مخزن الفرع الثاني", is_default=True
        )
        cls.product = _batch_product(cls.company, "BT-REV-1")
        cls.today = datetime.date.today()

    def setUp(self):
        self.product.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_c.refresh_from_db()

    def _source_batch(self, quantity="10", cost="50"):
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="LOT-X",
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
            source_type="test",
            source_id=f"BT-{next(_SEQ)}",
            warehouse=self.wh_a,
            batch=batch,
        )
        return batch

    def _transfer(self, batch, quantity, number="WT-B1"):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_c,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(
            transfer=transfer, product=self.product, quantity=Decimal(quantity), batch=batch
        )
        return post_warehouse_transfer(transfer, created_by=self.user)

    def test_cross_branch_batch_transfer_moves_batch_to_destination_branch(self):
        """التحويل ينشئ تشغيلة مستقلة في فرع الوجهة ويخصم من تشغيلة الأصل."""
        source_batch = self._source_batch()
        self._transfer(source_batch, "4")
        source_batch.refresh_from_db()
        dest_batch = ProductBatch.objects.get(company=self.company, branch=self.branch2, batch_number="LOT-X")
        self.assertNotEqual(dest_batch.pk, source_batch.pk)
        self.assertEqual(source_batch.quantity, Decimal("6"))
        self.assertEqual(dest_batch.quantity, Decimal("4"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch2, warehouse=self.wh_c, product=self.product).quantity, Decimal("4")
        )

    def test_cross_branch_batch_transfer_can_be_reversed(self):
        """العكس يستهلك تشغيلة فرع الوجهة ويعيد الكمية لتشغيلة الأصل."""
        source_batch = self._source_batch()
        transfer = self._transfer(source_batch, "4")
        dest_batch = ProductBatch.objects.get(company=self.company, branch=self.branch2, batch_number="LOT-X")

        reversal = reverse_warehouse_transfer(transfer, created_by=self.user, reason="خطأ في التحويل")

        self.assertEqual(reversal.reverses_id, transfer.pk)
        self.assertEqual(reversal.branch_id, self.branch2.pk)
        source_batch.refresh_from_db()
        dest_batch.refresh_from_db()
        # الكمية رجعت لتشغيلة الفرع الأصلي نفسها، وتشغيلة الوجهة صفرت.
        self.assertEqual(source_batch.quantity, Decimal("10"))
        self.assertEqual(dest_batch.quantity, Decimal("0"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch2, warehouse=self.wh_c, product=self.product).quantity, Decimal("0")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("10")
        )
        # طبقات الأصل رجعت بتكلفتها، ولا طبقات متبقية في الوجهة.
        self.assertEqual(
            sum(
                (
                    layer.quantity
                    for layer in StockCostLayer.objects.filter(
                        company=self.company, branch=self.branch, product=self.product, batch=source_batch
                    )
                ),
                Decimal("0"),
            ),
            Decimal("10"),
        )
        self.assertEqual(
            sum(
                (
                    layer.quantity
                    for layer in StockCostLayer.objects.filter(
                        company=self.company, branch=self.branch2, product=self.product, batch=dest_batch
                    )
                ),
                Decimal("0"),
            ),
            Decimal("0"),
        )
        self.assertEqual(reversal.lines.get().unit_cost, Decimal("50.0000"))
