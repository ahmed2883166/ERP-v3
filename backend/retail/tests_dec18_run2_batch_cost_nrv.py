"""بند وكيل C — تقييم التشغيلات وصرفها:

١) تخفيض NRV يخفّض تكلفة التشغيلة نفسها مع الطبقات/المتوسط، وعكسه
   يرجعها — وإلا صارت تسوية زيادة لاحقة على التشغيلة تُقيَّم بتكلفة
   ما قبل التخفيض فتزيد قيمة المخزون فوق صافي القيمة البيعية.
٢) صرف تشغيلة بلا طبقات تكلفة موسومة يُرفض: الصرف العادي كان يسحب
   التكلفة من طبقات تشغيلة أخرى، فتخص تكلفة المُباع تشغيلة غير التي
   خرجت فعلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    InventoryValuationAssessment,
    Product,
)
from retail.services import post_nrv_assessment, reverse_nrv_assessment
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse


class BatchCostAndNrvTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BQ-W", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بتشغيلة",
            sku="C-BATCH-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls._seq = 0

    def setUp(self):
        self.product.refresh_from_db()

    def _batch_with_layers(self, batch_number, quantity, unit_cost):
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=batch_number,
            expiry_date=self.today + datetime.timedelta(days=120),
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
            source_type="test",
            source_id=f"recv-{batch_number}",
            warehouse=self.warehouse,
            batch=batch,
        )
        return batch

    def _assessment(self, nrv):
        self._seq += 1
        return InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            number=f"NRV-C-{self._seq}",
            assessment_date=self.today,
            nrv_per_unit=Decimal(str(nrv)),
        )

    # ------------------------------------------------------------------ NRV
    def test_nrv_write_down_reduces_the_batch_unit_cost(self):
        batch = self._batch_with_layers("NRV-B1", 5, 100)

        post_nrv_assessment(self._assessment(60), created_by=self.user)

        batch.refresh_from_db()
        self.assertEqual(batch.unit_cost, Decimal("60.0000"))

    def test_reversing_the_write_down_restores_the_batch_unit_cost(self):
        batch = self._batch_with_layers("NRV-B2", 5, 100)
        assessment = post_nrv_assessment(self._assessment(60), created_by=self.user)

        reverse_nrv_assessment(assessment, created_by=self.user)

        batch.refresh_from_db()
        self.assertEqual(batch.unit_cost, Decimal("100.0000"))

    def test_adjustment_gain_after_write_down_is_valued_at_the_reduced_cost(self):
        """تسوية زيادة على التشغيلة بعد NRV تُقيَّم بالتكلفة المخفَّضة."""
        from retail.models import StockAdjustment, StockAdjustmentLine
        from retail.services import post_stock_adjustment

        batch = self._batch_with_layers("NRV-B3", 5, 100)
        post_nrv_assessment(self._assessment(60), created_by=self.user)
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number="ADJ-NRV-1",
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            batch=batch,
            system_quantity=Decimal("5"),
            counted_quantity=Decimal("6"),
        )

        post_stock_adjustment(adjustment, created_by=self.user)

        adjustment.refresh_from_db()
        line = adjustment.lines.get()
        self.assertEqual(line.unit_cost, Decimal("60.0000"))
