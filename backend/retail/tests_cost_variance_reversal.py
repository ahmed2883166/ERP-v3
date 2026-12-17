"""فرق تكلفة الصرف (5100): الترحيل، التاريخ، عدم تعديل طبقات أخرى، والعكس.

- consume_stock_at_cost يرحّل فرق التكلفة على 5100 بسطر صريح.
- entry_date يمرَّر من المستند لا تاريخ اليوم.
- لا تُعدَّل تكلفة طبقات استلامات أخرى لا علاقة لها بالمستند.
- reverse_cost_variance_journals يعكس قيد الفرق بنفس المصدر والفرع.
- _reversal_unit_cost يقيّم الكمية الراجعة بقيمتها الدفترية الأصلية.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from retail.costing import (
    consume_stock_at_cost,
    reverse_cost_variance_journals,
)
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse
from warehouses.services import _reversal_unit_cost


class CostVariancePostingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="CV1", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مختلط",
            sku="CV-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.warehouse,
            product=cls.product,
            quantity=Decimal("100"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.warehouse.refresh_from_db()

    def _layer(self, quantity, unit_cost, source_id="seed"):
        return StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=source_id,
        )

    def _net_5100(self, source_type):
        total = Decimal("0")
        for entry in JournalEntry.objects.filter(source_type=source_type):
            for line in entry.lines.filter(account__code="5100"):
                total += line.credit - line.debit
        return total

    def test_entry_date_comes_from_document(self):
        """القيد ياخد تاريخ المستند لا تاريخ اليوم."""
        self._layer("60", "100")
        consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            source_type="stock_adjustment",
            source_id="ADJ-1",
            entry_date=date.today() - timedelta(days=1),
        )
        entry = JournalEntry.objects.get(source_type="stock_cost_variance")
        self.assertEqual(entry.entry_date, date.today() - timedelta(days=1))

    def test_other_receipt_layers_keep_their_cost(self):
        """الفرق لا يُحمَّل على تكلفة طبقة استلام أخرى بالاسم."""
        first = self._layer("60", "100", "recv-1")
        other = self._layer("10", "50", "recv-2")
        consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            source_type="stock_adjustment",
            source_id="ADJ-2",
        )
        other.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(other.unit_cost, Decimal("50"))
        self.assertEqual(first.quantity, Decimal("0"))
        self.assertEqual(self._net_5100("stock_cost_variance"), Decimal("1000.00"))

    def test_reverse_cost_variance_journals_clears_5100(self):
        """عكس قيد الفرق بنفس المصدر يصفّر 5100 ويعيد 1200."""
        self._layer("60", "100")
        consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            source_type="stock_adjustment",
            source_id="ADJ-3",
        )
        self.assertEqual(self._net_5100("stock_cost_variance"), Decimal("1000.00"))
        reversals = reverse_cost_variance_journals(
            company=self.company,
            source_type="stock_adjustment",
            source_id="ADJ-3",
            created_by=self.user,
            entry_date=date.today() - timedelta(days=1),
        )
        self.assertEqual(len(reversals), 1)
        self.assertEqual(self._net_5100("stock_cost_variance_reversal"), Decimal("-1000.00"))
        self.assertEqual(
            self._net_5100("stock_cost_variance") + self._net_5100("stock_cost_variance_reversal"),
            Decimal("0"),
        )
        # لا عكس ثانٍ لنفس المستند.
        self.assertEqual(
            reverse_cost_variance_journals(company=self.company, source_type="stock_adjustment", source_id="ADJ-3"),
            [],
        )


class ReversalUnitCostTests(TestCase):
    """قيمة الكمية الراجعة في عكس التحويل: القيمة الدفترية الأصلية."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def _line(self, product_id, batch_id=None, quantity="1", method="FIFO"):
        class _Line:
            pass

        line = _Line()
        line.product_id = product_id
        line.batch_id = batch_id
        line.quantity = Decimal(quantity)
        line.product = Product(company=self.company, name=f"P{product_id}", sku=f"S{product_id}", cost_method=method)
        return line

    def _transfer(self):
        class _Transfer:
            pass

        transfer = _Transfer()
        transfer.company = self.company
        return transfer

    def test_fifo_reversal_uses_book_value_after_variance(self):
        line = self._line(1)
        cost = _reversal_unit_cost(
            transfer=self._transfer(),
            line=line,
            reversal_source=("warehouse_transfer", "WT-1"),
            reversal_line_costs={(1, None): Decimal("700")},
            reversal_variance={1: Decimal("300")},
        )
        self.assertEqual(cost, Decimal("400"))

    def test_fifo_reversal_without_variance_keeps_layer_path(self):
        line = self._line(1)
        self.assertIsNone(
            _reversal_unit_cost(
                transfer=self._transfer(),
                line=line,
                reversal_source=("warehouse_transfer", "WT-1"),
                reversal_line_costs={(1, None): Decimal("700")},
                reversal_variance={},
            )
        )

    def test_cost_map_is_keyed_by_product_and_batch(self):
        """بندان لنفس الصنف بتشغيلتين مختلفتين لكل منهما تكلفته."""
        transfer = self._transfer()
        costs = {(1, 10): Decimal("100"), (1, 11): Decimal("250")}
        first = _reversal_unit_cost(
            transfer=transfer,
            line=self._line(1, batch_id=10, method="AVG"),
            reversal_source=("warehouse_transfer", "WT-2"),
            reversal_line_costs=costs,
            reversal_variance={},
        )
        second = _reversal_unit_cost(
            transfer=transfer,
            line=self._line(1, batch_id=11, method="AVG"),
            reversal_source=("warehouse_transfer", "WT-2"),
            reversal_line_costs=costs,
            reversal_variance={},
        )
        self.assertEqual(first, Decimal("100"))
        self.assertEqual(second, Decimal("250"))
