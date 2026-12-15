"""fixes14 G — N-04/N-05/N-06.

N-04: رصيد الخزينة التشغيلي = رصيد الدليل بعد العكس وعكس العكس
(وسلسلة أعمق) مع رصيد افتتاحي مخزّن.
N-05: قيد بتاريخ سابق يحدّث الأرصدة الشهرية المخزّنة للشهور التالية
(الافتتاح والختام) لا شهره وحده.
N-06: توازن القيد بالعملة الأجنبية والأساسية معًا عند فروق تقريب
التحويل، ورفض ما تجاوز حد التقريب، وعكس القيد يصفّر العملتين.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import AccountPeriodBalance, JournalEntry
from accounting.services import (
    _stored_trial_balance,
    effective_journal_lines,
    get_account,
    post_journal,
    reverse_journal,
    trial_balance,
)
from core.services import get_or_create_currency
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction, treasury_reconciliation


class TreasuryReversalChainTests(TestCase):
    """N-04: قبض/صرف ثم عكس ثم عكس العكس ثم عكس ثالث — في كل خطوة
    الرصيد التشغيلي = الدليل (افتتاحي 20,000 + صافي القيود)."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("20000"),
            current_balance=Decimal("20000"),
        )
        self.today = datetime.date.today()

    def _assert_reconciled(self, expected):
        self.cash.refresh_from_db()
        row = treasury_reconciliation(self.company)[0]
        self.assertEqual(self.cash.current_balance, Decimal(expected))
        self.assertEqual(Decimal(row["current_balance"]), Decimal(expected))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal(expected))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_receipt_reversal_chain_depth_three(self):
        self._assert_reconciled("20000")
        receipt = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="قبض",
            created_by=self.user,
        )
        self._assert_reconciled("25000")
        reversal = reverse_journal(receipt.journal_entry, created_by=self.user)
        self._assert_reconciled("20000")
        # عكس العكس يعيد أثر القبض في الطرفين.
        reversal2 = reverse_journal(reversal, created_by=self.user)
        self._assert_reconciled("25000")
        # وعكس ثالث يلغيه من جديد — العمق الفردي ملغًى.
        reverse_journal(reversal2, created_by=self.user)
        self._assert_reconciled("20000")

    def test_payment_reversal_of_reversal(self):
        payment = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="صرف",
            created_by=self.user,
        )
        self._assert_reconciled("15000")
        reversal = reverse_journal(payment.journal_entry, created_by=self.user)
        self._assert_reconciled("20000")
        reverse_journal(reversal, created_by=self.user)
        self._assert_reconciled("15000")


