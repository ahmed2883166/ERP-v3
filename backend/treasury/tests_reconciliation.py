"""مطابقة رصيد الخزينة مع الدليل بعد قبض/صرف/عكس/قيد يدوي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal
from retail.tests import make_company

from .models import TreasuryAccount
from .services import post_treasury_transaction, treasury_reconciliation


class TreasuryGlReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.today = datetime.date.today()

    def _row(self):
        return treasury_reconciliation(self.company)[0]

    def test_receipt_payment_reversal_reconcile_manual_journal_diverges(self):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=self.today,
            description="قبض",
            created_by=self.user,
        )
        payment = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("300"),
            transaction_date=self.today,
            description="صرف",
            created_by=self.user,
        )
        row = self._row()
        self.assertTrue(row["reconciled"], row)
        self.assertEqual(Decimal(row["current_balance"]), Decimal("700"))
        # عكس قيد الصرف يدويًا من الدفاتر: GL يعود 1000 ورصيد
        # الخزينة يبقى 700 — فرق موثّق يُبلَّغ ولا يُخفى.
        reverse_journal(payment.journal_entry, created_by=self.user)
        row = self._row()
        self.assertFalse(row["reconciled"])
        self.assertEqual(Decimal(row["difference"]), Decimal("-300"))
        # قيد يدوي مباشر على حساب الخزينة: مصدر الفرق المعروف.
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد يدوي",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("50"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4200"), "debit": Decimal("0"), "credit": Decimal("50")},
            ],
            created_by=self.user,
        )
        row = self._row()
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("1050"))
        self.assertEqual(Decimal(row["difference"]), Decimal("-350"))


class TreasuryCrossCompanyTests(TestCase):
    """قبض/صرف لشركة A بحساب خزينة مملوك لشركة B مرفوض كاملًا: بلا
    حركة، بلا قيد، بلا تغيير رصيد — والتحقق في post_journal وحده لا
    يكفي كحارس لأنه يتكلم عن حساب الدليل لا عن حساب الخزينة نفسه."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        from accounting.services import seed_default_chart
        from core.services import create_company_with_setup

        self.other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(self.other_company)
        self.foreign_cash = TreasuryAccount.objects.create(
            company=self.other_company,
            name="صندوق أجنبي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.other_company, "1000"),
            current_balance=Decimal("5000"),
        )
        self.today = datetime.date.today()

    def test_receipt_with_foreign_treasury_account_refused_entirely(self):
        from accounting.models import JournalEntry

        from .models import TreasuryTransaction

        with self.assertRaisesMessage(ValueError, "حساب الخزينة لا ينتمي إلى هذه الشركة"):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.foreign_cash,
                kind="RECEIPT",
                amount=Decimal("1000"),
                transaction_date=self.today,
                description="قبض عبر شركات",
                created_by=self.user,
            )
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)
        self.foreign_cash.refresh_from_db()
        self.assertEqual(self.foreign_cash.current_balance, Decimal("5000"))

    def test_payment_with_foreign_treasury_account_refused_entirely(self):
        from accounting.models import JournalEntry

        from .models import TreasuryTransaction

        with self.assertRaisesMessage(ValueError, "حساب الخزينة لا ينتمي إلى هذه الشركة"):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.foreign_cash,
                kind="PAYMENT",
                amount=Decimal("1000"),
                transaction_date=self.today,
                description="صرف عبر شركات",
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)
        self.foreign_cash.refresh_from_db()
        self.assertEqual(self.foreign_cash.current_balance, Decimal("5000"))
