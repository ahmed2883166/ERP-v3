"""fixes13-A: عزل جرد تشغيلة واحدة عن باقي تشغيلات المنتج وإجماليه."""

import datetime
from decimal import Decimal

from django.db.models import Sum

from core.models import User
from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, ProductBatch, Stock, StockCountLine, StockCountSession
from retail.services import (
    approve_count_session,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from retail.tracking import receive_batch


class BatchCountIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = User.objects.create_user(
            username="approver", password="x", company=cls.company, branch=cls.branch
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تشغيلات",
            sku="BATCH-ISO",
            purchase_price=Decimal("150"),
            sale_price=Decimal("300"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        # ثلاث تشغيلات × 10 = إجمالي 30، بتكاليف مختلفة.
        cls.batches = {}
        for number, cost in (("A", "100"), ("B", "200"), ("C", "300")):
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=cls.product,
                quantity=Decimal("10"),
                unit_cost=Decimal(cost),
            )
            cls.batches[number] = receive_batch(
                company=cls.company,
                branch=cls.branch,
                product=cls.product,
                batch_number=number,
                expiry_date=None,
                quantity=Decimal("10"),
                unit_cost=Decimal(cost),
            )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    def _total(self):
        return Stock.objects.filter(company=self.company, branch=self.branch, product=self.product).aggregate(
            total=Sum("quantity")
        )["total"]

    def _batch_qty(self, number):
        return ProductBatch.objects.get(pk=self.batches[number].pk).quantity

    def _count_only(self, counts):
        """جلسة جرد ببنود التشغيلات المحددة فقط {رقم التشغيلة: المعدود}."""
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"CNT-{'-'.join(sorted(counts))}",
            count_date=datetime.date.today(),
        )
        lines = {}
        for number in counts:
            lines[number] = StockCountLine.objects.create(
                session=session, product=self.product, batch=self.batches[number]
            )
        start_count_session(session)
        save_counted_quantities(
            session,
            counts=[{"line_id": lines[number].pk, "counted_quantity": str(qty)} for number, qty in counts.items()],
        )
        submit_count_session(session)
        approve_count_session(session, created_by=self.approver)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        return session

    def test_counting_one_batch_shortage_leaves_others_and_total_exact(self):
        self.assertEqual(self._total(), Decimal("30"))
        # جرد التشغيلة A وحدها: دفتري 10، معدود 8 (عجز 2).
        self._count_only({"A": Decimal("8")})
        self.assertEqual(self._batch_qty("A"), Decimal("8"))
        self.assertEqual(self._batch_qty("B"), Decimal("10"))
        self.assertEqual(self._batch_qty("C"), Decimal("10"))
        # الإجمالي ينقص بالعجز فقط: 30 − 2 = 28 (لا يُضبط على 8).
        self.assertEqual(self._total(), Decimal("28"))

    def test_counting_one_batch_gain_leaves_others_and_total_exact(self):
        # جرد التشغيلة B وحدها: دفتري 10، معدود 12 (زيادة 2).
        self._count_only({"B": Decimal("12")})
        self.assertEqual(self._batch_qty("A"), Decimal("10"))
        self.assertEqual(self._batch_qty("B"), Decimal("12"))
        self.assertEqual(self._batch_qty("C"), Decimal("10"))
        self.assertEqual(self._total(), Decimal("32"))

    def test_counting_two_batches_leaves_third_untouched(self):
        # A عجز 2 وB زيادة 1؛ C خارج الجلسة تمامًا.
        self._count_only({"A": Decimal("8"), "B": Decimal("11")})
        self.assertEqual(self._batch_qty("A"), Decimal("8"))
        self.assertEqual(self._batch_qty("B"), Decimal("11"))
        self.assertEqual(self._batch_qty("C"), Decimal("10"))
        self.assertEqual(self._total(), Decimal("29"))
