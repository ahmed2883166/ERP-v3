"""عكس جلسة جرد معتمدة: التسوية الناتجة وأرصدة التشغيلات معًا.

العيب: اعتماد الجلسة يضبط رصيد التشغيلة على المعدود مباشرة
(`set_batch_quantity`) فوق تسوية المخزون. عكس التسوية وحدها كان يرجّع
كمية المخزون ويترك التشغيلة على المعدود — انفصال صامت بين الرصيدين.
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, ProductBatch, Stock, StockAdjustment, StockCountLine, StockCountSession
from retail.services import (
    approve_count_session,
    reverse_count_session,
    reverse_stock_adjustment,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from warehouses.models import Warehouse


class CountSessionReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تشغيلة",
            sku="CNT-REV",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def setUp(self):
        self.batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number="LOT-CNT",
            # رصيد التشغيلة لقطة الجرد الدفترية (start_count_session يقرأ
            # batch.quantity)؛ تركه صفرًا مع رصيد مخزون ١٠ يجعل الجرد
            # «زيادة ١٠» فيولّد تسوية لجلسة بلا فروق.
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=self.warehouse,
            batch=self.batch,
        )

    def _approved_session(self, *, counted="7"):
        session = StockCountSession.objects.create(company=self.company, branch=self.branch, count_date="2026-12-18")
        line = StockCountLine.objects.create(session=session, product=self.product, batch=self.batch)
        start_count_session(session, created_by=self.user)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": counted}], user=self.user)
        submit_count_session(session, created_by=self.user)
        approve_count_session(session, created_by=self.user, reason="جرد دوري")
        session.refresh_from_db()
        return session

    def _stock_quantity(self):
        return Stock.objects.get(branch=self.branch, product=self.product, warehouse=self.warehouse).quantity

    def test_approved_session_moves_stock_and_batch_to_counted(self):
        session = self._approved_session()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        self.assertIsNotNone(session.adjustment_id)
        self.assertEqual(self._stock_quantity(), Decimal("7"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("7"))

    def test_reversal_restores_stock_batch_and_marks_session_reversed(self):
        session = self._approved_session()
        adjustment = session.adjustment
        reverse_count_session(session, user=self.user, reason="خطأ في العدّ")

        session.refresh_from_db()
        adjustment.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.REVERSED)
        self.assertEqual(adjustment.status, StockAdjustment.Status.REVERSED)
        self.assertEqual(self._stock_quantity(), Decimal("10"))
        self.assertEqual(self.batch.quantity, Decimal("10"))

    def test_reversal_keeps_stock_and_batch_equal(self):
        """عكس الجلسة يرجّع الرصيدين معًا — لا تشغيلة تُرجَّع مرتين."""
        session = self._approved_session()
        reverse_count_session(session, user=self.user, reason="خطأ في العدّ")
        self.batch.refresh_from_db()
        self.assertEqual(self._stock_quantity(), Decimal("10"))
        self.assertEqual(self.batch.quantity, Decimal("10"))
        self.assertEqual(
            self._stock_quantity(),
            self.batch.quantity,
            "رصيد التشغيلة اختلف عن رصيد المخزن بعد عكس الجلسة",
        )

    def test_second_reversal_refused(self):
        session = self._approved_session()
        reverse_count_session(session, user=self.user, reason="خطأ في العدّ")
        with self.assertRaises(ValueError):
            reverse_count_session(session, user=self.user, reason="مرة أخرى")

    def test_reversal_requires_reason(self):
        session = self._approved_session()
        with self.assertRaises(ValueError):
            reverse_count_session(session, user=self.user, reason="  ")

    def test_reversal_refused_for_draft_session(self):
        session = StockCountSession.objects.create(company=self.company, branch=self.branch, count_date="2026-12-18")
        StockCountLine.objects.create(session=session, product=self.product, batch=self.batch)
        with self.assertRaises(ValueError):
            reverse_count_session(session, user=self.user, reason="سبب")

    def test_direct_reversal_of_session_adjustment_refused(self):
        """العكس من شاشة التسوية وحدها يترك التشغيلة على المعدود — يُرفض ويُوجَّه للجلسة."""
        session = self._approved_session()
        with self.assertRaises(ValueError) as ctx:
            reverse_stock_adjustment(session.adjustment, user=self.user, reason="عكس مباشر")
        self.assertIn("جلسة جرد", str(ctx.exception))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("7"))

    def test_reversal_keeps_receipts_that_happened_after_approval(self):
        """العكس يلغي أثر الجرد وحده: استلام بعد الاعتماد يبقى في التشغيلة."""
        session = self._approved_session()
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
            warehouse=self.warehouse,
            batch=self.batch,
        )
        # استلام بعد الاعتماد: المخزون والتشغيلة يزيدان ٥ (استلام حقيقي
        # يمر على مسار التشغيلة، لا على receive_stock وحده).
        from retail.tracking import set_batch_quantity

        # الكائن المحفوظ من setUpTestData رصيده ١٠ (قبل الجرد)؛ يُقرأ من
        # القاعدة بعد الاعتماد (٧) قبل إضافة الاستلام — وإلا ضبط الضبط
        # المطلق على ١٥ بدل ١٢، فيفشل الاختبار على عيب في الاختبار لا
        # في البرنامج.
        self.batch.refresh_from_db()
        set_batch_quantity(self.batch, self.batch.quantity + Decimal("5"))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.quantity, Decimal("12"))
        reverse_count_session(session, user=self.user, reason="عدّ خاطئ")
        self.batch.refresh_from_db()
        # 12 − (7 − 10) = 15 = 10 الأصلي + 5 المستلم بعد الاعتماد
        self.assertEqual(self.batch.quantity, Decimal("15"))

    def test_session_without_variance_needs_no_adjustment_and_reverses(self):
        session = self._approved_session(counted="10")
        self.assertIsNone(session.adjustment_id)
        reverse_count_session(session, user=self.user, reason="تصحيح إداري")
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.REVERSED)
        self.assertEqual(self._stock_quantity(), Decimal("10"))
