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

    def test_receipt_payment_reversal_reconciles_manual_journal_diverges(self):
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
        # عكس قيد الصرف يردّ الدليل والرصيد التشغيلي معًا في معاملة
        # واحدة: GL يعود 1000 والرصيد يعود 1000 — بلا فرق.
        reverse_journal(payment.journal_entry, created_by=self.user)
        row = self._row()
        self.assertTrue(row["reconciled"], row)
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertEqual(Decimal(row["current_balance"]), Decimal("1000"))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("1000"))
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
        self.assertEqual(Decimal(row["difference"]), Decimal("-50"))


class TreasuryReversalBalanceTests(TestCase):
    """عكس قيد حركة خزينة يردّ الرصيد التشغيلي ذرّيًا مع الدليل،
    وعكس قيد العكس يعيده؛ وعكس القيد نفسه مرتين مرفوض بلا تحديث
    مكرر."""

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

    def _fund(self, amount):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=self.today,
            description="تمويل",
            created_by=self.user,
        )

    def _row(self):
        return treasury_reconciliation(self.company)[0]

    def test_receipt_reversal_restores_operating_balance(self):
        """السيناريو المطلوب: خزينة 20,000، قبض 5,000 ← 25,000،
        عكس قيد القبض ← الدليل 20,000 والرصيد 20,000 والمطابقة 0."""
        self._fund("20000")
        receipt = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="قبض",
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("25000"))
        self.assertEqual(Decimal(self._row()["gl_balance"]), Decimal("25000"))
        reverse_journal(receipt.journal_entry, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("20000"))
        row = self._row()
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("20000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_payment_reversal_restores_operating_balance(self):
        self._fund("20000")
        payment = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="صرف",
            created_by=self.user,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("15000"))
        reverse_journal(payment.journal_entry, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("20000"))
        row = self._row()
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_double_reversal_refused_and_reversal_of_reversal_restores(self):
        self._fund("20000")
        receipt = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="قبض",
            created_by=self.user,
        )
        reversal = reverse_journal(receipt.journal_entry, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("20000"))
        # عكس القيد الأصلي مرة ثانية: مرفوض (حالته لم تعد POSTED).
        receipt.journal_entry.refresh_from_db()
        with self.assertRaises(ValueError):
            reverse_journal(receipt.journal_entry, created_by=self.user)
        # عكس قيد العكس نفسه: يعيد الأثر الأصلي — الدليل والرصيد.
        reverse_journal(reversal, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("25000"))
        row = self._row()
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("25000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)
        # وعكس قيد العكس مرة ثانية مرفوض أيضًا.
        reversal.refresh_from_db()
        with self.assertRaises(ValueError):
            reverse_journal(reversal, created_by=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("25000"))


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


class TreasuryOpeningBalanceReconciliationTests(TestCase):
    """الافتتاحي مخزّن بلا قيد: رصيد الدفاتر في المطابقة =
    الافتتاحي + صافي القيود، للخزينة والبنك على السواء، بلا
    حساب مزدوج."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()

    def _account(self, name, kind, code, opening):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name=name,
            kind=kind,
            account=get_account(self.company, code),
            opening_balance=Decimal(opening),
            current_balance=Decimal(opening),
        )

    def _row_for(self, account):
        return next(r for r in treasury_reconciliation(self.company) if r["treasury_account"] == account.pk)

    def test_cash_opening_20000_no_movements_reconciles(self):
        cash = self._account("صندوق", TreasuryAccount.Kind.CASH, "1000", "20000")
        row = self._row_for(cash)
        self.assertEqual(Decimal(row["opening_balance"]), Decimal("20000"))
        self.assertEqual(Decimal(row["current_balance"]), Decimal("20000"))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("20000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_bank_opening_no_movements_reconciles_same_way(self):
        bank = self._account("بنك", TreasuryAccount.Kind.BANK, "1010", "20000")
        row = self._row_for(bank)
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("20000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_opening_plus_receipt_counts_opening_once(self):
        cash = self._account("صندوق", TreasuryAccount.Kind.CASH, "1000", "20000")
        post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="قبض",
            created_by=self.user,
        )
        row = self._row_for(cash)
        self.assertEqual(Decimal(row["current_balance"]), Decimal("25000"))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("25000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)
