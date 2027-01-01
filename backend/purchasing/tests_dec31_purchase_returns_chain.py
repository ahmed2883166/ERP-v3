"""٣١ ديسمبر — سلسلة مردودات المشتريات: الأثر الدفتري والمخزني لكل حالة.

كانت السلسلة جزءًا من سكربت تشغيل خارجي (`run_returns_chain`). هنا داخل
الـCI: مردود جزئي، مردود كامل للباقي، مردود بعد سداد الفاتورة (رصيد المورد
يصبح مدينًا)، ومردود بعد صرف البضاعة (يُرفض).

المحمي: 1200 ينقص بتكلفة البند، 2000 يزيد بقيمته مع الضريبة، وطبقات التكلفة
تساوي كمية المخزون بعد كل خطوة — لا طبقة ضائعة ولا مخزون بلا طبقة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_account, trial_balance
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import create_supplier_payment, post_purchase_invoice, post_purchase_return
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockCostLayer
from retail.services import compute_invoice_totals, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening
from warehouses.models import Warehouse

YEAR = 2026


class PurchaseReturnsChainTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, YEAR)
        self.wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="PRA", name="المخزن الافتراضي", is_default=True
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
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورد المرتجعات", opening_balance=Decimal("0")
        )
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل الصرف", opening_balance=Decimal("0")
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مردود",
            sku="P3",
            purchase_price=Decimal("100"),
            sale_price=Decimal("400"),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
        )

    # ---- أدوات -------------------------------------------------------

    def _receive(self, quantity, unit_cost, day):
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, invoice_date=day, created_by=self.user
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _return(self, invoice, quantity, number, day):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=number,
            return_date=day,
            created_by=self.user,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def _balances(self):
        report = trial_balance(self.company, date_from=datetime.date(YEAR, 1, 1), date_to=datetime.date(YEAR, 12, 31))
        return {row["code"]: Decimal(str(row["closing_balance"])) for row in report["rows"]}

    def _delta(self, before, after, codes):
        return sum((after.get(code, Decimal("0")) - before.get(code, Decimal("0")) for code in codes), Decimal("0"))

    def _assert_no_lost_layers(self, label, expected_qty):
        stock = sum(
            (
                row.quantity
                for row in Stock.objects.filter(
                    company=self.company, branch=self.branch, product=self.product, warehouse__isnull=False
                )
            ),
            Decimal("0"),
        )
        layers = sum(
            (
                row.quantity
                for row in StockCostLayer.objects.filter(
                    company=self.company, branch=self.branch, product=self.product, quantity__gt=0
                )
            ),
            Decimal("0"),
        )
        self.assertEqual(stock, Decimal(expected_qty), f"{label}: كمية المخزون")
        self.assertEqual(layers, Decimal(expected_qty), f"{label}: طبقات التكلفة = الكمية")

    def _assert_entries_balanced(self):
        from accounting.models import JournalEntry, JournalLine

        rows = (
            JournalLine.objects.filter(entry__company=self.company, entry__status=JournalEntry.Status.POSTED)
            .values("entry_id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        bad = [r for r in rows if (r["debit"] or Decimal("0")) != (r["credit"] or Decimal("0"))]
        self.assertEqual(bad, [], "قيود مُرحَّلة غير متوازنة")

    def _sell_all(self, quantity, day):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(str(quantity)),
            unit_price=Decimal("400"),
            tax_rate=Decimal("14"),
        )
        compute_invoice_totals(invoice)
        invoice.save()
        post_sales_invoice(invoice, created_by=self.user, warehouse=self.wh)

    # ---- السلسلة -----------------------------------------------------

    def test_purchase_returns_chain(self):
        invoice = self._receive(10, 100, datetime.date(YEAR, 2, 1))

        # ١) مردود جزئي: 3 وحدات
        before = self._balances()
        self._return(invoice, 3, "PR1", datetime.date(YEAR, 2, 3))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1200"]), Decimal("-300.00"), "ب١ مخزون 1200")
        self.assertEqual(self._delta(before, after, ["2000"]), Decimal("342.00"), "ب١ موردون 2000 مع الضريبة")
        self._assert_no_lost_layers("ب١ بعد المردود الجزئي", "7")
        self._assert_entries_balanced()

        # ٢) مردود كامل للباقي
        before = self._balances()
        self._return(invoice, 7, "PR2", datetime.date(YEAR, 2, 4))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["1200"]), Decimal("-700.00"), "ب٢ مخزون 1200")
        self.assertEqual(self._delta(before, after, ["2000"]), Decimal("798.00"), "ب٢ موردون 2000 مع الضريبة")
        self._assert_no_lost_layers("ب٢ بعد المردود الكامل", "0")

        # ٣) مردود بعد السداد: الفاتورة مسددة بالكامل → رصيد المورد مدين
        invoice3 = self._receive(5, 100, datetime.date(YEAR, 2, 6))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 2, 7),
            amount=invoice3.total,
            allocations=[{"invoice": invoice3.pk, "amount": invoice3.total}],
            user=self.user,
        )
        before = self._balances()
        self._return(invoice3, 5, "PR3", datetime.date(YEAR, 2, 8))
        after = self._balances()
        self.assertEqual(self._delta(before, after, ["2000"]), Decimal("570.00"), "ب٣ موردون 2000 يصبح مدينًا")
        self._assert_entries_balanced()

        # ٤) مردود بعد صرف البضاعة يُرفض
        invoice4 = self._receive(4, 100, datetime.date(YEAR, 2, 10))
        self._sell_all(4, datetime.date(YEAR, 2, 11))
        pr4 = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice4,
            number="PR4",
            return_date=datetime.date(YEAR, 2, 12),
            created_by=self.user,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr4,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        # الرفض المطلوب هو رفض الكمية بلا مخزون كافٍ — برسالة تحقق محددة،
        # لا أي استثناء. `assertRaises(Exception)` هنا كان يمرّ على انهيار
        # داخلي (TypeError) بنفس سهولة التحقق، فلا يثبت شيئًا.
        with self.assertRaisesRegex(ValueError, "الكمية المتاحة من صنف مردود غير كافية لإلغاء الاستلام"):
            post_purchase_return(pr4, user=self.user)
