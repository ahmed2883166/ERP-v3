"""بند ١٦ (١) — سقف الإجازة المرضية عند الاعتماد.

السقف = الاستحقاق السنوي في سياسة الشركة (`sick_days`) لا رقم محفور،
ويُطبَّق افتراضيًا (`enforce_sick_cap`)، ويمكن قفله لشركة استحقاقها مفتوح.
"""

import datetime
from decimal import Decimal

from hr.models import LeavePolicy, LeaveRequest
from hr.services import leave_policy_for
from hr.tests import HrTestBase


class SickLeaveCapTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E980", basic="30000", insured=False, insurance_wage="0")
        self.policy = leave_policy_for(self.company, on_date=datetime.date(2027, 1, 1))

    def _request(self, days, start="2027-01-03"):
        start_date = datetime.date.fromisoformat(start)
        end_date = start_date + datetime.timedelta(days=days - 1)
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.SICK,
            start_date=start_date,
            end_date=end_date,
            days=Decimal(days),
            status=LeaveRequest.Status.PENDING,
            created_by=self.user,
        )

    def _approve(self, leave):
        self.client.force_authenticate(user=self.user)
        return self.client.post(f"/api/hr/leave-requests/{leave.pk}/approve/", {}, format="json")

    def test_request_over_the_cap_is_refused_with_the_number(self):
        over = Decimal(self.policy.sick_days) + Decimal("5")
        leave = self._request(int(over))
        resp = self._approve(leave)
        self.assertEqual(resp.status_code, 400, resp.content)
        body = resp.content.decode()
        self.assertIn("سقف الإجازة المرضية", body)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.PENDING)

    def test_request_within_the_cap_is_approved(self):
        leave = self._request(2)
        resp = self._approve(leave)
        self.assertEqual(resp.status_code, 200, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)

    def test_switch_off_skips_the_cap(self):
        LeavePolicy.objects.filter(pk=self.policy.pk).update(enforce_sick_cap=False)
        over = Decimal(self.policy.sick_days) + Decimal("5")
        leave = self._request(int(over))
        resp = self._approve(leave)
        self.assertEqual(resp.status_code, 200, resp.content)
