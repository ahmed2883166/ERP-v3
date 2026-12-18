"""بند وكيل C — تسوية/جرد صنف متتبع بالتشغيلة:

بند بلا تشغيلة كان يحرّك المخزون العام وحده ويترك رصيد ProductBatch
كما هو، فيختلف الرصيد الفعلي عن رصيد التتبع ويمنع البيع/الصرف المحدد
بالتشغيلة. الترحيل يُرفض الآن، وبند بتشغيلة يحرّك الرصيدين معًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, ProductBatch, Stock, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse


class StockAdjustmentBatchTrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company,
            branch=cls.branch,
            code="BATCH-W",
            name="مخزن التشغيلات",
            is_default=True,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بتشغيلة",
            sku="ADJ-BATCH-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("80"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.other_product = Product.objects.create(
            company=cls.company,
            name="صنف عادي",
            sku="ADJ-PLAIN-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.batch = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="B-100",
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
            source_id="adj-batch-recv",
            warehouse=cls.warehouse,
            batch=cls.batch,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.other_product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="adj-plain-recv",
            warehouse=cls.warehouse,
        )
        cls._seq = 0

    def setUp(self):
        self.product.refresh_from_db()
        self.batch.refresh_from_db()

    def _adjustment(self, product, system_quantity, counted_quantity, batch=None):
        self._seq += 1
        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            number=f"ADJ-BATCH-{self._seq}",
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product,
            batch=batch,
            system_quantity=Decimal(str(system_quantity)),
            counted_quantity=Decimal(str(counted_quantity)),
        )
        return adjustment

    def _stock_quantity(self, product=None):
        product = product or self.product
        return Stock.objects.get(branch=self.branch, warehouse=self.warehouse, product=product).quantity

    def test_batch_product_line_without_batch_is_rejected_and_changes_nothing(self):
        adjustment = self._adjustment(self.product, 10, 7)

        with self.assertRaisesMessage(ValueError, "متتبع بالتشغيلة"):
            post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.DRAFT)
        self.assertIsNone(adjustment.journal_entry_id)
        self.assertEqual(self._stock_quantity(), Decimal("10.000"))
        self.assertEqual(self.batch.quantity, Decimal("10.000"))

    def test_batch_product_shortage_with_batch_moves_both_balances(self):
        adjustment = self._adjustment(self.product, 10, 7, batch=self.batch)

        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        self.assertEqual(self._stock_quantity(), Decimal("7.000"))
        self.assertEqual(self.batch.quantity, Decimal("7.000"))

    def test_batch_product_gain_with_batch_moves_both_balances(self):
        adjustment = self._adjustment(self.product, 10, 12, batch=self.batch)

        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        self.assertEqual(self._stock_quantity(), Decimal("12.000"))
        self.assertEqual(self.batch.quantity, Decimal("12.000"))

    def test_untracked_product_line_without_batch_still_posts(self):
        adjustment = self._adjustment(self.other_product, 5, 4)

        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        self.assertEqual(self._stock_quantity(self.other_product), Decimal("4.000"))

    def test_stock_total_equals_batch_total_after_posting(self):
        adjustment = self._adjustment(self.product, 10, 6, batch=self.batch)

        post_stock_adjustment(adjustment, created_by=self.user)

        stock_total = Stock.objects.filter(company=self.company, branch=self.branch, product=self.product).aggregate(
            total=Sum("quantity")
        )["total"]
        batch_total = ProductBatch.objects.filter(
            company=self.company, branch=self.branch, product=self.product
        ).aggregate(total=Sum("quantity"))["total"]
        self.assertEqual(stock_total, batch_total)
