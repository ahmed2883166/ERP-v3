"""تحويل بين مخزنين في نفس الفرع لا يغيّر 1200 ولا قيمة مخزون الفرع.

تقرير وكيل الموارد البشرية: «تحويل بين مخزنين في نفس الفرع بيعمل فرق بين
قيمة المخزون ورصيد 1200». هذا التست يقيس الأثر بالأرقام على الحالتين:
نفس الفرع (لا قيد ولا تغيّر قيمة) وبين فرعين (قيد على مستند التحويل
بتاريخ الحركة، وصافي 1200 على مستوى الشركة صفر).
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from core.models import Branch
from retail.costing import stock_values_for_rows
from retail.models import Product, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer
from retail.tests import make_company
from warehouses.models import Warehouse


def _balance_1200(company):
    row = JournalLine.objects.filter(entry__company=company, account__code="1200").aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


class SameBranchTransferValueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="SA", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="SB", name="مخزن ب")
        cls.wh_c = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="SC", name="مخزن الفرع الثاني", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف التحويل الداخلي",
            sku="SB-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh_a,
            product=cls.product,
            quantity=Decimal("10"),
            average_cost=Decimal("10"),
            average_cost_initialized=True,
            book_value=Decimal("100"),
        )
        StockCostLayer.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh_a,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="seed-sb-1",
        )

    def _transfer(self, to_warehouse, quantity="4", date=None):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.wh_a.branch,
            to_branch=to_warehouse.branch,
            from_warehouse=self.wh_a,
            to_warehouse=to_warehouse,
            transfer_date=date or datetime.date(2026, 12, 20),
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(quantity))
        return post_stock_transfer(transfer, created_by=self.user)

    def _branch_value(self, branch):
        stocks = list(Stock.objects.filter(company=self.company, branch=branch))
        return sum(stock_values_for_rows(company=self.company, stocks=stocks).values(), Decimal("0"))

    def test_same_branch_transfer_leaves_1200_and_branch_value_untouched(self):
        before_value = self._branch_value(self.branch)
        before_ledger = _balance_1200(self.company)

        transfer = self._transfer(self.wh_b)

        self.assertEqual(_balance_1200(self.company), before_ledger)
        self.assertEqual(self._branch_value(self.branch), before_value)
        self.assertFalse(
            JournalEntry.objects.filter(source_type="stock_transfer", source_id=transfer.number).exists(),
            "تحويل داخل الفرع لا يقيّد على 1200",
        )

    def test_cross_branch_transfer_posts_one_entry_on_the_document_date(self):
        transfer = self._transfer(self.wh_c, date=datetime.date(2026, 11, 15))

        entry = JournalEntry.objects.get(source_type="stock_transfer", source_id=transfer.number)
        self.assertEqual(entry.entry_date, datetime.date(2026, 11, 15))
        # على مستوى الشركة 1200 لا يتغيّر: دائن فرع المصدر / مدين فرع الوجهة.
        self.assertEqual(_balance_1200(self.company), Decimal("0.00"))
        self.assertEqual(self._branch_value(self.branch2), Decimal("40.00"))
        self.assertEqual(self._branch_value(self.branch), Decimal("60.00"))


class SameBranchTransferRoundingTests(TestCase):
    """تكلفة بكسر قرش: هل يتحرك مجموع قيمة طبقات الفرع بلا قيد مقابل؟"""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RA", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="RB", name="مخزن ب")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف كسر القرش",
            sku="RB-1",
            purchase_price=Decimal("1.2345"),
            sale_price=Decimal("2"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh_a,
            product=cls.product,
            quantity=Decimal("3"),
            book_value=Decimal("3.70"),
        )
        StockCostLayer.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh_a,
            product=cls.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("1.2345"),
            source_type="test",
            source_id="seed-rb-1",
        )

    def _layer_value(self):
        return sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(company=self.company)),
            Decimal("0"),
        )

    def test_same_branch_transfer_keeps_the_branch_layer_value(self):
        before = self._layer_value()
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date(2026, 12, 20),
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("3"))
        post_stock_transfer(transfer, created_by=self.user)

        self.assertEqual(self._layer_value(), before)
