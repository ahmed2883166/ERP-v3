"""TRF-01: تحويل أموال بين حسابات الخزينة — قيد واحد وأرصدة متحركة وعكس."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import NegativeTreasuryConfirmationRequired, get_account, reverse_journal
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransfer
from .services import post_treasury_transfer, reverse_treasury_transfer, treasury_reconciliation


class TreasuryTransferTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.today = datetime.date.today()

    def _balances(self):
        self.cash.refresh_from_db()
        self.bank.refresh_from_db()
        return self.cash.current_balance, self.bank.current_balance

    def test_transfer_moves_balances_and_reconciles(self):
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("3000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(self._balances(), (Decimal("7000"), Decimal("8000")))
        lines = {line.account.code: (line.debit, line.credit) for line in transfer.journal_entry.lines.all()}
        self.assertEqual(lines["1010"], (Decimal("3000"), Decimal("0")))
        self.assertEqual(lines["1000"], (Decimal("0"), Decimal("3000")))
        for row in treasury_reconciliation(self.company):
            self.assertTrue(row["reconciled"], row)

    def test_reverse_restores_balances_and_second_reverse_refused(self):
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("3000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        reversed_transfer = reverse_treasury_transfer(transfer, created_by=self.user)
        self.assertEqual(reversed_transfer.status, TreasuryTransfer.Status.REVERSED)
        self.assertEqual(self._balances(), (Decimal("10000"), Decimal("5000")))
        with self.assertRaises(ValueError):
            reverse_treasury_transfer(transfer, created_by=self.user)
        for row in treasury_reconciliation(self.company):
            self.assertTrue(row["reconciled"], row)

    def test_direct_journal_reversal_restores_balances(self):
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.bank,
            to_account=self.cash,
            amount=Decimal("2000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        reverse_journal(transfer.journal_entry, created_by=self.user)
        self.assertEqual(self._balances(), (Decimal("10000"), Decimal("5000")))
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, TreasuryTransfer.Status.REVERSED)

    def test_same_account_and_cross_company_refused(self):
        with self.assertRaises(ValueError):
            post_treasury_transfer(
                company=self.company,
                from_account=self.cash,
                to_account=self.cash,
                amount=Decimal("100"),
                transfer_date=self.today,
            )
        from accounting.services import seed_default_chart
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other_company)
        other_branch = other_company.branches.filter(is_main=True).first()
        foreign = TreasuryAccount.objects.create(
            company=other_company,
            branch=other_branch,
            name="صندوق آخر",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(other_company, "1000"),
        )
        with self.assertRaises(ValueError):
            post_treasury_transfer(
                company=self.company,
                from_account=self.cash,
                to_account=foreign,
                amount=Decimal("100"),
                transfer_date=self.today,
            )
        self.assertEqual(self._balances(), (Decimal("10000"), Decimal("5000")))

    def test_negative_sender_needs_confirmation(self):
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            post_treasury_transfer(
                company=self.company,
                from_account=self.cash,
                to_account=self.bank,
                amount=Decimal("15000"),
                transfer_date=self.today,
            )
        self.assertEqual(self._balances(), (Decimal("10000"), Decimal("5000")))
        post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("15000"),
            transfer_date=self.today,
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._balances(), (Decimal("-5000"), Decimal("20000")))

    def test_api_create_list_reverse(self):
        client = APIClient()
        client.force_authenticate(self.user)
        resp = client.post(
            "/api/treasury/transfers/",
            {
                "company": self.company.pk,
                "from_account": self.cash.pk,
                "to_account": self.bank.pk,
                "amount": "2500",
                "transfer_date": str(self.today),
                "description": "إيداع بنكي",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(self._balances(), (Decimal("7500"), Decimal("7500")))
        resp = client.get(f"/api/treasury/transfers/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(rows), 1)
        resp = client.post(f"/api/treasury/transfers/{rows[0]['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._balances(), (Decimal("10000"), Decimal("5000")))
