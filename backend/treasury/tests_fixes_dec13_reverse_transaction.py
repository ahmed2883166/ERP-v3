"""بند 11: عكس حركة خزينة.

الحركة اليدوية (قبض/صرف) كانت بلا أي مسار عكس — التحويل وحده له عكس —
فخطأ في حركة يُصحَّح بقيد يدوي خارج الخزينة أو لا يُصحَّح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

D = Decimal


def make_company():
    company = create_company_with_setup(name="شركة الخزينة")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ReverseTreasuryTransactionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=D("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
            created_by=self.user,
        )

    def _payment(self, amount="3000"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=D(amount),
            transaction_date=datetime.date(2026, 2, 1),
            description="مصروف عمومي",
            counterpart_account=get_account(self.company, "6000"),
            created_by=self.user,
        )

    def test_reverse_payment_restores_balance(self):
        txn = self._payment()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("97000.00"))
        reverse_treasury_transaction(txn, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("100000.00"))
        txn.refresh_from_db()
        self.assertEqual(txn.journal_entry.status, "REVERSED")

    def test_reverse_twice_is_refused(self):
        txn = self._payment()
        reverse_treasury_transaction(txn, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "معكوسة بالفعل"):
            reverse_treasury_transaction(txn, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("100000.00"))

    def test_reverse_receipt_removes_money(self):
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=D("500"),
            transaction_date=datetime.date(2026, 2, 2),
            description="قبض إيراد",
            counterpart_account=get_account(self.company, "4200"),
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("100500.00"))
        reverse_treasury_transaction(txn, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, D("100000.00"))
