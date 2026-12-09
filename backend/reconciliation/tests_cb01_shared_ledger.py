"""CB-01: حسابا خزينة على حساب دليل واحد لا يتقاسمان الرصيد الدفتري.

الافتتاحي المرحَّل لم يعد يُضاف مرتين (fixes36)، لكن `book_balance`
و`book_items` كانتا تُصفّيان بحساب الدليل وحده: بنكان على 1010 يرى كل
منهما حركات الآخر، فيظهر رصيد أحدهما في مطابقة الآخر ويستحيل الإقفال.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, reverse_journal
from core.models import Branch
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening, post_treasury_transaction

from .services import book_balance, book_items, compute_summary, create_reconciliation


def _month_bounds():
    today = datetime.date.today()
    last = calendar.monthrange(today.year, today.month)[1]
    return (
        datetime.date(today.year, today.month, 1),
        datetime.date(today.year, today.month, last),
        today.year,
        today.month,
    )


class SharedLedgerAccountTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ب")
        self.gl = get_account(self.company, "1010")
        self.start, self.end, self.year, self.month = _month_bounds()
        self.today = datetime.date.today()
        # حسابان بنكيان على حساب الدليل نفسه (1010) في فرعين.
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الفرع أ",
            kind=TreasuryAccount.Kind.BANK,
            account=self.gl,
            branch=self.branch,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.sibling = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الفرع ب",
            kind=TreasuryAccount.Kind.BANK,
            account=self.gl,
            branch=self.other_branch,
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )

    def _receipt(self, account, amount="1000"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=self.today,
            description="قبض اختبار",
            created_by=self.user,
        )

    def test_sibling_movements_do_not_enter_book_balance(self):
        self._receipt(self.bank, "1000")
        # حسابنا: لا افتتاحي + قبض 1000.
        self.assertEqual(book_balance(self.company, self.bank, self.end), Decimal("1000"))
        # الشقيق: افتتاحيه 5000 فقط — قبض أخيه لا يدخل رصيده.
        self.assertEqual(book_balance(self.company, self.sibling, self.end), Decimal("5000"))

    def test_sibling_movements_do_not_enter_book_items(self):
        receipt = self._receipt(self.bank, "1000")
        own_items = book_items(self.company, self.bank, self.start, self.end)
        sibling_items = book_items(self.company, self.sibling, self.start, self.end)
        self.assertIn(receipt.journal_entry_id, [i["entry_id"] for i in own_items])
        self.assertNotIn(receipt.journal_entry_id, [i["entry_id"] for i in sibling_items])

    def test_sibling_opening_journal_does_not_enter_our_balance(self):
        # حساب الشقيق أنشئ عبر الواجهة: افتتاحيه بقيد، فلا يُضاف مرتين
        # ولا يظهر في رصيدنا.
        post_treasury_opening(self.sibling, user=self.user, entry_date=self.today)
        self.assertEqual(book_balance(self.company, self.sibling, self.end), Decimal("5000"))
        self.assertEqual(book_balance(self.company, self.bank, self.end), Decimal("0"))

    def test_sibling_reversal_entries_stay_out(self):
        # قيد عكس حركة الشقيق ينسخ مصدرها ولا يُربط بحركة خزينة؛ يجب
        # أن يخرج معها وإلا ظهر أثرها سالبًا في رصيدنا.
        receipt = self._receipt(self.bank, "1000")
        reverse_journal(receipt.journal_entry, created_by=self.user)
        self.assertEqual(book_balance(self.company, self.bank, self.end), Decimal("0"))
        self.assertEqual(book_balance(self.company, self.sibling, self.end), Decimal("5000"))

    def test_reconciliation_summary_is_not_distorted_by_sibling(self):
        self._receipt(self.bank, "1000")
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.sibling,
            year=self.year,
            month=self.month,
            statement_balance=Decimal("5000"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["book_balance"], Decimal("5000"))
        self.assertEqual(summary["deposits_in_transit"], Decimal("0"))
        self.assertEqual(summary["difference"], Decimal("0"))
