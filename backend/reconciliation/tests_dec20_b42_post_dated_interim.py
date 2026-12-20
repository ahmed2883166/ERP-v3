"""بند ٤٢: زوج الإصدار المؤجل خارج بنود المطابقة — في الفترة وقبلها."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from reconciliation.services import book_items, create_reconciliation
from treasury.models import TreasuryAccount

from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque


class PostDatedInterimReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٤٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, name="مورّد بند ٤٢", opening_balance=Decimal("10000")
        )

    def _cheque(self, number="PD-B42"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=40),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _recon(self, year, month):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal("0"),
        )

    def test_issue_pair_is_not_a_period_item(self):
        cheque = self._cheque()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        recon = self._recon(self.today.year, self.today.month)
        items = book_items(self.company, self.bank, recon.period_start, recon.period_end)
        self.assertEqual([i for i in items if i["amount"] != 0], [])

    def test_issue_pair_is_not_a_pre_period_item(self):
        """أول مطابقة للحساب: الزوج يقع قبل الفترة ويأتي من مسار
        `_pre_period_outstanding` — لازم يتستبعد هناك كمان."""
        self._cheque(number="PD-B42-P")
        later = self.today + datetime.timedelta(days=60)
        recon = self._recon(later.year, later.month)
        items = book_items(self.company, self.bank, recon.period_start, recon.period_end)
        self.assertEqual([i for i in items if i["amount"] != 0], [])

    def test_clearance_leaves_only_the_real_bank_movement(self):
        cheque = self._cheque(number="PD-B42-C")
        due = self.today + datetime.timedelta(days=40)
        with override_settings(TEST_TODAY=due):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        recon = self._recon(due.year, due.month)
        items = book_items(self.company, self.bank, recon.period_start, recon.period_end)
        in_period = [
            i["amount"]
            for i in items
            if str(recon.period_start) <= str(i["entry_date"]) <= str(recon.period_end)
        ]
        self.assertEqual(in_period, [Decimal("-10000.00")])
