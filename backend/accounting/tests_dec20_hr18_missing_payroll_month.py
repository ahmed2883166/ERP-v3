"""HR-18: إقفال سنة فيها شهر بلا دورة مرتبات أصلًا.

مانع `payroll_cycles` يمسك الدورات القائمة غير المرحّلة. الشهر الذي لم
تُنشأ له دورة ليس له صف، فكان الإقفال يمر ومرتب شهر كامل بلا مصروف ولا
التزام. المانع الجديد `payroll_months_missing` يقفله.
"""

import datetime

from django.test import override_settings

from accounting.closing import close_fiscal_year, pre_close_check
from audit.models import AuditLog
from core.services import create_fiscal_year
from core.models import FiscalYear
from hr.models import PayrollCycle
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class MissingPayrollMonthTests(HrTestBase):
    def _fiscal_year(self):
        return FiscalYear.objects.get(company=self.company, start_date__year=2027)

    def _kinds(self):
        return {blocker["kind"]: blocker for blocker in pre_close_check(self.company, self._fiscal_year())}

    def _create_months(self, months):
        for month in months:
            start = datetime.date(2027, month, 1)
            end = (
                datetime.date(2027, month + 1, 1) - datetime.timedelta(days=1)
                if month < 12
                else datetime.date(2027, 12, 31)
            )
            PayrollCycle.objects.create(
                company=self.company,
                period_start=start,
                period_end=end,
                payment_date=end + datetime.timedelta(days=5),
            )

    def test_year_with_no_payroll_cycle_blocks_closing(self):
        self._employee(code="E001", hire="2027-01-01")
        blockers = self._kinds()
        self.assertIn("payroll_months_missing", blockers)
        self.assertEqual(blockers["payroll_months_missing"]["count"], 12)
        self.assertEqual(blockers["payroll_months_missing"]["items"][0]["label"], "2027-01")

    def test_one_missing_month_is_reported_alone(self):
        self._employee(code="E001", hire="2027-01-01")
        self._create_months([month for month in range(1, 13) if month != 9])
        blockers = self._kinds()
        self.assertEqual(blockers["payroll_months_missing"]["count"], 1)
        self.assertEqual(blockers["payroll_months_missing"]["items"][0]["label"], "2027-09")

    def test_all_months_covered_clears_the_blocker(self):
        self._employee(code="E001", hire="2027-01-01")
        self._create_months(range(1, 13))
        self.assertNotIn("payroll_months_missing", self._kinds())

    def test_months_before_hire_and_after_termination_are_not_blockers(self):
        # موظف يبدأ في يوليو وينتهي في سبتمبر: يناير–يونيو وأكتوبر–ديسمبر
        # بلا موظفين، فلا مرتب فيها ولا مانع.
        employee = self._employee(code="E001", hire="2027-07-01")
        employee.termination_date = datetime.date(2027, 9, 30)
        employee.save(update_fields=["termination_date"])
        self._create_months((7, 8, 9))
        self.assertNotIn("payroll_months_missing", self._kinds())

    # ---- الإقفال الفعلي: منع، تجاوز صريح مسجَّل، وسنة بلا موظفين ----
    def _closed_year(self):
        return create_fiscal_year(self.company, 2026)

    def test_close_is_refused_without_confirmation(self):
        self._employee(code="E001", hire="2026-01-01")
        fy = self._closed_year()
        with self.assertRaises(ValueError) as ctx:
            close_fiscal_year(self.company, fy, user=self.user)
        self.assertIn("أشهر بلا دورة مرتبات", str(ctx.exception))

    def test_close_passes_with_explicit_confirmation_and_is_audited(self):
        self._employee(code="E001", hire="2026-01-01")
        fy = self._closed_year()
        months = [f"2026-{month:02d}" for month in range(1, 13)]
        # مخصص الإجازات مانع مستقل (تُستَّر هنا عمدًا؛ تستاته في
        # tests_dec20_leave_provision_close) — التست ده عن أشهر المرتبات.
        closed, _entry = close_fiscal_year(
            self.company,
            fy,
            user=self.user,
            confirm_no_payroll_months=months,
            confirm_leave_provision_unposted=True,
        )
        self.assertTrue(closed.is_closed)
        audit = AuditLog.objects.get(company=self.company, action="confirm_no_payroll_months")
        self.assertEqual(audit.details["months"], months)
        self.assertEqual(audit.user_id, self.user.pk)

    def test_close_without_employees_needs_no_confirmation(self):
        # مفيش موظفين: لا مرتبات في السنة أصلًا، فلا مانع ولا تأكيد.
        fy = self._closed_year()
        closed, _entry = close_fiscal_year(self.company, fy, user=self.user)
        self.assertTrue(closed.is_closed)
        self.assertFalse(AuditLog.objects.filter(company=self.company, action="confirm_no_payroll_months").exists())
