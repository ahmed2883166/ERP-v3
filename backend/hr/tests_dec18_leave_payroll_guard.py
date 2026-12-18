"""اعتماد إجازة داخل فترة مرتبات مرحّلة/مصروفة مرفوض.

المرتبات المرحّلة حسبت أثر الأيام على المرتب؛ اعتماد إجازة بعدها يغيّر
رصيد الإجازة وأثرها على مرتب صُرف فعلًا بلا أي تسوية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee, LeaveRequest, PayrollCycle
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

PERIOD_START = datetime.date(2026, 3, 1)
PERIOD_END = datetime.date(2026, 3, 31)


class LeaveApprovalInsidePostedPayrollTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="leave-hr-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-LEAVE-1",
            full_name_ar="موظف إجازة",
            hire_date=datetime.date(2025, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cycle(self, status):
        return PayrollCycle.objects.create(
            company=self.company,
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            payment_date=PERIOD_END,
            status=status,
        )

    def _leave(self, start, end):
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=start,
            end_date=end,
            days=Decimal("1"),
            status=LeaveRequest.Status.PENDING,
        )

    def test_leave_inside_posted_payroll_is_refused(self):
        self._cycle(PayrollCycle.Status.POSTED)
        leave = self._leave(datetime.date(2026, 3, 10), datetime.date(2026, 3, 11))
        resp = self.client.post(f"/api/hr/leave-requests/{leave.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.PENDING)

    def test_leave_inside_paid_payroll_is_refused(self):
        self._cycle(PayrollCycle.Status.PAID)
        leave = self._leave(datetime.date(2026, 3, 20), datetime.date(2026, 3, 21))
        resp = self.client.post(f"/api/hr/leave-requests/{leave.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_leave_inside_draft_payroll_is_allowed(self):
        self._cycle(PayrollCycle.Status.DRAFT)
        leave = self._leave(datetime.date(2026, 3, 10), datetime.date(2026, 3, 11))
        resp = self.client.post(f"/api/hr/leave-requests/{leave.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)

    def test_leave_outside_posted_payroll_is_allowed(self):
        self._cycle(PayrollCycle.Status.POSTED)
        leave = self._leave(datetime.date(2026, 4, 10), datetime.date(2026, 4, 11))
        resp = self.client.post(f"/api/hr/leave-requests/{leave.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
