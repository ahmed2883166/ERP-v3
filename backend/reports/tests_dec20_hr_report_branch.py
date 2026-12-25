"""بند ٢١٩ — تقرير الفرع في تقارير المرتبات يعيد كتابة الماضي.

التصفية كانت على فرع الموظف الحالي (`employee__branch`)؛ نقل موظف بين
فرعين يجعل صفوف دورات فرعه القديم تظهر في تقرير الفرع الجديد وتختفي من
تقرير فرعها. المرجع لقطة فرع النتيجة وقت الاحتساب، والصفوف القديمة بلا
لقطة تُنسب لفرع الموظف الحالي حتى لا تختفي.
"""

from decimal import Decimal


from core.models import Branch
from hr.models import Employee, PayrollResult
from reports.services import payroll_tax, social_insurance
from reports.tests_tax import JAN_2027, TaxReportBase


class PayrollReportBranchSnapshotTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee("E500", "51837", insurance_wage="30000")
        self.cycle = self._cycle()
        self.second_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")

    def _transfer(self):
        """نقل الموظف للفرع التاني بعد اعتماد دورة يناير."""
        self.employee.branch = self.second_branch
        self.employee.save(update_fields=["branch"])

    def test_payroll_tax_row_stays_on_the_branch_of_its_period(self):
        self._transfer()

        old_branch = payroll_tax(self.company, *JAN_2027, branch=self.branch)
        self.assertEqual(len(old_branch["rows"]), 1)
        self.assertEqual(old_branch["rows"][0]["employee_code"], "E500")
        self.assertEqual(Decimal(old_branch["totals"]["tax"]), Decimal("9979.17"))

        new_branch = payroll_tax(self.company, *JAN_2027, branch=self.second_branch)
        self.assertEqual(new_branch["rows"], [])

    def test_insurance_report_follows_the_same_snapshot(self):
        self._transfer()

        old_branch = social_insurance(self.company, *JAN_2027, branch=self.branch)
        self.assertEqual(len(old_branch["rows"]), 1)
        self.assertEqual(Decimal(old_branch["rows"][0]["employee_share"]), Decimal("1837.00"))

        new_branch = social_insurance(self.company, *JAN_2027, branch=self.second_branch)
        self.assertEqual(new_branch["rows"], [])

    def test_legacy_result_without_branch_snapshot_falls_back_to_employee(self):
        # صفوف ما قبل العمود (لقطة فرع فاضية) تفضل ظاهرة على فرع الموظف.
        PayrollResult.objects.filter(cycle=self.cycle).update(branch=None)
        report = payroll_tax(self.company, *JAN_2027, branch=self.branch)
        self.assertEqual(len(report["rows"]), 1)

    def test_no_branch_filter_keeps_every_row(self):
        self._transfer()
        report = payroll_tax(self.company, *JAN_2027)
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(Employee.objects.filter(company=self.company).count(), 1)
