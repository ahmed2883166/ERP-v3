"""مسبار بند ١٦(٣): فرع بمرتبات صفرية ما يوقفش ترحيل الدورة."""

from decimal import Decimal

from core.models import Branch
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class ZeroBranchPostingProbe(HrTestBase):
    def test_zero_payroll_branch_does_not_block_posting(self):
        self._employee(code="E970", basic="30000", insured=False, insurance_wage="0")
        second = Branch.objects.create(company=self.company, name="فرع صفري")
        from hr.models import Employee
        from hr.services import assign_default_components

        zero = Employee.objects.create(
            company=self.company,
            code="E971",
            full_name_ar="موظف صفري",
            branch=second,
            hire_date="2026-01-01",
            basic_salary=Decimal("0"),
            currency=self.company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
        )
        assign_default_components(zero)
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "posted")
        from hr.models import PayrollPosting

        postings = PayrollPosting.objects.filter(cycle_id=cycle_id)
        self.assertTrue(postings.exists())
