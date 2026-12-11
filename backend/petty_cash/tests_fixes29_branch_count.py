"""fixes29: قيود صندوق النثريات على فرع الصندوق، وsource_id للمستند، وتاريخ الجرد.

1) مصروف الصندوق وفروقات الجرد كانت تُرحَّل بلا branch= فتهبط على مستوى
   الشركة (branch=NULL) بينما التمويل مسجّل على فرع الخزينة — فيفوت
   ميزان الفرع المصروف كله.
2) source_id كان pk الصندوق في كل مصروف/جرد، فيتشابه مصدر كل قيود
   الصندوق الواحد؛ صار pk المستند نفسه.
3) جرد بتاريخ قبل تمويل الصندوق (أو قبل آخر جرد، أو مكرر في نفس اليوم)
   كان يقارن برصيد صفر/قديم فيفتح «زيادة جرد» دائن 4200 بلا أساس.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction

from accounting.models import JournalEntry
from accounting.services import get_account
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import PettyCashCount
from .services import count_fund
from .tests import PettyCashTestBase


class PettyCashBranchJournalTests(PettyCashTestBase):
    """قيود الصندوق على فرع الصندوق + source_id للمستند."""

    def setUp(self):
        super().setUp()
        # خزينة على فرع (خزينة الأساس في PettyCashTestBase بلا فرع).
        self.branch_cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.branch_cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=datetime.date(2027, 1, 1),
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )
        self.fund = self._create_branch_fund()

    def _create_branch_fund(self, code="PC-09", funding="5000"):
        body = {
            "name": "صندوق الفرع",
            "code": code,
            "custodian": self.emp.pk,
            "approved_amount": funding,
            "initial_funding_amount": funding,
            "funding_treasury_account": self.branch_cash.pk,
            "funding_date": "2027-01-05",
        }
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _expense_doc(self, amount="1000", date="2027-01-10"):
        resp = self._expense(self.fund["id"], amount=amount, date=date)
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _lines_branches(self, journal_id):
        entry = JournalEntry.objects.get(pk=journal_id)
        return {line.branch_id for line in entry.lines.all()}

    def test_expense_journal_and_lines_on_fund_branch(self):
        expense = self._expense_doc()
        entry = JournalEntry.objects.get(pk=expense["journal"])
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual(self._lines_branches(entry.pk), {self.branch.pk})

    def test_count_shortage_journal_on_fund_branch(self):
        self._expense_doc()
        resp = self._count(self.fund["id"], counted="3500", date="2027-01-25")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("-500"))
        entry = JournalEntry.objects.get(pk=resp.data["adjustment_journal"])
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual(self._lines_branches(entry.pk), {self.branch.pk})

    def test_count_addition_journal_on_fund_branch(self):
        self._expense_doc()
        resp = self._count(self.fund["id"], counted="4500", date="2027-01-25")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("500"))
        entry = JournalEntry.objects.get(pk=resp.data["adjustment_journal"])
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual(self._lines_branches(entry.pk), {self.branch.pk})

    def test_expense_source_id_is_the_expense_itself(self):
        expense = self._expense_doc()
        entry = JournalEntry.objects.get(pk=expense["journal"])
        self.assertEqual(entry.source_type, "petty_cash_expense")
        self.assertEqual(entry.source_id, str(expense["id"]))

    def test_count_source_id_is_the_count_itself(self):
        self._expense_doc()
        resp = self._count(self.fund["id"], counted="3500", date="2027-01-25")
        entry = JournalEntry.objects.get(pk=resp.data["adjustment_journal"])
        self.assertEqual(entry.source_type, "petty_cash_count")
        self.assertEqual(entry.source_id, str(resp.data["id"]))

    def test_two_expenses_of_one_fund_have_distinct_sources(self):
        first = self._expense_doc()
        second = self._expense_doc(amount="500", date="2027-01-11")
        sources = {
            JournalEntry.objects.get(pk=first["journal"]).source_id,
            JournalEntry.objects.get(pk=second["journal"]).source_id,
        }
        self.assertEqual(len(sources), 2)


class PettyCashCountDateTests(PettyCashTestBase):
    """تاريخ الجرد: لا قبل التمويل ولا قبل آخر جرد ولا مكررًا."""

    def setUp(self):
        super().setUp()
        self.fund = self._create_fund(funding="10000")

    def _expense_doc(self, amount="1000", date="2027-01-10"):
        resp = self._expense(self.fund["id"], amount=amount, date=date)
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_count_before_funding_date_refused(self):
        # التمويل 2027-01-05 — جرد بتاريخ أقدم كان المتوقع فيه صفرًا
        # فيتحول المبلغ كله إلى «زيادة جرد» دائن 4200.
        resp = self._count(self.fund["id"], counted="5000", date="2027-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PettyCashCount.objects.count(), 0)
        self.assertFalse(JournalEntry.objects.filter(source_type="petty_cash_count").exists())

    def test_count_before_last_count_refused(self):
        first = self._count(self.fund["id"], counted="10000", date="2027-01-25")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._count(self.fund["id"], counted="9000", date="2027-01-20")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(PettyCashCount.objects.count(), 1)

    def test_duplicate_count_date_refused(self):
        first = self._count(self.fund["id"], counted="10000", date="2027-01-25")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._count(self.fund["id"], counted="9500", date="2027-01-25")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(PettyCashCount.objects.count(), 1)

    def test_unique_constraint_at_model_level(self):
        count_fund(
            self._fund_instance(),
            counted_amount=Decimal("10000"),
            count_date=datetime.date(2027, 1, 25),
            created_by=self.user,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            PettyCashCount.objects.create(
                fund=self._fund_instance(),
                company=self.company,
                count_date=datetime.date(2027, 1, 25),
                counted_amount=Decimal("10000"),
                expected_amount=Decimal("10000"),
                difference=Decimal("0"),
            )

    def test_count_after_funding_and_after_last_count_allowed(self):
        first = self._count(self.fund["id"], counted="10000", date="2027-01-25")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._count(self.fund["id"], counted="10000", date="2027-01-26")
        self.assertEqual(second.status_code, 201, second.content)

    def _fund_instance(self):
        from .models import PettyCashFund

        return PettyCashFund.objects.get(pk=self.fund["id"])
