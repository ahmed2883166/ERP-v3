"""إلغاء صرف سلفة موظف: عكس الحركة والقيد وإلغاء الأقساط (بند ٥ من مراجعة ١٦ ديسمبر).

قبل الإصلاح: السلفة المصروفة كانت بلا مسار إلغاء. عكس حركة الصرف من
شاشة الخزينة يرد النقد ويترك السلفة نشطة بمستحق 2,000 ومربوطة بحركة
معكوسة، وإعادة صرفها مرفوضة («تم صرف هذه السلفة من قبل»).
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry, JournalLine
from accounting.services import journal_screen_reversal_allowed
from hr.models import EmployeeLoan, LoanInstallment
from hr.services import cancel_loan_disbursement, disburse_loan
from hr.tests import HrTestBase
from treasury.services import reverse_treasury_transaction, treasury_transaction_owner_screen


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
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


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanDisbursementTreasuryReversalTests(HrTestBase):
    """عكس صرف السلفة من شاشة الخزينة: مرفوض برسالة واضحة، لا سلفة معلقة.

    قبل الإصلاح كان العكس ينجح من شاشة الخزينة (حركة السلفة لم تُكتشف
    كمستند)، فيرد النقد ويبقى 1150 مدينًا 2,000 والسلفة نشطة بمستحق، ثم
    يرفض مسار الإلغاء (#226) لأن الحركة معكوسة أصلًا — سلفة بلا إصلاح.
    """

    def _gl(self, code):
        total = Decimal("0")
        for line in JournalLine.objects.filter(entry__company=self.company, account__code=code):
            total += line.debit - line.credit
        return total

    def _disbursed_loan(self, reference="L-TREASURY-REV"):
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=self._employee(),
            company=self.company,
            reference=reference,
            issue_date=datetime.date(2026, 1, 1),
            principal=Decimal("2000"),
            installment_count=2,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("2000"),
        )
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 1, 2))
        loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("98000.00"))
        return loan

    def test_treasury_screen_reversal_is_refused_and_points_at_the_loan_screen(self):
        loan = self._disbursed_loan()
        with self.assertRaisesMessage(ValueError, "اعكس أو ألغِ المستند من شاشات الموارد البشرية"):
            reverse_treasury_transaction(loan.disbursement_transaction, created_by=self.user)
        loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.ACTIVE)
        self.assertEqual(loan.outstanding_balance, Decimal("2000"))
        self.assertEqual(self.cash.current_balance, Decimal("98000.00"))
        self.assertEqual(self._gl("1150"), Decimal("2000.00"))
        self.assertEqual(loan.disbursement_transaction.journal_entry.status, "POSTED")

    def test_journal_screen_gate_refuses_the_loan_disbursement_entry(self):
        loan = self._disbursed_loan("L-TREASURY-REV-J")
        self.assertIsNotNone(treasury_transaction_owner_screen(loan.disbursement_transaction))
        self.assertFalse(journal_screen_reversal_allowed(loan.disbursement_transaction.journal_entry))

    def test_cancel_completes_a_loan_already_reversed_from_treasury(self):
        """سلفة عُكست حركتها من الخزينة قبل المنع: الإلغاء يغلقها بلا عكس ثانٍ."""
        loan = self._disbursed_loan("L-TREASURY-REV-OLD")
        # الحالة القديمة: النقد رجع وقيد الصرف انعكس، والسلفة بقيت نشطة.
        reverse_treasury_transaction(loan.disbursement_transaction, created_by=self.user, from_document=True)
        loan.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.ACTIVE)
        self.assertEqual(loan.outstanding_balance, Decimal("2000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        self.assertEqual(self._gl("1150"), Decimal("0.00"))

        cancel_loan_disbursement(loan, actor=self.user)

        loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.CANCELLED)
        self.assertEqual(loan.outstanding_balance, Decimal("0"))
        self.assertEqual(
            set(LoanInstallment.objects.filter(loan=loan).values_list("status", flat=True)),
            {LoanInstallment.Status.CANCELLED},
        )
        # لا حركة ولا قيد عكس ثانٍ: النقد والذمة كما هما.
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        self.assertEqual(self._gl("1150"), Decimal("0.00"))
        self.assertEqual(
            JournalEntry.objects.filter(
                company=self.company, source_type="treasury_reversal", source_id=str(loan.disbursement_transaction_id)
            ).count(),
            1,
        )
