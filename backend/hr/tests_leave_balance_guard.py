"""رصيد الإجازات: عرض السالب، ومنع اعتماد طلب أكبر من المتاح."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from hr.models import LeaveRequest
from hr.services import leave_balance
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class LeaveBalanceGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from hr.tests_leftovers import make_employee

        cls.company = create_company_with_setup(name="شركة رصيد الإجازات")
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        branch = cls.company.branches.filter(is_main=True).first()
        cls.branch = branch
        cls.user = User.objects.create_user(
            username="hrlb",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, branch)

        cls.employee = make_employee(cls.company, branch)
        cls.employee.hire_date = datetime.date(2025, 1, 1)
        cls.employee.save(update_fields=["hire_date"])

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # هذه التستات عن الحارس لا عن الترحيل (M-057): السقف صفر لعزل الرصيد
        # على استحقاق السنة وحدها، وإلا دخل المُرحَّل من 2025 و2026 في الحساب.
        from hr.services import leave_policy_for

        policy = leave_policy_for(self.company)
        policy.carryover_max_days = Decimal("0")
        policy.save(update_fields=("carryover_max_days",))

    def _span_for(self, working_days, start=datetime.date(2027, 3, 1)):
        """(بداية، نهاية) فترة فيها ``working_days`` يوم عمل بالضبط — الجمعة راحة."""
        remaining = working_days
        day = start
        while True:
            if day.weekday() != 4:
                remaining -= 1
                if remaining == 0:
                    return start.isoformat(), day.isoformat()
            day += datetime.timedelta(days=1)

    def _request(self, days, kind="annual"):
        # عدد الأيام مشتق من أيام العمل (M-062): الفترة تُبنى لتساوي العدد
        # المطلوب بدل كتابة رقم مخالف.
        start, end = self._span_for(days)
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {"employee": self.employee.pk, "kind": kind, "start_date": start, "end_date": end},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_balance_can_go_negative_instead_of_hiding_the_overspend(self):
        LeaveRequest.objects.create(
            employee=self.employee,
            kind="annual",
            start_date=datetime.date(2027, 3, 1),
            end_date=datetime.date(2027, 3, 31),
            days=Decimal("31"),
            status=LeaveRequest.Status.APPROVED,
        )
        balances = leave_balance(self.employee, year=2027)["balances"]["annual"]
        # 31 يومًا تقويميًا = 27 يوم عمل (الجمعة راحة) مقابل استحقاق 21
        self.assertEqual(balances["used"], "27.00")
        self.assertEqual(balances["remaining"], "-6.00", "العجز يظهر سالبًا لا صفرًا")

    def test_approved_leave_later_in_the_year_is_reserved_now(self):
        LeaveRequest.objects.create(
            employee=self.employee,
            kind="annual",
            start_date=datetime.date(2027, 11, 1),
            end_date=datetime.date(2027, 11, 21),
            days=Decimal("21"),
            status=LeaveRequest.Status.APPROVED,
        )
        balances = leave_balance(self.employee, year=2027)["balances"]["annual"]
        # 21 يومًا تقويميًا = 18 يوم عمل، محجوزة الآن ولو كانت في نوفمبر
        self.assertEqual(balances["used"], "18.00", "الإجازة المعتمدة لشهر قادم محجوزة من الرصيد")
        self.assertEqual(balances["remaining"], "3.00")

    def test_approving_more_than_the_balance_is_blocked_with_a_clear_message(self):
        request_id = self._request(31)
        resp = self.client.post(f"/api/hr/leave-requests/{request_id}/approve/")
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data)
        self.assertIn("21", message)
        self.assertIn("31", message)
        self.assertEqual(LeaveRequest.objects.get(pk=request_id).status, LeaveRequest.Status.PENDING)

    def test_approving_within_the_balance_passes(self):
        request_id = self._request(10)
        resp = self.client.post(f"/api/hr/leave-requests/{request_id}/approve/")
        self.assertEqual(resp.status_code, 200, resp.content)
        balances = leave_balance(self.employee, year=2027)["balances"]["annual"]
        self.assertEqual(balances["used"], "10.00")
        self.assertEqual(balances["remaining"], "11.00")

    def test_unpaid_leave_has_no_balance_limit(self):
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": self.employee.pk,
                "kind": "unpaid",
                "start_date": "2027-03-01",
                "end_date": "2027-04-30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        approved = self.client.post(f"/api/hr/leave-requests/{resp.data['id']}/approve/")
        self.assertEqual(approved.status_code, 200, approved.content)
