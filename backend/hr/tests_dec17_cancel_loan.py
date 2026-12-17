"""إلغاء صرف سلفة موظف: عكس الحركة والقيد وإلغاء الأقساط (بند ٥ من مراجعة ١٦ ديسمبر).

قبل الإصلاح: السلفة المصروفة كانت بلا مسار إلغاء. عكس حركة الصرف من
شاشة الخزينة يرد النقد ويترك السلفة نشطة بمستحق 2,000 ومربوطة بحركة
معكوسة، وإعادة صرفها مرفوضة («تم صرف هذه السلفة من قبل»).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalLine
from hr.models import EmployeeLoan, LoanInstallment
from hr.services import cancel_loan_disbursement, disburse_loan
from hr.tests import HrTestBase


class CancelLoanDisbursementTests(HrTestBase):
    def _loan(self, reference="L-CANCEL"):
        return EmployeeLoan.objects.create(
            employee=self._employee(),
            company=self.company,
            reference=reference,
            issue_date=datetime.date(2026, 1, 1),
            principal=Decimal("2000"),
            installment_count=2,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("2000"),
        )

    def _gl(self, code):
        total = Decimal("0")
        for line in JournalLine.objects.filter(entry__company=self.company, account__code=code):
            total += line.debit - line.credit
        return total

    def test_cancel_restores_treasury_and_marks_installments_cancelled(self):
        self._fund("100000")
        loan = self._loan()
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 1, 2))
        loan.refresh_from_db()
        self.assertEqual(LoanInstallment.objects.filter(loan=loan).count(), 2)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98000.00"))
        self.assertEqual(self._gl("1150"), Decimal("2000.00"))

        cancel_loan_disbursement(loan, actor=self.user)

        loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.CANCELLED)
        self.assertEqual(loan.outstanding_balance, Decimal("0"))
        # خطة السداد تبقى في السجل موسومة ملغاة بدل مسحها (مراجعة #226).
        installments = LoanInstallment.objects.filter(loan=loan)
        self.assertEqual(installments.count(), 2)
        self.assertEqual(
            set(installments.values_list("status", flat=True)),
            {LoanInstallment.Status.CANCELLED},
        )
        self.assertEqual(sum(installments.values_list("paid_amount", flat=True)), Decimal("0"))
        # الخزينة والذمة رجعوا لأصلهم تمامًا.
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        self.assertEqual(self._gl("1150"), Decimal("0"))

    def test_cancelled_installments_do_not_block_the_cancel(self):
        """قسط موسوم ملغى ليس خصمًا — ما يقفلش الإلغاء على المستخدم."""
        self._fund("100000")
        loan = self._loan("L-CANCELLED-INST")
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 1, 2))
        LoanInstallment.objects.filter(loan=loan).update(status=LoanInstallment.Status.CANCELLED)

        cancel_loan_disbursement(loan, actor=self.user)

        loan.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.CANCELLED)
        self.assertEqual(
            set(LoanInstallment.objects.filter(loan=loan).values_list("status", flat=True)),
            {LoanInstallment.Status.CANCELLED},
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))

    def test_cancel_is_refused_after_an_installment_was_deducted(self):
        self._fund("100000")
        loan = self._loan("L-DEDUCTED")
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 1, 2))
        installment = LoanInstallment.objects.filter(loan=loan).order_by("due_date").first()
        installment.paid_amount = Decimal("1000")
        installment.status = LoanInstallment.Status.PAID
        installment.save(update_fields=["paid_amount", "status"])

        with self.assertRaisesMessage(ValidationError, "بدأ خصم أقساطها"):
            cancel_loan_disbursement(loan, actor=self.user)

        loan.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.ACTIVE)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98000.00"))

    def test_cancel_is_refused_before_disbursement(self):
        loan = self._loan("L-DRAFT")
        with self.assertRaisesMessage(ValidationError, "لم تُصرف"):
            cancel_loan_disbursement(loan, actor=self.user)
