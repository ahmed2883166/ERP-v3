"""تسوية الجرد بتاريخ التسوية: الحركة تاخد تاريخ المستند لا تاريخ الترحيل.

بند ٤ (مراجعة أحمد، ١٥/١٢/٢٠٢٦): جرد بتاريخ ٣١ ديسمبر رُحّل فعليًا
٣ يناير — حركة المخزون كانت تُسجَّل ٣ يناير بينما القيد المحاسبي
مؤرخ في ديسمبر، فتختلف تقارير نهاية السنة عن الأستاذ.

كل مسارات تسوية المخزون (زيادة، عجز فرع موزَّع، عجز تشغيلة) تمرّر
تاريخ التسوية، والمسار بلا تاريخ مستند يبقى على تاريخ الإنشاء.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from retail.costing import consume_stock, receive_stock
from retail.models import Product, ProductBatch, StockAdjustment, StockAdjustmentLine, StockMovement
from retail.services import post_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse

DEC31 = datetime.date(2026, 12, 31)


def _product(company, sku, tracking=None):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
        tracking_mode=tracking or Product.TrackingMode.NONE,
    )


class AdjustmentMovementDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="AD1", name="الافتراضي", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="AD2", name="الثاني")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def _adjustment(self, product, *, system, counted, batch=None):
        adjustment = StockAdjustment.objects.create(
            company=self.company, branch=self.branch, adjustment_date=DEC31, created_by=self.user
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product,
            batch=batch,
            system_quantity=Decimal(str(system)),
            counted_quantity=Decimal(str(counted)),
        )
        return post_stock_adjustment(adjustment, created_by=self.user)

    def test_gain_movement_carries_the_adjustment_date(self):
        product = _product(self.company, "AD-G")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
        )
        adjustment = self._adjustment(product, system=10, counted=12)
        movement = StockMovement.objects.get(
            company=self.company,
            source_type="stock_adjustment",
            source_id=adjustment.number,
            kind=StockMovement.Kind.ADJUSTMENT_GAIN,
        )
        self.assertEqual(movement.movement_date, DEC31)
        # القيد يُربط برقم المستند الظاهر (source_id=adjustment.number) — نفس
        # اتفاق حركة المخزون أعلاه وباقي قيود التسوية، لا بالمعرّف الرقمي.
        entry = JournalEntry.objects.get(
            company=self.company, source_type="stock_adjustment", source_id=adjustment.number
        )
        self.assertEqual(entry.entry_date, DEC31)

    def test_branch_shortage_movements_carry_the_adjustment_date(self):
        product = _product(self.company, "AD-S")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("6"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_b,
        )
        adjustment = self._adjustment(product, system=10, counted=3)
        movements = StockMovement.objects.filter(
            company=self.company,
            source_type="stock_adjustment",
            source_id=adjustment.number,
            kind=StockMovement.Kind.ADJUSTMENT_LOSS,
        )
        self.assertEqual(movements.count(), 2)
        for movement in movements:
            self.assertEqual(movement.movement_date, DEC31)

    def test_batch_shortage_movements_carry_the_adjustment_date(self):
        product = _product(self.company, "AD-B", tracking=Product.TrackingMode.BATCH)
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="LOT-AD",
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("6"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
            batch=batch,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_b,
            batch=batch,
        )
        adjustment = self._adjustment(product, system=10, counted=5, batch=batch)
        movements = StockMovement.objects.filter(
            company=self.company,
            source_type="stock_adjustment",
            source_id=adjustment.number,
            kind=StockMovement.Kind.ADJUSTMENT_LOSS,
        )
        self.assertEqual(movements.count(), 2)
        for movement in movements:
            self.assertEqual(movement.movement_date, DEC31)

    def test_movement_without_document_date_keeps_creation_date(self):
        """مسار بلا تاريخ مستند: الحركة بلا تاريخ فتظهر بتاريخ إنشائها."""
        product = _product(self.company, "AD-N")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
        )
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            source_type="test_undated_issue",
            source_id="U-1",
            warehouse=self.wh_a,
        )
        movement = StockMovement.objects.get(source_type="test_undated_issue", source_id="U-1")
        self.assertIsNone(movement.movement_date)
