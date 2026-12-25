"""بند 39: ارتداد شيك مؤجل قبل صرفه يمحو قيد إصداره، والاستبدال لا يضاعف.

قيد الإصدار (مدين 2000 / دائن 2105) كان يبقى بعد الارتداد قبل الصرف،
فيسدّد الالتزام مرتين: 2000 و2105 بقيمة 20,000 على التزام 10,000.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, create_cheque, replace_cheque

INTERIM = "2105"


class PostDatedBounceBeforeClearanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك بند ٣٩",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company,
            name="مورّد بند ٣٩",
            opening_balance=Decimal("10000"),
        )

    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _post_dated(self, number="PD-B39"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def test_bounce_before_clearance_undoes_issue(self):
        base = self._balance("2000")
        cheque = self._post_dated()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        self.assertEqual(self._balance(INTERIM), Decimal("-10000"))
        self.assertEqual(self._balance("2000"), base + Decimal("10000"))

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        self.assertIsNone(cheque.post_dated_interim_entry_id)
        # قيد الإصدار انمحى: لا وسيط ولا ذمة مسدَّدة.
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        self.assertEqual(self._balance("2000"), base)

    def test_replacement_after_bounce_does_not_double_the_liability(self):
        base = self._balance("2000")
        cheque = self._post_dated(number="PD-B39-R")
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="PD-B39-R2",
            amount=Decimal("10000"),
            due_date=self.today + datetime.timedelta(days=45),
            user=self.user,
        )
        self.assertIsNotNone(replacement.post_dated_issue_payment_id)
        # التزام واحد: 2000 و2105 بقيمة الشيك مرة واحدة لا مرتين.
        self.assertEqual(self._balance("2000"), base + Decimal("10000"))
        self.assertEqual(self._balance(INTERIM), Decimal("-10000"))

    def test_bounce_after_clearance_still_clean(self):
        base = self._balance("2000")
        cheque = self._post_dated(number="PD-B39-C")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            from .services import clear_cheque

            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        with override_settings(TEST_TODAY=due + datetime.timedelta(days=1)):
            bounce_cheque(cheque, user=self.user, reason="مرتد", bounce_date=due + datetime.timedelta(days=1))
        self.assertEqual(self._balance(INTERIM), Decimal("0"))
        self.assertEqual(self._balance("2000"), base)
