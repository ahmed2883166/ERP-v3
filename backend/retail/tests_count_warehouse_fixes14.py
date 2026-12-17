"""fixes14: WH-NEW-03 + توزيع عجز الجرد على المخازن + COUNT-TEST-03."""

import datetime
import threading
from decimal import Decimal

from django.db import connection

from core.models import User
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from core.services import create_company_with_setup
from retail.costing import receive_stock
from retail.models import Product, Stock, StockCountLine, StockCountSession, StockMovement
from retail.services import approve_count_session, save_counted_quantities, start_count_session, submit_count_session
from retail.tests import make_company
from warehouses.models import StorageLocation, Warehouse
from warehouses.services import create_location


def _product(company, sku):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method="FIFO",
    )


class StorageLocationCompanyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = User.objects.create_user(
            username="approver", password="x", company=cls.company, branch=cls.branch
        )
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        cls.other_wh = Warehouse.objects.create(
            company=other_company, branch=other_branch, code="B", name="مخزن شركة أخرى", is_default=True
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_wh.refresh_from_db()
        self.wh.refresh_from_db()

    def test_create_location_with_other_company_warehouse_refused(self):
        resp = self.client.post(
            "/api/warehouses/locations/",
            {"warehouse": self.other_wh.pk, "code": "X1", "name": "موقع", "kind": "SHELF"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(StorageLocation.objects.filter(company=self.company).count(), 0)

    def test_update_location_to_other_company_warehouse_refused(self):
        location = StorageLocation.objects.create(
            company=self.company, warehouse=self.wh, code="S1", name="رف", kind="SHELF"
        )
        resp = self.client.patch(
            f"/api/warehouses/locations/{location.pk}/",
            {"warehouse": self.other_wh.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        location.refresh_from_db()
        self.assertEqual(location.warehouse_id, self.wh.pk)

    def test_create_location_service_refuses_other_company_warehouse(self):
        with self.assertRaises(ValueError):
            create_location(company=self.company, warehouse=self.other_wh, code="X2", name="موقع")


class CountShortageAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = User.objects.create_user(
            username="approver", password="x", company=cls.company, branch=cls.branch
        )
        cls.default_wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="MAIN", name="الرئيسي", is_default=True
        )
        cls.other_wh = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")
        cls.product = _product(cls.company, "CNT-ALLOC")
        # إجمالي الفرع 10: الافتراضي 2 بتكلفة 50، والآخر 8 بتكلفة 60.
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="alloc-default",
            warehouse=cls.default_wh,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("8"),
            unit_cost=Decimal("60"),
            source_type="test",
            source_id="alloc-other",
            warehouse=cls.other_wh,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.default_wh.refresh_from_db()
        self.other_wh.refresh_from_db()

    def test_branch_count_shortage_allocated_across_warehouses(self):
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number="CNT-ALLOC-1",
            count_date=datetime.date.today(),
        )
        line = StockCountLine.objects.create(session=session, product=self.product)
        start_count_session(session)
        line.refresh_from_db()
        self.assertEqual(line.system_quantity, Decimal("10"))
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "7"}])
        submit_count_session(session)
        approve_count_session(session, created_by=self.approver)
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        # السياسة: الافتراضي أولًا (2) ثم الأكبر رصيدًا (1 من الآخر).
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.default_wh, product=self.product).quantity,
            Decimal("0"),
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.other_wh, product=self.product).quantity,
            Decimal("7"),
        )
        losses = StockMovement.objects.filter(product=self.product, kind=StockMovement.Kind.ADJUSTMENT_LOSS).order_by(
            "warehouse_id"
        )
        self.assertEqual(
            [(mv.warehouse_id, mv.quantity) for mv in losses],
            [(self.default_wh.pk, Decimal("-2")), (self.other_wh.pk, Decimal("-1"))],
        )
        # قيمة العجز: 2×50 + 1×60 = 160 على قيد التسوية.
        adjustment = session.adjustment
        self.assertIsNotNone(adjustment)
        adjustment.refresh_from_db()
        self.assertIsNotNone(adjustment.journal_entry_id)
        debit_5200 = sum(
            (
                entry_line.debit
                for entry_line in adjustment.journal_entry.lines.all()
                if entry_line.account.code == "5200"
            ),
            Decimal("0"),
        )
        self.assertEqual(debit_5200, Decimal("160"))


class CountSessionConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_starts_same_branch_one_wins(self):
        company, branch, _user = make_company()
        product = _product(company, "CNT-CONC")
        Stock.objects.create(company=company, branch=branch, product=product, quantity=Decimal("10"))
        sessions = []
        for number in ("CNT-C1", "CNT-C2"):
            session = StockCountSession.objects.create(
                company=company,
                branch=branch,
                number=number,
                count_date=datetime.date.today(),
            )
            StockCountLine.objects.create(session=session, product=product)
            sessions.append(session.pk)

        barrier = threading.Barrier(2)
        results = []

        def worker(session_pk):
            try:
                barrier.wait(timeout=30)
                start_count_session(StockCountSession.objects.get(pk=session_pk))
                results.append("ok")
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(f"err:{exc}")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(pk,)) for pk in sessions]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(results)[0].startswith("err"), True, results)
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(
            StockCountSession.objects.filter(branch=branch, status=StockCountSession.Status.COUNTING).count(),
            1,
        )
