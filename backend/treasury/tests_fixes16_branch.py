"""fixes16: نطاق فرع حركة الخزينة ونسبة سطري التحويل لفرعيهما."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, trial_balance
from core.models import Branch
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transfer, reverse_treasury_transfer


class TreasuryBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="الإسكندرية")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق القاهرة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.cash2 = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch2,
            name="صندوق الإسكندرية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.today = datetime.date.today()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, account, kind="RECEIPT", amount="1000"):
        return self.client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": account.pk,
                "kind": kind,
                "amount": amount,
                "transaction_date": str(self.today),
            },
            format="json",
        )

    def test_other_branch_account_refused(self):
        # المستخدم فرعه القاهرة: قبض وصرف على صندوق الإسكندرية مرفوضان.
        for kind in ("RECEIPT", "PAYMENT"):
            response = self._post(self.cash2, kind=kind)
            self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self.cash2.refresh_from_db()
        self.assertEqual(self.cash2.current_balance, Decimal("5000"))
        # حساب فرعه نفسه يعمل.
        response = self._post(self.cash)
        self.assertEqual(response.status_code, 201, response.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("11000"))

    def test_transfer_lines_attributed_per_branch(self):
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.cash2,
            amount=Decimal("3000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        lines = {(line.debit > 0): line for line in transfer.journal_entry.lines.all()}
        self.assertEqual(lines[True].branch_id, self.branch2.pk)
        self.assertEqual(lines[False].branch_id, self.branch.pk)

        def cash_net(branch):
            rows = trial_balance(self.company, branch=branch)["rows"]
            row = next(r for r in rows if r["code"] == "1000")
            return Decimal(row["debit"]) - Decimal(row["credit"])

        # ميزان كل فرع يرى نصيبه: القاهرة -3000 والإسكندرية +3000.
        self.assertEqual(cash_net(self.branch), Decimal("-3000"))
        self.assertEqual(cash_net(self.branch2), Decimal("3000"))

        # العكس يلغي نصيب كل فرع على فرعه نفسه.
        reverse_treasury_transfer(transfer, created_by=self.user)
        self.assertEqual(cash_net(self.branch), Decimal("0"))
        self.assertEqual(cash_net(self.branch2), Decimal("0"))
