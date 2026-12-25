"""مطابقة قيمة المخزون الدفترية مع رصيد 1200 بعد تسوية عجز FIFO."""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class FifoConsumeAtCostBookValueTests(TestCase):
    """صرف بتكلفة محددة (عجز تشغيلة/تحويل) يخصم القيمة الدفترية لـFIFO."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RP1", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تقرير",
            sku="RP-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="rp-seed",
            warehouse=self.warehouse,
        )

    def test_consume_at_cost_reduces_book_value(self):
        from retail.costing import consume_stock_at_cost

        stock = Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse)
        self.assertEqual(stock.book_value, Decimal("100.00"))
        consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("10"),
            warehouse=self.warehouse,
        )
        stock.refresh_from_db()
        # العيب القديم: القيمة الدفترية تفضل ١٠٠ بعد الصرف لـFIFO.
        self.assertEqual(stock.book_value, Decimal("80.00"))


class WarehouseSummaryQueryCountTests(TestCase):
    """ملخص مخزن: قيمة كل صنف باستعلام مجمّع لا استعلامين لكل صف (N+1)."""

    def test_query_count_does_not_grow_with_products(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection

        from retail.costing import receive_stock
        from warehouses.services import warehouse_stock_summary

        company, branch, user = make_company()
        warehouse = Warehouse.objects.create(company=company, branch=branch, code="WS1", name="مخزن", is_default=True)
        for index in range(6):
            product = Product.objects.create(
                company=company,
                name=f"صنف {index}",
                sku=f"WS-{index}",
                purchase_price=Decimal("10"),
                sale_price=Decimal("20"),
                cost_method="FIFO",
                tax_rate=Decimal("0"),
            )
            receive_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=Decimal("5"),
                unit_cost=Decimal("10"),
                source_type="test",
                source_id=f"ws-{index}",
                warehouse=warehouse,
            )
        with CaptureQueriesContext(connection) as ctx:
            summary = warehouse_stock_summary(company=company, warehouse=warehouse)
        rows = summary["rows"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["value"], "50.00")
        # بند ٢٠٦: الصف بيحمل حالته، والملخص بيعدّ الحالات.
        self.assertEqual(rows[0]["book_value_state"], "OK")
        self.assertEqual(summary["below_layers_count"], 0)
        self.assertEqual(summary["unvalued_count"], 0)
        # ٦ أصناف: استعلامان لكل صف (قديم) = ١٣+ استعلامًا؛ المجمّع ≤ ٦.
        self.assertLessEqual(len(ctx.captured_queries), 6, [q["sql"][:80] for q in ctx.captured_queries])


class RebuildBookValueCommandTests(TestCase):
    """أمر إعادة بناء book_value: dry-run لا يكتب، idempotent، ويتوقف عند فرق 1200."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        self.call_command = staticmethod(lambda *a, **k: call_command(*a, stdout=StringIO(), stderr=StringIO(), **k))
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RB1", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف إعادة بناء",
            sku="RB-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="rb-seed",
            warehouse=self.warehouse,
        )
        self.stock = Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse)
        # يلوّث القيمة الدفترية كما كان العيب القديم يفعل بعد عجز FIFO.
        Stock.objects.filter(pk=self.stock.pk).update(book_value=Decimal("100.00"))

    def test_dry_run_does_not_write(self):
        self.call_command("rebuild_stock_book_value", company_id=self.company.pk)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("100.00"))

    def test_apply_writes_and_is_idempotent(self):
        self.call_command("rebuild_stock_book_value", company_id=self.company.pk, apply=True, allow_gl_difference=True)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("100.00"))
        # بعد تسوية عجز FIFO: القيمة تنقص، وإعادة التشغيل لا تغيّر شيئًا.
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.COUNT,
            reason_kind=StockAdjustment.Reason.COUNT,
            number="ADJ-RB1",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("80.00"))
        self.call_command("rebuild_stock_book_value", company_id=self.company.pk, apply=True, allow_gl_difference=True)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("80.00"))

    def test_apply_stops_on_gl_difference(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        err = StringIO()
        call_command("rebuild_stock_book_value", company_id=self.company.pk, apply=True, stdout=out, stderr=err)
        self.assertIn("أُوقفت الكتابة", err.getvalue())
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("100.00"))
