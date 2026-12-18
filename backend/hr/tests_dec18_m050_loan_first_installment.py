"""بند M-050 (مراجعة 18/12) — أول قسط سلفة يستحق بعد شهر من الصرف.

القسط الأول كان يستحق بتاريخ الصرف نفسه، فيُخصم من مرتب الشهر الذي استلم
فيه الموظف السلفة (وأحيانًا من مرتب صُرف قبل خروج النقد)، فيتكرر الخصم في
نفس الشهر الذي صُرفت فيه السلفة. الآن الشهر الذي صُرفت فيه السلفة لا يخصم
منها شيئًا، وأول قسط يستحق بعد شهر — مع تقييد اليوم بنهاية الشهر القصير.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from hr.models import EmployeeLoan, PayrollResultLine
from hr.services import calculate_payroll_cycle, disburse_loan
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class LoanFirstInstallmentTests(HrTestBase):
    def _loan(self, reference="L-FIRST", issue=datetime.date(2027, 1, 10), count=3):
        employee = self._employee(code=f"E-{reference}")
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference=reference,
            issue_date=issue,
            principal=Decimal("3000"),
            installment_count=count,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("3000"),
        )
        _txn, created = disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=issue,
            confirm_negative_treasury=True,
        )
        return employee, loan, [row.due_date for row in created]

    def test_first_installment_is_one_month_after_disbursement(self):
        _employee, _loan, dues = self._loan()
        self.assertEqual(
            dues,
            [
                datetime.date(2027, 2, 10),
                datetime.date(2027, 3, 10),
                datetime.date(2027, 4, 10),
            ],
        )

    def test_month_end_is_clamped_to_the_short_month(self):
        _employee, _loan, dues = self._loan(reference="L-END", issue=datetime.date(2027, 1, 31), count=2)
        self.assertEqual(dues, [datetime.date(2027, 2, 28), datetime.date(2027, 3, 31)])

    def test_disbursement_month_payroll_deducts_nothing(self):
        employee, _loan, _dues = self._loan()
        january = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(january, actor=self.user)
        january_lines = PayrollResultLine.objects.filter(
            result__cycle_id=january, code_snapshot__startswith="LOAN-"
        )
        self.assertEqual(january_lines.count(), 0, "خصم قسط سلفة في شهر الصرف نفسه")

        february = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(february, actor=self.user)
        february_lines = PayrollResultLine.objects.filter(
            result__cycle_id=february, code_snapshot__startswith="LOAN-"
        )
        self.assertEqual(february_lines.count(), 1)
        self.assertEqual(sum(line.amount for line in february_lines), Decimal("1000.00"))
        self.assertTrue(PayrollResultLine.objects.filter(result__cycle_id=february, result__employee=employee).exists())
