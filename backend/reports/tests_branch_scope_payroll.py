"""تصفية الفرع في تقريري ضريبة كسب العمل والتأمينات.

الدورة على مستوى الشركة (بلا فرع)، والموظفون على فرعين: تصفية الفرع
تصفية صفوف على فرع الموظف فقط — الاشتراكات والضريبة المخزّنة لكل موظف
لا تُعاد حسابها، ومجاميع الفرع جزء من مجاميع الشركة لا رقم جديد.
"""

from decimal import Decimal

from core.models import Branch
from hr.models import Employee
from hr.services import assign_default_components
from reports.services import payroll_tax, social_insurance
from reports.tests_tax import JAN_2027, TaxReportBase


class PayrollBranchScopeTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        self.emp_a = self._employee("A-1", "51837")
        self.emp_b = Employee.objects.create(
            company=self.company,
            code="B-1",
            full_name_ar="موظف فرع ب",
            branch=self.branch_b,
            hire_date="2026-01-01",
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("10000"),
        )
        assign_default_components(self.emp_b)
        self.cycle = self._cycle()

    def test_payroll_tax_filters_rows_by_employee_branch(self):
        date_from, date_to = JAN_2027
        everything = payroll_tax(self.company, date_from, date_to)
        only_a = payroll_tax(self.company, date_from, date_to, branch=self.branch)
        only_b = payroll_tax(self.company, date_from, date_to, branch=self.branch_b)
        self.assertEqual(everything["totals"]["employee_count"], 2, everything["totals"])
        self.assertEqual(only_a["totals"]["employee_count"], 1, only_a["totals"])
        self.assertEqual(only_b["totals"]["employee_count"], 1, only_b["totals"])
        self.assertEqual({r["employee_code"] for r in only_a["rows"]}, {"A-1"}, only_a["rows"])
        self.assertEqual({r["employee_code"] for r in only_b["rows"]}, {"B-1"}, only_b["rows"])
        # الفرعان معًا = الشركة: التصفية لا تعيد حساب أي مبلغ.
        self.assertEqual(
            Decimal(only_a["totals"]["tax"]) + Decimal(only_b["totals"]["tax"]),
            Decimal(everything["totals"]["tax"]),
        )

    def test_social_insurance_filters_rows_by_employee_branch(self):
        date_from, date_to = JAN_2027
        everything = social_insurance(self.company, date_from, date_to)
        only_a = social_insurance(self.company, date_from, date_to, branch=self.branch)
        only_b = social_insurance(self.company, date_from, date_to, branch=self.branch_b)
        self.assertEqual(everything["totals"]["employee_count"], 2, everything["totals"])
        self.assertEqual(only_a["totals"]["employee_count"], 1, only_a["totals"])
        self.assertEqual(only_b["totals"]["employee_count"], 1, only_b["totals"])
        self.assertEqual(
            Decimal(only_a["totals"]["total"]) + Decimal(only_b["totals"]["total"]),
            Decimal(everything["totals"]["total"]),
        )
