"""٣٠ ديسمبر — ربط حساب دليل بخزينة/بنك: الحركات تُرحَّل على الحساب المربوط.

الجزء غير المغطى من مسار «adopt»: بعد ربط حساب دليل قائم بسجل خزينة،
الحركات الجديدة تُقيَّد على **حساب الدليل المربوط نفسه** لا على الحساب
الأب (1010/1000) ولا على خزينة أخرى. لو رحّلت على غير المربوط، رصيد
الحساب في الدليل يخالف رصيد الخزينة وتظهر فروق دائمة في المطابقة.

تغطية قائمة بالفعل (لا تُعاد هنا) في treasury/tests_bank_link_dec16.py:
إنشاء سجل الخزينة تلقائيًا مع الحساب الفرعي، وadopt لحساب واحد/لكل
الحسابات، ومنع تكرار السجل لنفس الحساب. وفي
treasury/tests_account_relink.py: منع تغيير الربط بعد الحركات.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class AdoptedLedgerAccountPostingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # مسار الـAPI محمي بمصادقة: بلا تسجيل الدخول يرد 401 قبل أي فحص،
        # فالتست كان بيقيس المصادقة لا ربط الحساب (زي tests_bank_link_dec16).
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الخزينة الرئيسية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        # حساب بنك فرعي أُنشئ في الدليل مباشرة (قبل الربط التلقائي) بلا سجل خزينة.
        self.orphan = ChartOfAccount.objects.create(
            company=self.company,
            code="1013",
            name_ar="بنك الإسكندرية",
            kind=ChartOfAccount.Kind.ASSET,
            parent=get_account(self.company, "1010"),
        )
        self.assertFalse(TreasuryAccount.objects.filter(company=self.company, account=self.orphan).exists())

    def _gl(self, code):
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=JournalEntry.Status.POSTED,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def _adopt(self, account):
        return self.client.post(
            "/api/treasury/accounts/adopt/",
            {"company": self.company.pk, "account": account.pk},
            HTTP_X_BRANCH=str(self.branch.pk),
            format="json",
        )

    def _receipt(self, treasury, amount):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=datetime.date(2026, 12, 1),
            description="قبض تجريبي",
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )

    def test_posting_after_adopt_hits_the_linked_ledger_account(self):
        adopted = self._adopt(self.orphan)
        self.assertEqual(adopted.status_code, 201, adopted.content)
        bank = TreasuryAccount.objects.get(company=self.company, account=self.orphan)
        self.assertEqual(bank.kind, TreasuryAccount.Kind.BANK)

        txn = self._receipt(bank, "5000")

        # ١) القيد على الحساب المربوط (1013) لا على الأب (1010).
        lines = {(row.account.code, row.debit, row.credit) for row in txn.journal_entry.lines.all()}
        self.assertEqual(
            lines,
            {
                ("1013", Decimal("5000.00"), Decimal("0.00")),
                ("4000", Decimal("0.00"), Decimal("5000.00")),
            },
        )
        self.assertEqual(self._gl("1013"), Decimal("5000.00"))
        self.assertEqual(self._gl("1010"), Decimal("0.00"))

        # ٢) رصيد الخزينة يطابق رصيد حساب الدليل المربوط.
        bank.refresh_from_db()
        self.assertEqual(bank.current_balance, Decimal("5000.00"))

        # ٣) حركة على خزينة أخرى لا تلمس الحساب المربوط.
        other = self._receipt(self.cash, "700")
        self.assertEqual({row.account.code for row in other.journal_entry.lines.all()}, {"1000", "4000"})
        self.assertEqual(self._gl("1000"), Decimal("700.00"))
        self.assertEqual(self._gl("1013"), Decimal("5000.00"))

    def test_adopt_refuses_an_account_outside_the_cash_and_bank_trees(self):
        receivable = ChartOfAccount.objects.create(
            company=self.company,
            code="1105",
            name_ar="ذمم تجريبية",
            kind=ChartOfAccount.Kind.ASSET,
            parent=get_account(self.company, "1100"),
        )
        resp = self._adopt(receivable)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(TreasuryAccount.objects.filter(company=self.company, account=receivable).exists())
