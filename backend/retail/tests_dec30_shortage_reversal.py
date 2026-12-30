"""عكس تحويل استُلم بنقص: العجز يرجع من المخزن العابر مع العكس.

التحويل المشحون ١٠ والمستلم ٨ والمُغلق بعجز ٢: العكس كان يرجّع ٨ فقط،
فيبقى ٢ في المخزن العابر أبدًا — كمية وهمية في تقارير المخزون وقيمة
٢٠٠ في 1200 بفرع الوجهة بلا بضاعة تقابلها. الآن يرجع العجز لمخزن
المصدر بطبقات شحنه نفسها، وبداخل قيد العكس نفسه (قيد واحد للمستند).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from core.models import Branch
from retail.models import Product, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import (
    create_opening_stock,
    receive_stock_transfer,
    reverse_stock_transfer,
    ship_stock_transfer,
)
from retail.tests import make_company


class ShortageReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة عجز", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )

    def _opening(self, product, qty, cost):
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            opening_date=self.today,
            created_by=self.user,
        )

    def _short_receipt(self, product, shipped="10", received="8"):
        """تحويل مشحون ومستلم بنقص ومُغلق — يعيد (التحويل، بنده)."""
        self._seq += 1
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-SHR-{self._seq}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(shipped))
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": received}],
            receipt_date=self.today,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        line.refresh_from_db()
        return transfer, line

    def _qty(self, branch, product, warehouse=None):
        rows = Stock.objects.filter(branch=branch, product=product)
        if warehouse is not None:
            rows = rows.filter(warehouse=warehouse)
        return sum((row.quantity for row in rows), Decimal("0"))

    def _value(self, branch, product, warehouse=None):
        rows = Stock.objects.filter(branch=branch, product=product)
        if warehouse is not None:
            rows = rows.filter(warehouse=warehouse)
        return sum((row.book_value for row in rows), Decimal("0"))

    def _inventory_balance(self, branch):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code="1200", branch=branch)
        return sum((row.debit - row.credit for row in rows), Decimal("0"))

    def test_reversal_returns_the_shortage_from_transit(self):
        product = self._product("SHR-REV")
        self._opening(product, 10, 100)
        transfer, line = self._short_receipt(product)
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED_WITH_DISCREPANCY)
        self.assertEqual(line.in_transit_quantity, Decimal("2"))
        self.assertEqual(self._qty(self.branch2, product, transfer.transit_warehouse), Decimal("2"))

        reverse_stock_transfer(transfer, created_by=self.user, reason="التحويل اتلغى")

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.REVERSED)
        # العابر صفر كمية وقيمة، والوجهة رجعت صفر، والمصدر رجع ١٠.
        self.assertEqual(self._qty(self.branch2, product, transfer.transit_warehouse), Decimal("0"))
        self.assertEqual(self._value(self.branch2, product, transfer.transit_warehouse), Decimal("0"))
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"))
        self.assertEqual(self._qty(self.branch, product), Decimal("10"))
        self.assertEqual(self._value(self.branch, product), Decimal("1000"))

    def test_shortage_return_is_inside_the_reversal_entry_only(self):
        product = self._product("SHR-JOURNAL")
        self._opening(product, 10, 100)
        transfer, _line = self._short_receipt(product)
        self.assertEqual(self._inventory_balance(self.branch2), Decimal("1000"))

        reversal = reverse_stock_transfer(transfer, created_by=self.user, reason="إلغاء")

        # قيد واحد للمستند العكسي: لا قيد منفصل للعجز ولا قيد مزدوج.
        self.assertEqual(
            JournalEntry.objects.filter(
                company=self.company, source_type="stock_transfer", source_id=reversal.number
            ).count(),
            1,
        )
        self.assertFalse(
            JournalEntry.objects.filter(company=self.company, source_type="stock_transfer_shortage_return").exists()
        )
        entry = JournalEntry.objects.get(company=self.company, source_type="stock_transfer", source_id=reversal.number)
        inventory_debits = sum((row.debit for row in entry.lines.filter(account__code="1200")), Decimal("0"))
        # ٨ مستلمة من مخزن الوجهة + ٢ عجز من المخزن العابر، كلها بتكلفتها.
        self.assertEqual(inventory_debits, Decimal("1000"))
        # أرصدة 1200 لكل فرع رجعت لما قبل التحويل: المصدر ١٠٠٠ والوجهة صفر.
        self.assertEqual(self._inventory_balance(self.branch), Decimal("1000"))
        self.assertEqual(self._inventory_balance(self.branch2), Decimal("0"))

    def test_shortage_returns_at_its_own_shipment_cost(self):
        """العجز يرجع بتكلفة شحنته لا بتكلفة طبقة أخرى في العابر."""
        product = self._product("SHR-COST")
        self._opening(product, 20, 100)
        first, first_line = self._short_receipt(product, shipped="5", received="3")
        self._seq += 1
        second = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-SHR-{self._seq}",
            transfer_date=self.today,
        )
        second_line = StockTransferLine.objects.create(transfer=second, product=product, quantity=Decimal("5"))
        ship_stock_transfer(second, created_by=self.user)
        receive_stock_transfer(
            second,
            lines_data=[{"transfer_line": second_line.pk, "quantity_received": "5"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        # طبقة ثانية أغلى في العابر: ٢ من الشحنة الأولى (١٠٠) باقية.
        reverse_stock_transfer(first, created_by=self.user, reason="إلغاء الشحنة الأولى")

        first.refresh_from_db()
        self.assertEqual(self._qty(self.branch2, product, first.transit_warehouse), Decimal("0"))
        # المصدر: ٢٠ افتتاحي − ٥ الشحنة الثانية (ما زالت عند الوجهة) = ١٥.
        self.assertEqual(self._qty(self.branch, product), Decimal("15"))
        self.assertEqual(self._value(self.branch, product), Decimal("1500"))
        # والوجهة: ٥ الشحنة الثانية + صفر من الأولى (رجعت كلها بما فيها العجز).
        self.assertEqual(self._qty(self.branch2, product), Decimal("5"))
        self.assertEqual(self._value(self.branch2, product), Decimal("500"))
        layers = list(
            StockCostLayer.objects.filter(
                company=self.company, branch=self.branch, product=product, quantity__gt=0
            ).order_by("id")
        )
        self.assertTrue(all(row.unit_cost == Decimal("100") for row in layers))
