"""TREASURY-HIGH-NEW-03: الحساب غير النشط لا يقبل قبضًا ولا صرفًا."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transaction


class InactiveTreasuryAccountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق موقوف",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
            is_active=False,
        )
        self.today = datetime.date.today()

    def test_receipt_and_payment_refused_no_journal_no_movement(self):
        for kind in ("RECEIPT", "PAYMENT"):
            with self.assertRaisesMessage(ValueError, "غير نشط"):
                post_treasury_transaction(
                    company=self.company,
                    treasury_account=self.cash,
                    kind=kind,
                    amount=Decimal("1000"),
                    transaction_date=self.today,
                    created_by=self.user,
                )
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("5000"))

    def test_active_account_still_accepts(self):
        self.cash.is_active = True
        self.cash.save(update_fields=["is_active"])
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=self.today,
            created_by=self.user,
        )
        self.assertIsNotNone(txn.journal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("6000"))
