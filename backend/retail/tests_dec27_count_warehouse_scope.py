"""جرد مخزن بعينه (بند ٢٣ — ٢٨ كانون الأول ٢٠٢٦).

StockCountSession كان على مستوى الفرع دائمًا: اللقطة مجموع مخازن الفرع،
وقفل «جلسة مفتوحة» على الفرع كله، والتسوية تُوزَّع على مخازن الفرع عند
الترحيل. فمخزن واحد لا يمكن جرده وحده، ولا تجتمع جلستان لمخزنين مختلفين
في نفس الفرع. الآن المخزن حقل اختياري: بوجوده تُحصر اللقطة والقفل والتسوية
فيه، وغيابه يُبقي السلوك القديم حرفًا بحرف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockCountLine, StockCountSession
from retail.services import (
    approve_count_session,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from warehouses.models import Warehouse


class StockCountWarehouseScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.warehouse_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.warehouse_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف جرد",
            sku="CNT-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse_a,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse_b,
            product=self.product,
            quantity=Decimal("25"),
            unit_cost=Decimal("50"),
        )

    def _session(self, warehouse=None):
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            count_date=self.today,
            warehouse=warehouse,
        )
        StockCountLine.objects.create(session=session, product=self.product)
        return session

    def _start(self, warehouse=None):
        session = self._session(warehouse)
        start_count_session(session, created_by=self.user, branch=self.branch)
        session.refresh_from_db()
        return session

    def _system_quantity(self, session):
        line = session.lines.first()
        line.refresh_from_db()
        return line.system_quantity

    def test_warehouse_session_snapshots_only_that_warehouse(self):
        session = self._start(self.warehouse_b)
        self.assertEqual(self._system_quantity(session), Decimal("25.000"))
        self.assertEqual(session.warehouse_id, self.warehouse_b.pk)

    def test_branch_session_still_snapshots_the_branch_total(self):
        session = self._start(None)
        self.assertEqual(self._system_quantity(session), Decimal("35.000"))
        self.assertIsNone(session.warehouse_id)

    def test_two_warehouses_count_in_parallel_but_not_the_same_one_twice(self):
        first = self._start(self.warehouse_a)
        second = self._start(self.warehouse_b)
        self.assertEqual(first.status, StockCountSession.Status.COUNTING)
        self.assertEqual(second.status, StockCountSession.Status.COUNTING)
        with self.assertRaises(ValueError):
            self._start(self.warehouse_a)

    def test_branch_session_and_warehouse_session_conflict(self):
        self._start(None)
        with self.assertRaises(ValueError):
            self._start(self.warehouse_a)

    def test_approval_posts_the_adjustment_on_the_counted_warehouse(self):
        session = self._start(self.warehouse_b)
        line = session.lines.first()
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "20"}])
        submit_count_session(session)
        approve_count_session(session, created_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        self.assertEqual(session.adjustment.warehouse_id, self.warehouse_b.pk)
        stock_b = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse_b, product=self.product
        )
        stock_a = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse_a, product=self.product
        )
        # العجز 5 نزل على مخزن الجلسة وحده؛ مخزن آخر في نفس الفرع لم يُمسّ.
        self.assertEqual(stock_b.quantity, Decimal("20.000"))
        self.assertEqual(stock_a.quantity, Decimal("10.000"))
