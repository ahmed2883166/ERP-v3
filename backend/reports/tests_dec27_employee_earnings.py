"""بيان استحقاقات الموظفين — صف لكل موظف لفترة حرة (٢٧ ديسمبر ٢٠٢٦).

الأرقام من الدورات الكاملة داخل المدى (المرتب شهري)، ومن لقطات كشف المرتب
نفسها: الأساسي، وسطور الاستحقاق غير الأساسي، والإجمالي — فتطابق القسيمة.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from hr.models import EmployeeComponent, PayrollComponent
from hr.tests import HrTestBase
from reports.services import employee_earnings

JAN = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class EmployeeEarningsReportTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E001", basic="10000", insurance_wage="10000")
        self.second = self._employee(code="E002", basic="7000", insurance_wage="7000")
        self.allowance = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-HOUS",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1500"),
            expense_account=get_account(self.company, "6200"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=self.allowance,
            value=Decimal("1500"),
            effective_from=datetime.date(2026, 1, 1),
        )
        self.cycle = self._run_cycle_to(self._cycle(), "posted")

    def _report(self, date_from=JAN[0], date_to=JAN[1], **kwargs):
        return employee_earnings(self.company, date_from, date_to, **kwargs)

    def test_one_row_per_employee_with_basic_allowances_and_total(self):
        report = self._report()
        self.assertEqual(len(report["rows"]), 2)
        row = next(item for item in report["rows"] if item["employee_code"] == "E001")
        self.assertEqual(Decimal(row["basic"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["allowances"]), Decimal("1500.00"))
        self.assertEqual(Decimal(row["total"]), Decimal("11500.00"))
        # الإجمالي = الأساسي + البدلات، والقائمة تفصّل البدلات.
        self.assertEqual(
            Decimal(row["basic"]) + Decimal(row["allowances"]),
            Decimal(row["total"]),
        )
        self.assertEqual([item["name"] for item in row["items"]], ["بدل سكن"])
        # موظف بلا بدلات: الأساسي = الإجمالي.
        second = next(item for item in report["rows"] if item["employee_code"] == "E002")
        self.assertEqual(Decimal(second["allowances"]), Decimal("0.00"))
        self.assertEqual(Decimal(second["total"]), Decimal(second["basic"]))

    def test_totals_row_sums_every_employee(self):
        report = self._report()
        totals = report["totals"]
        self.assertEqual(totals["employee_count"], 2)
        self.assertEqual(Decimal(totals["basic"]), Decimal("17000.00"))
        self.assertEqual(Decimal(totals["allowances"]), Decimal("1500.00"))
        self.assertEqual(Decimal(totals["total"]), Decimal("18500.00"))

    def test_range_inside_one_month_reads_the_whole_month(self):
        report = self._report(datetime.date(2027, 1, 10), datetime.date(2027, 1, 20))
        self.assertEqual(report["basis"], "whole_month")
        self.assertEqual(len(report["rows"]), 2)

    def test_full_range_uses_cycles_only(self):
        report = self._report(datetime.date(2026, 12, 1), datetime.date(2027, 2, 28))
        self.assertEqual(report["basis"], "cycles")
        self.assertEqual(len(report["rows"]), 2)

    def test_draft_cycle_is_not_counted(self):
        self._run_cycle_to(self._cycle((datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))), "calculated")
        report = self._report(datetime.date(2027, 1, 1), datetime.date(2027, 2, 28))
        self.assertEqual(len(report["rows"]), 2)
        self.assertEqual(report["cycle_ids"], [self.cycle.pk])

    def test_employee_filter_returns_that_employee_only(self):
        report = self._report(employee=self.second.pk)
        self.assertEqual([row["employee_code"] for row in report["rows"]], ["E002"])
        self.assertEqual(report["totals"]["employee_count"], 1)

    def test_range_spanning_two_months_reads_the_intersecting_cycles(self):
        """١٥ يناير ← ٢٠ فبراير: لا دورة كاملة داخل المدى، فتُقرأ الدورات المتقاطعة."""
        report = self._report(datetime.date(2027, 1, 15), datetime.date(2027, 2, 20))
        self.assertEqual(report["basis"], "intersecting")
        self.assertEqual(report["cycle_ids"], [self.cycle.pk])
        self.assertEqual(len(report["rows"]), 2)

    def test_branch_scope_is_reported_in_the_payload(self):
        report = self._report(branch=self.branch)
        self.assertEqual(report["branch_id"], self.branch.pk)
        self.assertEqual(report["branch_name"], self.branch.name)
        self.assertEqual(len(report["rows"]), 2)
