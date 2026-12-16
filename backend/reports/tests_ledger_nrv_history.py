"""دفتر المخزون التاريخي مع NRV: التخفيض الذي كان ساريًا يظهر في تقييم
تاريخ التقرير، وردّه يظهر كحركة في الدفتر، وتقرير المخزون لا يضاعف
رصيدًا قديمًا بلا مخزن.

- البند ٣: تقييم مرحّل في تاريخ التقرير ثم عُكس بعده كان يختفي من
  التقييم التاريخي (فلتر POSTED وحده) فيظهر رصيد الأمس بتكلفته الكاملة.
- البند ٤: العكس كان يعيد الطبقات ويقيد القيد بلا حركة مخزون، فلا يظهر
  ردّ التخفيض في دفتر الحركة أبدًا.
- البند ٥: صف رصيد قديم بلا مخزن بجانب صفوف مخازن لنفس الصنف كان
  يُجمع مرتين في إجمالي تقرير المخزون.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from reports.services import stock_ledger, stock_report
from retail.costing import receive_stock
from retail.models import InventoryValuationAssessment, Product, Stock, StockCostLayer, StockMovement
from retail.services import post_nrv_assessment, reverse_nrv_assessment
from retail.tests import make_company
from warehouses.models import Warehouse


class LedgerNrvHistoryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف FIFO",
            sku="NRV-HIST-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="FIFO",
        )

    def _receive(self, quantity="10", unit_cost="50"):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id="nrv-hist-receive",
        )

    def _post_and_reverse(self, *, assessment_date, nrv="40"):
        assessment = post_nrv_assessment(
            InventoryValuationAssessment.objects.create(
                company=self.company,
                branch=self.branch,
                product=self.product,
                number="NRV-HIST-1",
                assessment_date=assessment_date,
                nrv_per_unit=Decimal(nrv),
            ),
            created_by=self.user,
        )
        self.assertEqual(assessment.adjustment_amount, Decimal("100.00"))
        return assessment, reverse_nrv_assessment(assessment, created_by=self.user)

    def test_reversal_writes_a_stock_movement(self):
        """البند ٤: ردّ التخفيض حركة مخزون بكمية صفر وقيمة موجبة."""
        self._receive()
        assessment, reversed_assessment = self._post_and_reverse(
            assessment_date=self.today - datetime.timedelta(days=10)
        )

        reversal_movement = StockMovement.objects.get(
            company=self.company, kind=StockMovement.Kind.NRV_REVERSAL, source_id=str(assessment.pk)
        )
        self.assertEqual(reversal_movement.quantity, Decimal("0"))
        self.assertEqual(reversal_movement.source_type, "nrv_assessment_reversal")
        self.assertEqual(reversal_movement.movement_date, reversed_assessment.reversal_journal_entry.entry_date)

        ledger = stock_ledger(self.company)
        by_kind = {row["kind"]: row for row in ledger["rows"]}
        self.assertEqual(by_kind["NRV_WRITE_DOWN"]["value"], "-100.00")
        self.assertEqual(by_kind["NRV_REVERSAL"]["value"], "100.00")
        self.assertEqual(by_kind["NRV_REVERSAL"]["quantity"], "0.000")
        # الطبقات رجعت لتكلفتها الأصلية، والدفتر يطابقها.
        self.assertEqual(ledger["valuation"][0]["cost_value"], "500.00")
        self.assertTrue(ledger["reconciliation"]["ok"])

    def test_historical_valuation_keeps_a_write_down_reversed_later(self):
        """البند ٣: تقييم كان ساريًا في تاريخ التقرير يظهر فيه ولو عُكس بعده."""
        assessment_date = self.today - datetime.timedelta(days=10)
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="nrv-hist-receive",
            movement_date=assessment_date - datetime.timedelta(days=5),
        )
        self._post_and_reverse(assessment_date=assessment_date)

        historical = stock_ledger(self.company, date_to=self.today - datetime.timedelta(days=5))
        row = historical["valuation"][0]
        # 10 × 40 = 400 وقت التقييم، لا 500 بتكلفة الاستلام.
        self.assertEqual(row["cost_value"], "400.00")
        self.assertEqual(row["nrv_per_unit"], "40.0000")
        # بعد التخفيض التكلفة تساوي NRV (10 × 40) فلا تحذير — والخطر
        # يظهر لو بقيت التكلفة 500 بلا تقييم.
        self.assertEqual(row["nrv_value"], "400.00")
        self.assertFalse(row["at_risk"])

        # وقبل التقييم نفسه: التكلفة كاملة بلا تخفيض.
        before = stock_ledger(self.company, date_to=assessment_date - datetime.timedelta(days=1))
        self.assertEqual(before["valuation"][0]["cost_value"], "500.00")
        self.assertIsNone(before["valuation"][0]["nrv_per_unit"])


class StockReportUnassignedRowsTests(TestCase):
    """البند ٥: صف بلا مخزن بجانب صفوف مخازن لا يُجمع مرتين."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, name="مخزن أ", code="W-A")

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
        )

    def _layer(self, product, quantity, unit_cost, warehouse=None):
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=warehouse,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
        )

    def test_unassigned_row_is_excluded_and_reported(self):
        product = self._product("STK-DUP-1")
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("5"))
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=self.warehouse,
            quantity=Decimal("7"),
        )
        self._layer(product, "7", "10", warehouse=self.warehouse)

        report = stock_report(self.company)
        rows = [row for row in report["rows"] if row["product_id"] == product.pk]
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["unassigned"] for row in rows].count(True), 1)
        # 70 من صف المخزن وحده — لا 140.
        self.assertEqual(report["total_value"], "70.00")
        notice = report["excluded_unassigned"]
        self.assertEqual(notice["rows"], 1)
        self.assertEqual(notice["quantity"], "5.000")
        self.assertEqual(notice["value"], "50.00")
        self.assertIn("50.00", notice["message"])
        # السطر نفسه يُقيَّم بكميته (5 × سعر الشراء 10) لا بإجمالي الفرع.
        unassigned_row = next(row for row in rows if row["unassigned"])
        self.assertEqual(unassigned_row["value"], "50.00")

    def test_lone_unassigned_row_is_still_counted(self):
        product = self._product("STK-LEGACY-1")
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("3"))
        self._layer(product, "3", "5")

        report = stock_report(self.company)
        self.assertEqual(report["total_value"], "15.00")
        self.assertIsNone(report["excluded_unassigned"])
        self.assertFalse(report["rows"][0]["unassigned"])
