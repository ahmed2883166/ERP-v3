"""أمر إصلاح أيام الإجازات القديمة (`fix_leave_days`).

قبل M-062 كان الحقل يُكتب بيد، فبقيت صفوف على أرقام لا تطابق أيام العمل
(30 يومًا مسجلة 0.5، وشهر مسجل 31 بالجُمَع). الأمر يعرض المخالف ويصلحه
بـ`--apply`، ولا يلمس نصف اليوم الصريح على تاريخ واحد.
"""

import datetime
import io
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import CommandError

from hr.models import LeaveRequest
from hr.tests import HrTestBase


class FixLeaveDaysCommandTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-FIX", basic="9000", insured=False, insurance_wage="0", hire="2025-01-01")

    def _leave(self, start, end, days, status=LeaveRequest.Status.APPROVED):
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=start,
            end_date=end,
            days=Decimal(str(days)),
            status=status,
        )

    def _run(self, **options):
        out = io.StringIO()
        call_command("fix_leave_days", company=self.company.pk, stdout=out, **options)
        return out.getvalue()

    def test_dry_run_reports_without_saving(self):
        leave = self._leave(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), "31")
        output = self._run()
        self.assertIn(f"#{leave.pk}", output)
        self.assertIn("عرض فقط", output)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("31.00"))

    def test_apply_sets_days_to_working_days(self):
        # مارس 2026: 31 يومًا تقويميًا فيها 4 جُمَع → 27 يوم عمل.
        leave = self._leave(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), "31")
        output = self._run(apply=True)
        self.assertIn("حُفظ 1", output)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("27.00"))

    def test_half_day_on_a_single_date_is_left_alone(self):
        leave = self._leave(datetime.date(2026, 3, 2), datetime.date(2026, 3, 2), "0.5")
        self._run(apply=True)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("0.50"))

    def test_a_correct_row_is_not_touched(self):
        leave = self._leave(datetime.date(2026, 3, 2), datetime.date(2026, 3, 4), "3")
        output = self._run(apply=True)
        self.assertIn("يحتاج إصلاحًا 0", output)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("3.00"))

    def test_a_span_without_working_days_is_reported_and_skipped(self):
        friday = datetime.date(2026, 3, 6)
        leave = self._leave(friday, friday, "1")
        output = self._run(apply=True)
        self.assertIn("لا أيام عمل", output)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("1.00"))

    def test_leave_inside_a_posted_cycle_is_reviewed_not_fixed(self):
        leave = self._leave(datetime.date(2027, 1, 3), datetime.date(2027, 1, 31), "31")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")

        output = self._run(apply=True)
        self.assertIn("دورة مرتبات مرحّلة", output)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("31.00"))

        # بسويتش صريح: المستخدم قرر إنه يعدّل رصيد فترة مدفوعة.
        self._run(apply=True, include_posted_payroll=True)
        leave.refresh_from_db()
        self.assertEqual(leave.days, Decimal("25.00"))

    def test_closed_requests_are_skipped_unless_requested(self):
        rejected = self._leave(
            datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), "31", status=LeaveRequest.Status.REJECTED
        )
        self._run(apply=True)
        rejected.refresh_from_db()
        self.assertEqual(rejected.days, Decimal("31.00"))
        self._run(apply=True, include_closed=True)
        rejected.refresh_from_db()
        self.assertEqual(rejected.days, Decimal("27.00"))

    def test_unknown_company_is_refused(self):
        with self.assertRaises(CommandError):
            call_command("fix_leave_days", company=999999, stdout=io.StringIO())
