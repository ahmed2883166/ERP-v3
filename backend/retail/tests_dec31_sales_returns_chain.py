"""٣١ ديسمبر — سلسلة مرتجعات البيع: كل حالة على حدة بأرقامها.

كانت سكربت تشغيل خارجي (`run_returns_chain`). هنا دورة مرتجعات البيع داخل
الـCI: بيع متعدد الأصناف، مرتجع جزئي، مرتجع كامل، مرتجع بعد التحصيل (نقدي)،
مرتجع داخل فترة مقفلة (يُرفض)، وتبديل في نفس اليوم.

المحمي في كل خطوة: أرصدة 1100 و4000/4100 و1200 و5000/5010، وكمية المخزون
مساوية لطبقات التكلفة (لا طبقة ضائعة)، وكل قيد مُرحَّل متوازن.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_account, trial_balance
from core.models import Period
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    Stock,
    StockCostLayer,
)
from retail.services import (
    compute_invoice_totals,
    compute_return_totals,
    create_customer_receipt,
    post_sales_invoice,
    post_sales_return,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening
from warehouses.models import Warehouse

YEAR = 2026


class SalesReturnsChainTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, YEAR)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RA", name="المخزن الافتراضي", is_default=True
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        self.cash.opening_balance = Decimal("100000")
        self.cash.save(update_fields=["opening_balance"])
        post_treasury_opening(self.cash, user=self.user, entry_date=datetime.date(YEAR, 1, 1))
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل المرتجعات", opening_balance=Decimal("0")
        )
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورد المرتجعات", opening_balance=Decimal("0")
        )
        self.p1 = self._product("R1", 500, 100, "صنف مرتجع ١")
        self.p2 = self._product("R2", 300, 60, "صنف مرتجع ٢")
        self._receive(self.p1, 20, 100, datetime.date(YEAR, 1, 5))
        self._receive(self.p2, 20, 60, datetime.date(YEAR, 1, 6))

    # ---- أدوات -------------------------------------------------------

    def _product(self, sku, price, cost, name):
        return Product.objects.create(
            company=self.company,
            name=name,
            sku=sku,
            purchase_price=Decimal(str(cost)),
            sale_price=Decimal(str(price)),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
        )

    def _receive(self, product, quantity, unit_cost, day):
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, invoice_date=day, created_by=self.user
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _balances(self):
        report = trial_balance(self.company, date_from=datetime.date(YEAR, 1, 1), date_to=datetime.date(YEAR, 12, 31))
        return {row["code"]: Decimal(str(row["closing_balance"])) for row in report["rows"]}

    def _delta(self, before, after, codes):
        return sum((after.get(code, Decimal("0")) - before.get(code, Decimal("0")) for code in codes), Decimal("0"))

    def _stock(self, product):
        rows = Stock.objects.filter(company=self.company, branch=self.branch, product=product, warehouse__isnull=False)
        return sum((row.quantity for row in rows), Decimal("0"))

    def _layer_qty(self, product):
        rows = StockCostLayer.objects.filter(company=self.company, branch=self.branch, product=product, quantity__gt=0)
        return sum((row.quantity for row in rows), Decimal("0"))

    def _assert_no_lost_layers(self, label, product, expected_qty):
        self.assertEqual(self._stock(product), Decimal(expected_qty), f"{label}: كمية المخزون")
        self.assertEqual(self._layer_qty(product), Decimal(expected_qty), f"{label}: طبقات التكلفة = الكمية")

    def _assert_entries_balanced(self):
        from accounting.models import JournalEntry, JournalLine

        rows = (
            JournalLine.objects.filter(entry__company=self.company, entry__status=JournalEntry.Status.POSTED)
            .values("entry_id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        bad = [r for r in rows if (r["debit"] or Decimal("0")) != (r["credit"] or Decimal("0"))]
        self.assertEqual(bad, [], "قيود مُرحَّلة غير متوازنة")

    def _sell(self, lines, day, warehouse=None):
        invoice = SalesInvoice.objects.create(
            company=self.company, branch=self.branch, customer=self.customer, invoice_date=day, created_by=self.user
        )
        for product, qty, price in lines:
            SalesInvoiceLine.objects.create(
                invoice=invoice,
                product=product,
                quantity=Decimal(str(qty)),
                unit_price=Decimal(str(price)),
                tax_rate=Decimal("14"),
            )
        compute_invoice_totals(invoice)
        invoice.save()
        post_sales_invoice(invoice, created_by=self.user, warehouse=warehouse or self.wh_a)
        invoice.refresh_from_db()
        return invoice

    def _sales_return(self, invoice, lines, day, treasury=None):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=invoice.customer,
            sales_invoice=invoice,
            return_date=day,
            treasury_account=treasury,
            created_by=self.user,
        )
        for invoice_line, product, qty, price in lines:
            ret.lines.create(
                product=product,
                invoice_line=invoice_line,
                quantity=Decimal(str(qty)),
                unit_price=Decimal(str(price)),
                tax_rate=invoice_line.tax_rate,
            )
        compute_return_totals(ret)
        ret.save()
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        return ret

    # ---- السلسلة -----------------------------------------------------

    def test_sales_returns_chain(self):
        # ١) فاتورة بيع بأصناف متعددة: 6 × 500 + 4 × 300 = 4,200 + ضريبة 14% = 4,788
        before = self._balances()
        invoice = self._sell([(self.p1, 6, 500), (self.p2, 4, 300)], datetime.date(YEAR, 1, 10))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1100"]), Decimal("4788.00"), "١ عملاء 1100")
        self.assertEqual(self._delta(before, after, ["4000"]), Decimal("-4200.00"), "١ إيراد 4000")
        self.assertEqual(self._delta(before, after, ["1200"]), Decimal("-840.00"), "١ مخزون 1200")
        self._assert_no_lost_layers("١ بعد البيع", self.p1, "14")
        self._assert_no_lost_layers("١ بعد البيع", self.p2, "16")
        self._assert_entries_balanced()

        # ٢) مرتجع جزئي: 2 من p1
        line1 = invoice.lines.get(product=self.p1)
        before = self._balances()
        self._sales_return(invoice, [(line1, self.p1, 2, 500)], datetime.date(YEAR, 1, 12))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1100"]), Decimal("-1140.00"), "٢ عملاء 1100")
        self.assertEqual(self._delta(before, after, ["4000", "4100"]), Decimal("1000.00"), "٢ صافي الإيراد")
        self.assertEqual(self._delta(before, after, ["1200"]), Decimal("200.00"), "٢ مخزون 1200")
        self.assertEqual(self._delta(before, after, ["5000", "5010"]), Decimal("-200.00"), "٢ تكلفة المبيعات")
        self._assert_no_lost_layers("٢ بعد المرتجع الجزئي", self.p1, "16")
        self._assert_entries_balanced()

        # ٣) مرتجع كامل للباقي: 4 من p1 و4 من p2
        line2 = invoice.lines.get(product=self.p2)
        before = self._balances()
        self._sales_return(
            invoice,
            [(line1, self.p1, 4, 500), (line2, self.p2, 4, 300)],
            datetime.date(YEAR, 1, 13),
        )
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1100"]), Decimal("-3648.00"), "٣ عملاء 1100")
        self.assertEqual(self._delta(before, after, ["4000", "4100"]), Decimal("3200.00"), "٣ صافي الإيراد")
        self._assert_no_lost_layers("٣ بعد المرتجع الكامل", self.p1, "20")
        self._assert_no_lost_layers("٣ بعد المرتجع الكامل", self.p2, "20")
        self.assertEqual(after.get("1100", Decimal("0")), Decimal("0.00"), "٣ ذمة العميل رجعت صفر")
        self._assert_entries_balanced()

        # ٤) مرتجع بعد التحصيل: بيع ثم تحصيل كامل ثم مرتجع نقدي
        paid_invoice = self._sell([(self.p1, 2, 500)], datetime.date(YEAR, 1, 15))
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=paid_invoice.total,
            receipt_date=datetime.date(YEAR, 1, 16),
            allocations=[{"invoice": paid_invoice.pk, "amount": paid_invoice.total}],
            created_by=self.user,
        )
        before = self._balances()
        paid_line = paid_invoice.lines.get(product=self.p1)
        ret = self._sales_return(
            paid_invoice, [(paid_line, self.p1, 2, 500)], datetime.date(YEAR, 1, 17), treasury=self.cash
        )
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1000"]), Decimal("-1140.00"), "٤ نقدية 1000")
        self.assertEqual(self._delta(before, after, ["1100"]), Decimal("0.00"), "٤ عملاء 1100")
        self.assertGreater(ret.refund_cash_amount or Decimal("0"), Decimal("0"), "٤ المردود النقدي مسجّل")
        self._assert_entries_balanced()

        # ٥) مرتجع داخل فترة مقفلة يُرفض
        closed_invoice = self._sell([(self.p1, 1, 500)], datetime.date(YEAR, 1, 19))
        closed_line = closed_invoice.lines.get(product=self.p1)
        period = (
            Period.objects.filter(fiscal_year=self.fy, start_date__lte=datetime.date(YEAR, 1, 20))
            .order_by("start_date")
            .first()
        )
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        try:
            # الرفض المطلوب هو رفض الفترة المقفلة برسالتها، لا أي استثناء:
            # `assertRaises(Exception)` كان يمرّ على انهيار داخلي كذلك.
            with self.assertRaisesRegex(ValueError, "مقفلة — لا يمكن الترحيل بتاريخ"):
                self._sales_return(closed_invoice, [(closed_line, self.p1, 1, 500)], datetime.date(YEAR, 1, 19))
        finally:
            period.is_closed = False
            period.save(update_fields=["is_closed"])

        # ٦) تبديل: مرتجع صنف وبيع بديل في نفس اليوم
        swap_invoice = self._sell([(self.p1, 1, 500)], datetime.date(YEAR, 1, 21))
        swap_line = swap_invoice.lines.get(product=self.p1)
        before = self._balances()
        self._sales_return(swap_invoice, [(swap_line, self.p1, 1, 500)], datetime.date(YEAR, 1, 22))
        self._sell([(self.p2, 1, 300)], datetime.date(YEAR, 1, 22))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["4000", "4100"]), Decimal("200.00"), "٦ صافي الإيراد")
        self.assertEqual(self._delta(before, after, ["1200"]), Decimal("40.00"), "٦ مخزون 1200 (رجع p1 وطلع p2)")
        self._assert_no_lost_layers("٦ بعد التبديل", self.p1, "19")
        self._assert_no_lost_layers("٦ بعد التبديل", self.p2, "19")
        self._assert_entries_balanced()
