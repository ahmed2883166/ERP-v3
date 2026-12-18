"""بند M-056 (مراجعة 18/12) — سلفة أكبر من مستحقات نهاية الخدمة طريق مسدود.

إجمالي مستحقات 48,333.33 وسلفة 60,000 كان الصافي يصير −11,666.67، فلا
تُرحَّل التسوية ولا يوجد مسار تحصيل للباقي. الآن الخصم لا يتجاوز المستحقات،
والباقي يُوثَّق صريحًا في `loan_carryover` ويبقى على حساب السلفة.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeLoan
from hr.services import eos_settlement_snapshot
from hr.tests import HrTestBase

END = datetime.date(2026, 12, 31)


class EosLoanCarryoverTests(HrTestBase):
    def _loan(self, employee, amount):
        return EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LOAN-CAR",
            issue_date=datetime.date(2026, 1, 1),
            principal=Decimal(amount),
            installment_count=10,
            installment_amount=Decimal(amount) / 10,
            outstanding_balance=Decimal(amount),
            status=EmployeeLoan.Status.ACTIVE,
            disbursed_at=datetime.datetime(2026, 1, 5, 10, 0),
        )

    def test_loan_above_entitlements_leaves_an_explicit_carryover(self):
        employee = self._employee(basic="10000", insurance_wage="10000", hire="2018-01-01")
        self._loan(employee, "200000")
        snapshot = eos_settlement_snapshot(employee, termination_date=END, reason="termination")
        gross = snapshot["eos_amount"] + snapshot["unused_leave_amount"]
        self.assertEqual(snapshot["loan_deduction"], gross)
        self.assertEqual(snapshot["net_amount"], Decimal("0.00"))
        self.assertEqual(snapshot["loan_carryover"], Decimal("200000") - gross)
        self.assertGreater(snapshot["loan_carryover"], 0)

    def test_loan_below_entitlements_is_settled_fully_without_carryover(self):
        employee = self._employee(basic="10000", insurance_wage="10000", hire="2018-01-01")
        self._loan(employee, "5000")
        snapshot = eos_settlement_snapshot(employee, termination_date=END, reason="termination")
        self.assertEqual(snapshot["loan_deduction"], Decimal("5000.00"))
        self.assertEqual(snapshot["loan_carryover"], Decimal("0.00"))
        self.assertEqual(
            snapshot["net_amount"],
            snapshot["eos_amount"] + snapshot["unused_leave_amount"] - Decimal("5000.00"),
        )


class ZeroEntitlementSettlementTests(HrTestBase):
    """مستحقات صفر وسلفة قائمة: التسوية تُرحَّل بلا قيد وتُظهر المديونية."""

    def test_zero_gross_settlement_posts_without_a_journal_entry(self):
        from hr.models import EmployeeLoan, EndOfServiceSettlement
        from hr.services import create_eos_settlement, post_eos_settlement

        employee = self._employee(basic="10000", insurance_wage="10000", hire="2027-01-01")
        employee.refresh_from_db()
        # خدمة يوم واحد: لا مكافأة ولا بدل إجازة → إجمالي صفر.
        employee.hire_date = datetime.date(2027, 1, 31)
        employee.termination_date = datetime.date(2027, 1, 31)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["hire_date", "termination_date", "employment_status"])
        EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LOAN-ZERO",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("5000"),
            installment_count=5,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("5000"),
            status=EmployeeLoan.Status.ACTIVE,
            disbursed_at=datetime.datetime(2027, 1, 2, 10, 0),
        )
        settlement = create_eos_settlement(
            employee, termination_date=datetime.date(2027, 1, 31), reason="resignation", actor=self.user
        )
        # خدمة يوم واحد: مستحقات صغيرة جدًا والسلفة أكبر منها بكثير.
        gross = settlement.eos_amount + settlement.unused_leave_amount
        self.assertEqual(settlement.loan_deduction, gross)
        self.assertEqual(settlement.net_amount, Decimal("0.00"))
        self.assertEqual(settlement.loan_carryover, Decimal("5000.00") - gross)
        post_eos_settlement(settlement.pk, actor=self.user)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, EndOfServiceSettlement.Status.POSTED)
