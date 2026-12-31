"""٣١ ديسمبر — سلسلة عجز التحويل: العجز يرجع للمصدر عند العكس.

كانت سكربت تشغيل خارجي (`run_shortage_chain`) بـ٣٠ فحصًا. هنا نفس السلسلة
بنفس الأرقام داخل الـCI: تحويل ١٥ مشحون → ١٣ مستلم → إغلاق بعجز ٢، ثم عكس.

المحمي: العجز ٢ كان يفضل في المخزن العابر بعد العكس (كمية وقيمة وهمية في
1200 بفرع الوجهة). المطلوب أن يرجع لمخزن المصدر بطبقات شحنه، وبداخل قيد
العكس نفسه، والعابر يبقى صفر — بلا قيد إضافي للعجز.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from core.models import Branch
from core.services import create_fiscal_year
from retail.models import Product, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import (
    create_opening_stock,
    receive_stock_transfer,
    reverse_stock_transfer,
    ship_stock_transfer,
)
from retail.tests import make_company

TODAY = datetime.date(2026, 12, 20)


class ShortageChainTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, TODAY.year)
        self.branch2 = Branch.objects.create(company=self.company, name="فرع الوجهة", is_main=False)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف العجز",
            sku="SHORT-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )

    # ---- أدوات القياس -------------------------------------------------

    def _qty(self, branch):
        return sum((row.quantity for row in Stock.objects.filter(branch=branch, product=self.product)), Decimal("0"))

    def _value(self, branch):
        return sum((row.book_value for row in Stock.objects.filter(branch=branch, product=self.product)), Decimal("0"))

    def _inventory_1200(self, branch):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code="1200", branch=branch)
        return sum((row.debit - row.credit for row in rows), Decimal("0"))

    def _layers(self):
        rows = StockCostLayer.objects.filter(company=self.company, product=self.product, quantity__gt=0)
        return [(row.quantity, row.unit_cost) for row in rows]

    def _assert_entries_balanced(self):
        rows = (
            JournalLine.objects.filter(entry__company=self.company, entry__status=JournalEntry.Status.POSTED)
            .values("entry_id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        unbalanced = [r for r in rows if (r["debit"] or Decimal("0")) != (r["credit"] or Decimal("0"))]
        self.assertEqual(unbalanced, [], "قيود مُرحَّلة غير متوازنة")

    # ---- السلسلة ------------------------------------------------------

    def test_shortage_returns_to_source_and_transit_is_emptied(self):
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("15"),
            unit_cost=Decimal("100"),
            opening_date=TODAY,
            created_by=self.user,
        )
        self.assertEqual(self._qty(self.branch), Decimal("15.00"), "١ المصدر بعد الافتتاحي: كمية")
        self.assertEqual(self._value(self.branch), Decimal("1500.00"), "١ المصدر بعد الافتتاحي: قيمة")
        self.assertEqual(self._inventory_1200(self.branch), Decimal("1500.00"), "١ المصدر: 1200")

        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number="SHORT-TR1",
            transfer_date=TODAY,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("15"))
        entries_before = set(JournalEntry.objects.filter(company=self.company).values_list("id", flat=True))
        ship_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(self._qty(self.branch), Decimal("0.00"), "٢ بعد الشحن: المصدر صفر")
        self.assertEqual(self._inventory_1200(self.branch), Decimal("0.00"), "٢ بعد الشحن: 1200 المصدر صفر")

        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "13"}],
            receipt_date=TODAY,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED_WITH_DISCREPANCY)
        self.assertEqual(line.in_transit_quantity, Decimal("2.00"), "٢ كمية العجز في بند التحويل")
        self.assertEqual(self._qty(self.branch2) - Decimal("13"), Decimal("2.00"), "٢ العابر في فرع الوجهة")
        self.assertEqual(self._qty(self.branch2), Decimal("15.00"), "٢ الوجهة: كمية مستلمة")
        self.assertEqual(self._inventory_1200(self.branch2), Decimal("1500.00"), "٢ الوجهة: 1200")
        self.assertEqual(self._qty(self.branch), Decimal("0.00"), "٢ المصدر: كمية")
        self._assert_entries_balanced()

        reverse_stock_transfer(transfer, created_by=self.user, reason="التحويل اتلغى")
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.REVERSED, "٣ حالة التحويل بعد العكس")
        self.assertEqual(self._qty(self.branch2), Decimal("0.00"), "٣ العابر بعد العكس: كمية")
        self.assertEqual(self._value(self.branch2), Decimal("0.00"), "٣ العابر بعد العكس: قيمة")
        self.assertEqual(self._inventory_1200(self.branch2), Decimal("0.00"), "٣ 1200 الوجهة بعد العكس")
        self.assertEqual(self._qty(self.branch), Decimal("15.00"), "٣ المصدر رجع ١٥ كاملة (بما فيها العجز ٢)")
        self.assertEqual(self._value(self.branch), Decimal("1500.00"), "٣ المصدر: قيمة")
        self.assertEqual(self._inventory_1200(self.branch), Decimal("1500.00"), "٣ المصدر: 1200")
        layers = self._layers()
        self.assertEqual(sum((q for q, _c in layers), Decimal("0")), Decimal("15.00"), "٣ مجموع الطبقات رجع ١٥")
        self.assertEqual(sum((q * c for q, c in layers), Decimal("0")), Decimal("1500.00"), "٣ قيمة الطبقات رجعت ١٬٥٠٠")
        self.assertTrue(all(c == Decimal("100") for _q, c in layers), "٣ كل الطبقات بتكلفة الشحن الأصلية ١٠٠")
        self._assert_entries_balanced()

        transit_rows = Stock.objects.filter(company=self.company, warehouse__is_transit=True).exclude(quantity=0)
        self.assertEqual(transit_rows.count(), 0, "٤ لا رصيد متبقٍّ في أي مخزن عابر")

        entries = list(JournalEntry.objects.filter(company=self.company).exclude(id__in=entries_before).order_by("id"))
        self.assertEqual(len(entries), 2, "٥ عدد قيود التحويل (شحن + عكس)")
        for entry in entries:
            debit = sum((ln.debit for ln in entry.lines.all()), Decimal("0"))
            credit = sum((ln.credit for ln in entry.lines.all()), Decimal("0"))
            self.assertEqual(debit - credit, Decimal("0"), f"٥ القيد {entry.number} متوازن")
