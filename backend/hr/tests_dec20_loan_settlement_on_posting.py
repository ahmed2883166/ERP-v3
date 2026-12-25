"""بند ١٦(٢) — قسط السلفة يتسوّى عند الترحيل لا عند الصرف.

قيد الترحيل بيدائن 1150 فورًا، فالسلفة لازم تنقص في نفس اللحظة؛ التحديث
عند الصرف كان يترك فرقًا بين الدفتر والشاشة (10,000 في ديسمبر).
عكس الترحيل يرجّع القسط، والترحيل الثاني يخصمه مرة واحدة، والصرف كاش فقط.
"""

import datetime
from decimal import Decimal

from accounting.services import effective_journal_lines, get_account
from django.db.models import Sum
from hr.models import EmployeeLoan, LoanInstallment
from hr.services import disburse_loan, pay_payroll_cycle, reverse_payroll_payment, reverse_payroll_posting
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class LoanSettlementOnPostingTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund()
        self.employee = self._employee(code="E991", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-1",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("20000"),
            installment_count=2,
            installment_amount=Decimal("10000"),
            outstanding_balance=Decimal("20000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=datetime.date(2026, 12, 5))
        self.cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")

    def _first_installment(self):
        return self.loan.installments.order_by("due_date").first()

    def _ledger_credit(self):
        account = get_account(self.company, "1150")
        # حركة المرتبات وحدها: قيد صرف السلفة نفسه خارج المقارنة.
        agg = (
            effective_journal_lines(self.company)
            .filter(account=account, entry__source_type="payroll")
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    def _post(self):
        self._run_cycle_to(self.cycle_id, "posted")

    def test_posting_settles_the_installment_and_matches_the_ledger(self):
        self._post()
        self.loan.refresh_from_db()
        installment = self._first_installment()
        self.assertEqual(installment.paid_amount, Decimal("10000.00"))
        self.assertEqual(installment.status, LoanInstallment.Status.PAID)
        self.assertEqual(self.loan.outstanding_balance, Decimal("10000.00"))
        self.assertEqual(self._ledger_credit(), Decimal("10000.00"))

    def test_reversing_the_posting_gives_the_installment_back(self):
        self._post()
        reverse_payroll_posting(self.cycle_id, actor=self.user)
        self.loan.refresh_from_db()
        installment = self._first_installment()
        self.assertEqual(installment.paid_amount, Decimal("0.00"))
        self.assertEqual(installment.status, LoanInstallment.Status.DUE)
        self.assertEqual(self.loan.outstanding_balance, Decimal("20000.00"))
        self.assertEqual(self._ledger_credit(), Decimal("0.00"))

    def test_reposting_deducts_once(self):
        self._post()
        reverse_payroll_posting(self.cycle_id, actor=self.user)
        self._post()
        self.loan.refresh_from_db()
        self.assertEqual(self._first_installment().paid_amount, Decimal("10000.00"))
        self.assertEqual(self.loan.outstanding_balance, Decimal("10000.00"))
        self.assertEqual(self._ledger_credit(), Decimal("10000.00"))

    def test_payment_is_cash_only_and_keeps_the_installment_state(self):
        self._post()
        pay_payroll_cycle(self.cycle_id, self.cash.pk, actor=self.user)
        self.loan.refresh_from_db()
        self.assertEqual(self._first_installment().paid_amount, Decimal("10000.00"))
        self.assertEqual(self.loan.outstanding_balance, Decimal("10000.00"))

    def test_reversing_the_payment_does_not_touch_the_installment(self):
        self._post()
        pay_payroll_cycle(self.cycle_id, self.cash.pk, actor=self.user)
        reverse_payroll_payment(self.cycle_id, actor=self.user)
        self.loan.refresh_from_db()
        self.assertEqual(self._first_installment().paid_amount, Decimal("10000.00"))
        self.assertEqual(self.loan.outstanding_balance, Decimal("10000.00"))
