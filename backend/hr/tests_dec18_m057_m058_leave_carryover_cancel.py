"""بندا M-057 وM-058 (مراجعة 18/12).

**M-057:** رصيد الإجازة السنوية كان يبدأ من الصفر كل يناير، بينما بدل نهاية
الخدمة يحتسب الاستحقاق المتراكم عبر سنوات الخدمة — رقمان متناقضان لنفس
الموظف. الآن المتبقي يُرحَّل للسنة التالية بسقف في سياسة الإجازات.

**M-058:** لا سبيل لإلغاء إجازة معتمدة غير حذفها (فيضيع أثر الاعتماد)،
وداخل فترة مرتبات مرحّلة لا حذف ولا إلغاء. الآن الإلغاء مسار صريح يسجّل
مَن ألغى ومتى ولماذا، ويُرجع الرصيد، ويُرفض داخل دورة مرحّلة/مصروفة.
"""

import datetime
from decimal import Decimal

from core.clock import today as clock_today
from hr.models import LeaveRequest
from hr.services import leave_balance, leave_policy_for
from hr.tests import HrTestBase, make_user

URL = "/api/hr/leave-requests/"


class LeaveCarryoverTests(HrTestBase):
    """M-057: ترحيل المتبقي من الإجازة السنوية."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-CRY", basic="9000", insured=False, insurance_wage="0", hire="2025-01-01")

    def _policy(self, cap=None, start_year=2025):
        policy = leave_policy_for(self.company)
        policy.carryover_max_days = cap
        policy.carryover_start_year = start_year
        policy.save(update_fields=("carryover_max_days", "carryover_start_year"))
        return policy

    def _approved(self, start, end, days):
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=start,
            end_date=end,
            days=Decimal(days),
            status=LeaveRequest.Status.APPROVED,
        )

    def test_carryover_is_off_by_default(self):
        # السياسة الجديدة: صفر = لا ترحيل، وسنة البداية سنة الإنشاء.
        policy = leave_policy_for(self.company)
        self.assertEqual(Decimal(str(policy.carryover_max_days)), Decimal("0.00"))
        self.assertEqual(policy.carryover_start_year, clock_today().year)
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        balance = leave_balance(self.employee, 2027)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("0.00"))

    def test_carryover_starts_from_the_policy_year_not_the_hire_date(self):
        # البداية 2026: سنة 2025 لا تُرحَّل، فيبقى 21 − 5 = 16.
        self._policy(cap=None, start_year=2026)
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        balance = leave_balance(self.employee, 2027)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("16.00"))
        self.assertEqual(Decimal(balance["remaining"]), Decimal("37.00"))

    def test_unused_days_carry_into_the_next_year(self):
        self._policy(cap=None, start_year=2025)
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        balance = leave_balance(self.employee, 2027)["balances"]["annual"]
        # بلا سقف: 2025 (21 بلا استهلاك) + 2026 (21 − 5 = 16) = 37 مُرحَّلة،
        # وهو نفس ما يدفعه بدل نهاية الخدمة عن الرصيد المتراكم.
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("37.00"))
        self.assertEqual(Decimal(balance["entitlement"]), Decimal("21.00"))
        self.assertEqual(Decimal(balance["available"]), Decimal("58.00"))
        self.assertEqual(Decimal(balance["remaining"]), Decimal("58.00"))

    def test_carryover_is_capped_by_the_policy(self):
        self._policy(cap=Decimal("10"))
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        balance = leave_balance(self.employee, 2027)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("10.00"))
        self.assertEqual(Decimal(balance["remaining"]), Decimal("31.00"))

    def test_zero_cap_disables_carryover(self):
        self._policy(cap=Decimal("0"))
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        balance = leave_balance(self.employee, 2027)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("0.00"))
        self.assertEqual(Decimal(balance["remaining"]), Decimal("21.00"))

    def test_query_count_does_not_grow_with_the_years(self):
        """17 سنة خدمة = نفس عدد الاستعلامات: تقويم واحد لا استعلام لكل يوم."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def count_for(employee):
            with CaptureQueriesContext(connection) as captured:
                balance = leave_balance(employee, 2027)["balances"]["annual"]
            return len(captured.captured_queries), balance

        old_employee = self._employee(code="E-OLD", basic="9000", insured=False, insurance_wage="0", hire="2010-01-01")
        self._policy(cap=None, start_year=2010)
        old_queries, old_balance = count_for(old_employee)
        short_queries, _short_balance = count_for(self.employee)
        self.assertEqual(old_queries, short_queries, (old_queries, short_queries))
        self.assertLessEqual(old_queries, 15, old_queries)
        self.assertEqual(Decimal(old_balance["carried_in"]), Decimal("420.00"))

    def test_a_company_with_years_of_history_gets_no_retroactive_accrual(self):
        """صف شركة حقيقي بتاريخ طويل: صفر ترحيل، وبداية صريحة = سنة الإنشاء."""
        veteran = self._employee(code="E-OLD2", basic="9000", insured=False, insurance_wage="0", hire="2015-03-01")
        for year in (2016, 2018, 2020, 2022, 2024):
            LeaveRequest.objects.create(
                employee=veteran,
                kind=LeaveRequest.Kind.ANNUAL,
                start_date=datetime.date(year, 3, 2),
                end_date=datetime.date(year, 3, 9),
                days=Decimal("5"),
                status=LeaveRequest.Status.APPROVED,
            )
        policy = leave_policy_for(self.company)
        policy.refresh_from_db()
        self.assertEqual(Decimal(str(policy.carryover_max_days)), Decimal("0.00"))
        self.assertEqual(policy.carryover_start_year, clock_today().year)
        balance = leave_balance(veteran, 2026)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("0.00"))
        self.assertEqual(Decimal(balance["remaining"]), Decimal("30.00"))

    def test_the_first_year_has_no_carryover(self):
        balance = leave_balance(self.employee, 2025)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("0.00"))

    def test_approval_can_use_carried_days(self):
        # 16 مُرحَّلة (من 2026) + 21 استحقاق = 37 متاحة: طلب 25 يومًا يُعتمد.
        self._policy(cap=None, start_year=2026)
        self._approved(datetime.date(2026, 3, 2), datetime.date(2026, 3, 9), "5")
        leave = LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2027, 3, 1),
            end_date=datetime.date(2027, 4, 4),
            days=Decimal("25"),
            status=LeaveRequest.Status.PENDING,
        )
        resp = self.client.post(f"{URL}{leave.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)


class LeaveCancellationTests(HrTestBase):
    """M-058: إلغاء إجازة معتمدة بدل حذفها."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-CAN", basic="9000", insured=False, insurance_wage="0")

    def _leave(self, status=LeaveRequest.Status.APPROVED, start=None, end=None):
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=start or datetime.date(2027, 3, 2),
            end_date=end or datetime.date(2027, 3, 4),
            days=Decimal("3"),
            status=status,
            approved_by=self.approver if status == LeaveRequest.Status.APPROVED else None,
            approved_at=datetime.datetime(2026, 12, 18, 10, 0, tzinfo=datetime.timezone.utc)
            if status == LeaveRequest.Status.APPROVED
            else None,
        )

    def test_cancel_approved_leave_restores_the_balance_and_keeps_the_record(self):
        leave = self._leave()
        before = Decimal(leave_balance(self.employee, 2027)["balances"]["annual"]["used"])
        self.assertEqual(before, Decimal("3.00"))

        resp = self.client.post(f"{URL}{leave.pk}/cancel/", {"reason": "تغيير خطة الإجازة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.CANCELLED)
        self.assertEqual(leave.cancelled_by, self.user)
        self.assertIsNotNone(leave.cancelled_at)
        self.assertEqual(leave.cancellation_reason, "تغيير خطة الإجازة")
        # السجل باقٍ (لا حذف) والرصيد رجع.
        self.assertTrue(LeaveRequest.objects.filter(pk=leave.pk).exists())
        self.assertEqual(Decimal(leave_balance(self.employee, 2027)["balances"]["annual"]["used"]), Decimal("0.00"))

    def test_cancel_is_refused_inside_a_posted_payroll_period(self):
        leave = self._leave(start=datetime.date(2027, 1, 3), end=datetime.date(2027, 1, 5))
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")

        resp = self.client.post(f"{URL}{leave.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)

    def test_cancel_of_a_rejected_leave_is_refused(self):
        leave = self._leave(status=LeaveRequest.Status.REJECTED)
        resp = self.client.post(f"{URL}{leave.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.REJECTED)

    def test_pending_leave_can_be_cancelled_too(self):
        leave = self._leave(status=LeaveRequest.Status.PENDING)
        resp = self.client.post(f"{URL}{leave.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.CANCELLED)

    def test_cancel_needs_the_approval_permission(self):
        viewer = make_user(self.company, self.branch, "viewer-cancel", "viewer", self.roles)
        leave = self._leave()
        self.client.force_authenticate(user=viewer)
        resp = self.client.post(f"{URL}{leave.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)
