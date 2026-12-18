"""نصف يوم بدون أجر يُخصم نصفًا لا يومًا كاملًا.

الحساب كان يعدّ تواريخ الإجازة لا أيامها: إجازة بدون أجر بيوم واحد
مسجَّلة 0.5 يوم كانت تُخصم يومًا كاملًا من أيام الاستحقاق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee, PayrollResult
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class HalfDayUnpaidLeaveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        cls.company.prevent_self_approval = False
        cls.company.save(update_fields=["prevent_self_approval"])
        activate_core_modules(cls.company)
        seed_default_chart(cls.company)
        create_fiscal_year(cls.company, 2027)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="hr-half-day", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        seed_company_hr_defaults(cls.company)
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="H1",
            full_name_ar="موظف نصف يوم",
            branch=cls.branch,
            hire_date=datetime.date(2025, 1, 1),
            basic_salary=Decimal("10000"),
            insurance_wage=Decimal("10000"),
            is_insured=True,
            currency=cls.company.currency,
        )
        assign_default_components(cls.employee)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _leave(self, start, end, days):
        body = {"employee": self.employee.pk, "kind": "unpaid", "start_date": start, "end_date": end}
        # العدد مشتق من أيام العمل (M-062)؛ نصف اليوم وحده يُرسل صراحةً.
        if Decimal(str(days)) < 1:
            body["days"] = days
        resp = self.client.post(
            "/api/hr/leave-requests/",
            body,
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.client.post(f"/api/hr/leave-requests/{resp.data['id']}/approve/").status_code, 200)

    def _calculated_cycle(self, start, end):
        resp = self.client.post(
            "/api/hr/payroll-cycles/", {"period_start": start, "period_end": end, "payment_date": end}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)

    def test_half_day_unpaid_leave_deducts_half_day(self):
        self._leave("2027-03-10", "2027-03-10", "0.5")
        result = self._calculated_cycle("2027-03-01", "2027-03-31")
        # 10,000 × 29.5 / 30 = 9,833.33 لا 9,666.67 (خصم يوم كامل).
        basic = result.lines.get(code_snapshot="BASIC")
        self.assertEqual(basic.amount, Decimal("9833.33"))

    def test_full_day_unpaid_leave_still_deducts_a_full_day(self):
        self._leave("2027-03-10", "2027-03-10", "1")
        result = self._calculated_cycle("2027-03-01", "2027-03-31")
        basic = result.lines.get(code_snapshot="BASIC")
        self.assertEqual(basic.amount, Decimal("9666.67"))