class BackdatedMonthlyBalancesTests(TestCase):
    """N-05: قيود فبراير ومارس مخزّنة، ثم قيد رجعي في يناير —
    افتتاح/ختام فبراير ومارس يتحدثان، والمخزّن = الحي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    def _post(self, entry_date, debit_account, credit_account, amount):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار",
            lines=[
                {"account": debit_account, "debit": Decimal(str(amount)), "credit": Decimal("0")},
                {"account": credit_account, "debit": Decimal("0"), "credit": Decimal(str(amount))},
            ],
            confirm_negative_treasury=True,
        )

    def _row(self, account, month):
        return AccountPeriodBalance.objects.get(company=self.company, account=account, year=2026, month=month)

    def test_backdated_entry_updates_following_months(self):
        self._post(datetime.date(2026, 2, 10), self.cash, self.revenue, 500)
        self._post(datetime.date(2026, 3, 5), self.expense, self.cash, 200)
        # قبل القيد الرجعي: افتتاح فبراير 0 وختام مارس 300.
        self.assertEqual(self._row(self.cash, 2).opening, Decimal("0"))
        self.assertEqual(self._row(self.cash, 3).closing, Decimal("300"))

        self._post(datetime.date(2026, 1, 15), self.cash, self.revenue, 1000)

        jan = self._row(self.cash, 1)
        self.assertEqual((jan.opening, jan.debit, jan.closing), (Decimal("0"), Decimal("1000"), Decimal("1000")))
        feb = self._row(self.cash, 2)
        self.assertEqual((feb.opening, feb.debit, feb.closing), (Decimal("1000"), Decimal("500"), Decimal("1500")))
        mar = self._row(self.cash, 3)
        self.assertEqual((mar.opening, mar.credit, mar.closing), (Decimal("1500"), Decimal("200"), Decimal("1300")))
        # الطرف الدائن أيضًا: إيراد فبراير افتتاحه -1000.
        rev_feb = self._row(self.revenue, 2)
        self.assertEqual((rev_feb.opening, rev_feb.closing), (Decimal("-1000"), Decimal("-1500")))
        # المخزّن لنطاق يناير–مارس = الحي تمامًا.
        stored = _stored_trial_balance(
            self.company, date_from=datetime.date(2026, 1, 1), date_to=datetime.date(2026, 3, 31)
        )
        live = trial_balance(self.company, date_from=datetime.date(2026, 1, 1), date_to=datetime.date(2026, 3, 31))
        self.assertIsNotNone(stored)
        self.assertEqual(stored, live)

    def test_backdated_reversal_updates_following_months(self):
        entry = self._post(datetime.date(2026, 2, 10), self.cash, self.revenue, 500)
        self._post(datetime.date(2026, 3, 5), self.cash, self.revenue, 300)
        self.assertEqual(self._row(self.cash, 3).closing, Decimal("800"))
        # العكس يقع في يوم العكس (لا في فبراير): الأصل يبقى في شهره
        # وقيد العكس يظهر في شهر تنفيذه.
        reverse_journal(entry)
        feb = self._row(self.cash, 2)
        self.assertEqual((feb.debit, feb.credit, feb.closing), (Decimal("500"), Decimal("0"), Decimal("500")))
        mar = self._row(self.cash, 3)
        self.assertEqual((mar.opening, mar.closing), (Decimal("500"), Decimal("800")))
        today = datetime.date.today()
        if today.year == 2026:
            rev = self._row(self.cash, today.month)
            self.assertEqual((rev.debit, rev.credit), (Decimal("0"), Decimal("500")))


class FxRoundingBalanceTests(TestCase):
    """N-06: فروق تقريب التحويل لا تكسر توازن أيٍّ من العملتين."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = datetime.date.today()
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    def _totals(self, entry):
        agg = entry.lines.aggregate(
            debit=Sum("debit"), credit=Sum("credit"), debit_fc=Sum("debit_fc"), credit_fc=Sum("credit_fc")
        )
        return agg

    def test_fc_lines_rounding_dust_absorbed_base_and_fc_balanced(self):
        # 3×0.01$ مدين بسعر 48.505: كل سطر 0.49 (0.48505→0.49)
        # المجموع 1.47؛ الدائن 0.03$ = 1.46 (1.45515→1.46).
        # فرق تقريب 0.01 يُمتص في أكبر سطر دائن: الأساسي متوازن
        # 1.47=1.47 والأجنبي متوازن 0.03=0.03.
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد دولاري بفروق تقريب",
            currency=self.usd,
            exchange_rate=Decimal("48.505"),
            lines=[
                {"account": self.bank, "debit_fc": Decimal("0.01")},
                {"account": self.expense, "debit_fc": Decimal("0.01")},
                {"account": self.expense, "debit_fc": Decimal("0.01")},
                {"account": self.revenue, "credit_fc": Decimal("0.03")},
            ],
        )
        totals = self._totals(entry)
        self.assertEqual(totals["debit"], Decimal("1.47"))
        self.assertEqual(totals["credit"], Decimal("1.47"))
        self.assertEqual(totals["debit_fc"], Decimal("0.03"))
        self.assertEqual(totals["credit_fc"], Decimal("0.03"))
        # عكس القيد يصفّر العملتين معًا بالمليم نفسه.
        reverse_journal(entry, created_by=self.user)
        agg = effective_journal_lines(self.company).aggregate(
            debit=Sum("debit"), credit=Sum("credit"), debit_fc=Sum("debit_fc"), credit_fc=Sum("credit_fc")
        )
        self.assertEqual(agg["debit"], agg["credit"])
        self.assertEqual(agg["debit_fc"], agg["credit_fc"])
        bank = (
            effective_journal_lines(self.company)
            .filter(account=self.bank)
            .aggregate(debit=Sum("debit"), credit=Sum("credit"), debit_fc=Sum("debit_fc"), credit_fc=Sum("credit_fc"))
        )
        self.assertEqual(bank["debit"] - bank["credit"], Decimal("0"))
        self.assertEqual(bank["debit_fc"] - bank["credit_fc"], Decimal("0"))

    def test_base_only_lines_derive_fc_balanced(self):
        # أساسي فقط بسعر 48.50: مدين 100.00 → 2.06$،
        # دائنان 50.00 → 1.03$ لكل منهما. العملتان متوازنتان.
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد دولاري بمبالغ أساسية",
            currency=self.usd,
            exchange_rate=Decimal("48.50"),
            lines=[
                {"account": self.bank, "debit": Decimal("100.00")},
                {"account": self.revenue, "credit": Decimal("50.00")},
                {"account": self.revenue, "credit": Decimal("50.00")},
            ],
        )
        totals = self._totals(entry)
        self.assertEqual(totals["debit"], totals["credit"])
        self.assertEqual(totals["debit_fc"], Decimal("2.06"))
        self.assertEqual(totals["credit_fc"], Decimal("2.06"))

    def test_unbalanced_beyond_rounding_refused(self):
        # أجنبي غير متوازن بما يتجاوز قرشين: مرفوض ولا قيد.
        with self.assertRaises(ValueError):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="قيد دولاري غير متوازن",
                currency=self.usd,
                exchange_rate=Decimal("48.50"),
                lines=[
                    {"account": self.bank, "debit_fc": Decimal("100.00")},
                    {"account": self.revenue, "credit_fc": Decimal("99.90")},
                ],
            )
        # أساسي غير متوازن بما يتجاوز حد التقريب رغم توازن الأجنبي
        # ظاهريًا بمبالغ مزدوجة متناقضة: مرفوض أيضًا.
        with self.assertRaises(ValueError):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="قيد دولاري متناقض",
                currency=self.usd,
                exchange_rate=Decimal("48.50"),
                lines=[
                    {"account": self.bank, "debit": Decimal("4850.00"), "debit_fc": Decimal("100.00")},
                    {"account": self.revenue, "credit": Decimal("4800.00"), "credit_fc": Decimal("100.00")},
                ],
            )
        self.assertEqual(JournalEntry.objects.count(), 0)
