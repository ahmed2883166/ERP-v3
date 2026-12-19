"""مراجعة 16/12 — الخزينة: بنود 5 و9 و10 و11 (أرقام سيناريوهات التقرير بالحرف)."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account, journal_screen_reversal_allowed, reverse_journal
from custody.services import issue_custody
from hr.models import Employee
from modules.tests import make_company
from petty_cash.services import create_fund
from restaurant.models import RestaurantOrder
from restaurant.services import post_restaurant_order
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import (
    available_balance_as_of,
    post_treasury_opening,
    post_treasury_transaction,
    reverse_treasury_transaction,
    treasury_transaction_owner_screen,
)


class _Base(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق اختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("0"),
        )

    def _receipt(self, amount, day=None):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            transaction_date=day or self.today,
            description="قبض",
            created_by=self.admin,
        )

    def _ledger(self, code):
        agg = JournalLine.objects.filter(
            entry__company=self.company, entry__status__in=["POSTED", "REVERSED"], account__code=code
        ).aggregate(d=Sum("debit"), c=Sum("credit"))
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class RestaurantOrderTreasuryReversalTests(_Base):
    """البند 5: طلب مطعم مدفوع 500 — عكس حركته من الخزينة مرفوض."""

    def _paid_order(self):
        # الفرع إلزامي للقبض: الطلب بلا فرع لا يُقبض له (تغيير مقصود
        # ١٦ ديسمبر مع ربط طلب المطعم بفرعه — كان يقبض من خزينة أي فرع).
        order = RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="9",
            status=RestaurantOrder.Status.PAID,
            total_amount=Decimal("500"),
        )
        return post_restaurant_order(order, user=self.admin)

    def test_reversing_restaurant_order_transaction_from_treasury_is_refused(self):
        order = self._paid_order()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500.00"))
        self.assertEqual(self._ledger("4000"), Decimal("-500"))
        with self.assertRaises(ValueError):
            reverse_treasury_transaction(order.treasury_transaction, created_by=self.admin)
        order.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        self.assertIsNotNone(order.treasury_transaction_id)
        self.assertEqual(self.cash.current_balance, Decimal("500.00"))
        self.assertEqual(self._ledger("1000"), Decimal("500"))
        self.assertEqual(self._ledger("4000"), Decimal("-500"))

    def test_journal_screen_gate_refuses_restaurant_order_entry(self):
        order = self._paid_order()
        entry = order.treasury_transaction.journal_entry
        self.assertFalse(journal_screen_reversal_allowed(entry))

    def test_manual_transaction_is_still_reversible(self):
        txn = self._receipt("300")
        self.assertIsNone(treasury_transaction_owner_screen(txn))
        reverse_treasury_transaction(txn, created_by=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0.00"))

    def test_every_document_relation_to_a_transaction_is_guarded(self):
        """الحارس مبني على علاقات النموذج: أي مستند يحمل مفتاحًا للحركة محمي."""
        names = {rel.get_accessor_name() for rel in TreasuryTransaction._meta.related_objects}
        for expected in (
            "restaurant_order",
            "billing_collections",
            "subcontractor_payments",
            "payroll_posting",
            "employee_loan",
            "visit_payment",
            "customer_refund",
            "supplier_refund",
            "trip_expense",
        ):
            self.assertIn(expected, names)


class HistoricalBalanceAfterLaterReversalTests(_Base):
    """البند 9: متاح 15 يناير بعد عكس قبض 10 يناير لاحقًا."""

    def test_as_of_balance_keeps_receipt_after_later_reversal(self):
        txn = self._receipt("1000", datetime.date(2026, 1, 10))
        self.assertEqual(available_balance_as_of(self.cash, datetime.date(2026, 1, 15)), Decimal("1000"))
        reverse_treasury_transaction(txn, created_by=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0.00"))
        self.assertEqual(available_balance_as_of(self.cash, datetime.date(2026, 1, 15)), Decimal("1000"))
        # قبل القبض لا شيء، واليوم (بعد العكس) صفر.
        self.assertEqual(available_balance_as_of(self.cash, datetime.date(2026, 1, 9)), Decimal("0"))
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("0"))

    def test_future_dated_receipt_is_refused_and_today_balance_unchanged(self):
        # قاعدة ١٨ ديسمبر: لا حركة خزينة بتاريخ مستقبلي — تُرفض قبل الترحيل،
        # فيبقى متاح اليوم والرصيد الدفتري صفرًا.
        with self.assertRaises(ValueError):
            self._receipt("700", self.today + datetime.timedelta(days=5))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0.00"))
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("0"))


class LateOpeningPostingTests(_Base):
    """البند 10: افتتاحي 5000 بعد قبض 1000 — الدليل والتشغيلي متفقان."""

    def test_late_opening_raises_operating_balance_with_ledger(self):
        self.cash.opening_balance = Decimal("5000")
        self.cash.save(update_fields=["opening_balance"])
        self._receipt("1000")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000.00"))
        post_treasury_opening(self.cash, user=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self._ledger("1000"), Decimal("6000"))
        self.assertEqual(self.cash.current_balance, Decimal("6000.00"))
        # ترحيل ثانٍ لا يضاعف.
        self.assertIsNone(post_treasury_opening(self.cash, user=self.admin))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("6000.00"))

    def test_late_opening_not_double_counted_when_balance_already_includes_it(self):
        self.cash.opening_balance = Decimal("5000")
        self.cash.current_balance = Decimal("5000")
        self.cash.save(update_fields=["opening_balance", "current_balance"])
        self._receipt("1000")
        post_treasury_opening(self.cash, user=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("6000.00"))

    def test_late_opening_reversal_restores_both(self):
        self.cash.opening_balance = Decimal("5000")
        self.cash.save(update_fields=["opening_balance"])
        self._receipt("1000")
        entry = post_treasury_opening(self.cash, user=self.admin)
        reverse_journal(entry, created_by=self.admin)
        self.cash.refresh_from_db()
        self.assertEqual(self._ledger("1000"), Decimal("1000"))
        self.assertEqual(self.cash.current_balance, Decimal("1000.00"))


class FutureDatedIssueTests(_Base):
    """البند 11: صرف عهدة وتمويل نثريات أولي بتاريخ مستقبلي."""

    def setUp(self):
        super().setUp()
        self.fund_date = datetime.date.today()
        self._receipt("10000")
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-D16",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.future = self.today + datetime.timedelta(days=15)

    def test_custody_issue_dated_in_future_is_refused(self):
        with self.assertRaises(ValidationError):
            issue_custody(
                company=self.company,
                employee=self.employee,
                amount=Decimal("2000"),
                purpose="عهدة",
                treasury_account=self.cash,
                issue_date=self.future,
                created_by=self.admin,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))

    def test_custody_issue_today_still_works(self):
        issue_custody(
            company=self.company,
            employee=self.employee,
            amount=Decimal("2000"),
            purpose="عهدة",
            treasury_account=self.cash,
            issue_date=self.today,
            created_by=self.admin,
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("8000.00"))

    def test_petty_cash_initial_funding_dated_in_future_is_refused(self):
        with self.assertRaises(ValidationError):
            create_fund(
                company=self.company,
                name="صندوق",
                code="PF-D16",
                custodian=self.employee,
                approved_amount=Decimal("5000"),
                initial_funding_amount=Decimal("3000"),
                funding_treasury_account=self.cash,
                funding_date=self.future,
                created_by=self.admin,
            )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))
