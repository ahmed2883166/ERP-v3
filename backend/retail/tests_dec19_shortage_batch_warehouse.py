"""عجز تشغيلة بمخزن صريح: كان غير قابل للعكس نهائيًا.

البند بتشغيلة كان يُصرف عبر ``consume_stock_at_cost`` اللي بيرجّع الإجمالي
بس، فـ``consumed_breakdown`` بيفضل فاضي وحارس العكس بيرفض: «بلا تفصيل
شرائح محفوظ». ونفس التسوية **بلا** مخزن صريح كانت بتتعكس عاديًا، لأنها
بتمشي على مسار تاني بيحفظ التفصيل — سلوك غير متسق حسب اختيار المستخدم
للمخزن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse


class ShortageBatchWarehouseReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company,
            branch=cls.branch,
            code="SHORT-W",
            name="مخزن العجز",
            is_default=True,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف عجز بتشغيلة",
            sku="SHORT-BATCH-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("80"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.batch = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="B-SHORT",
            expiry_date=cls.today + datetime.timedelta(days=200),
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
            source_type="test",
            source_id="shortage-batch-recv",
            warehouse=cls.warehouse,
            batch=cls.batch,
        )
        cls._seq = 0

    def setUp(self):
        self.batch.refresh_from_db()

    def _shortage(self, *, explicit_warehouse):
        self._seq += 1
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"ADJ-SHORT-{self._seq}",
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            batch=self.batch,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("7"),
        )
        # المخزن الصريح ييجي من المستند (زي شاشة التسوية)، مش من بند التسوية:
        # البند بمخزنه يمشي على مسار تاني أصلًا (_consume_batch_shortage).
        return post_stock_adjustment(adjustment, created_by=self.user, warehouse=explicit_warehouse)

    def _stock_quantity(self):
        return Stock.objects.get(branch=self.branch, warehouse=self.warehouse, product=self.product).quantity

    def test_shortage_with_explicit_warehouse_records_breakdown_and_reverses(self):
        adjustment = self._shortage(explicit_warehouse=self.warehouse)

        line = adjustment.lines.get()
        # قبل الإصلاح: [] — ومن هنا كان العكس بيرفض.
        self.assertTrue(line.consumed_breakdown)
        self.assertEqual(self._stock_quantity(), Decimal("7"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("7"))

        reverse_stock_adjustment(adjustment, user=self.user, reason="عدّ خاطئ")

        self.assertEqual(self._stock_quantity(), Decimal("10"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("10"))

    def test_shortage_without_explicit_warehouse_still_reverses(self):
        adjustment = self._shortage(explicit_warehouse=None)

        self.assertTrue(adjustment.lines.get().consumed_breakdown)
        reverse_stock_adjustment(adjustment, user=self.user, reason="عدّ خاطئ")

        self.assertEqual(self._stock_quantity(), Decimal("10"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("10"))
