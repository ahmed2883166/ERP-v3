"""شهر بلا أجر: التأمينات التزام كامل على 2210 ومقابله مديونية على الموظف."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee, PayrollResult
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class UnpaidLeaveInsuranceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة إجازة بلا أجر")
        cls.company.prevent_self_approval = False
        cls.company.save(update_fields=["prevent_self_approval"])
        activate_core_modules(cls.company)
        seed_default_chart(cls.company)
        create_fiscal_year(cls.company, 2027)
        roles = seed_default_roles(cls.company)
        branch = cls.company.branches.filter(is_main=True).first()
        cls.branch = branch
        cls.user = User.objects.create_user(
            username="hr4",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, branch)
        seed_company_hr_defaults(cls.company)
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="U1",
            full_name_ar="موظف بلا أجر",
            branch=branch,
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
        resp = self.client.post(
            "/api/hr/leave-requests/",
            # عدد الأيام مشتق من أيام العمل (M-062): لا يُرسل رقم مخالف.
            {"employee": self.employee.pk, "kind": "unpaid", "start_date": start, "end_date": end},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.client.post(f"/api/hr/leave-requests/{resp.data['id']}/approve/").status_code, 200)

    def _cycle(self, start, end):
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {"period_start": start, "period_end": end, "payment_date": end},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        self.assertEqual(self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/").status_code, 200)
        return cycle_id

    def _post(self, cycle_id):
        for action in ("send_to_review", "approve", "post"):
            resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/{action}/")
            self.assertEqual(resp.status_code, 200, resp.content)
        return JournalLine.objects.filter(entry__company=self.company, entry__source_id__isnull=False)

    def _account_totals(self, cycle_id):
        from hr.models import PayrollCycle

        entry = PayrollCycle.objects.get(pk=cycle_id).journal_entry
        totals = {}
        for line in entry.lines.select_related("account"):
            totals.setdefault(line.account.code, [Decimal("0"), Decimal("0")])
            totals[line.account.code][0] += line.debit
            totals[line.account.code][1] += line.credit
        return totals

    def test_full_unpaid_month_puts_both_shares_on_the_employee(self):
        self._leave("2027-06-01", "2027-06-30", "30")
        cycle_id = self._cycle("2027-06-01", "2027-06-30")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)
        self.assertEqual(result.earnings_total, Decimal("0.00"))
        self.assertEqual(result.net_pay, Decimal("0.00"))
        self.assertEqual(result.employer_share_total, Decimal("0.00"), "الشركة لا تتحمل حصة في شهر بلا أجر")
        self._post(cycle_id)
        totals = self._account_totals(cycle_id)
        # 11% + 18.75% على 10,000 = 2,975 كلها مديونية على الموظف
        self.assertEqual(totals["1156"][0], Decimal("2975.00"))
        self.assertEqual(totals["2210"][1], Decimal("2975.00"))
        self.assertNotIn("6210", totals)

    def test_partial_unpaid_month_company_bears_only_worked_days(self):
        self._leave("2027-06-01", "2027-06-15", "15")
        cycle_id = self._cycle("2027-06-01", "2027-06-30")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)
        # 18.75% × 10,000 = 1,875 نصفها على الشركة ونصفها على الموظف
        self.assertEqual(result.employer_share_total, Decimal("937.50"))
        self._post(cycle_id)
        totals = self._account_totals(cycle_id)
        self.assertEqual(totals["6210"][0], Decimal("937.50"))
        self.assertEqual(totals["1156"][0], Decimal("937.50"))
        self.assertEqual(totals["2210"][1], Decimal("2975.00"), "الالتزام للمصلحة كامل دائمًا")
        # أيام الخصم أيام عمل (بند M-061): 13 يومًا من 26، فالراتب 5,666.67
        # لا نصفه، وصافي = 5,666.67 − 1,100 (حصة الموظف) = 4,566.67
        self.assertEqual(totals["2200"][1], Decimal("4566.67"))

    def test_open_debt_is_recovered_from_the_next_payroll(self):
        self._leave("2027-06-01", "2027-06-30", "30")
        june = self._cycle("2027-06-01", "2027-06-30")
        self._post(june)
        july = self._cycle("2027-07-01", "2027-07-31")
        result = PayrollResult.objects.get(cycle_id=july, employee=self.employee)
        from hr.models import PayrollResultLine

        recovery = PayrollResultLine.objects.get(result=result, code_snapshot="INS-REC-DED")
        self.assertEqual(recovery.amount, Decimal("2975.0000"))
        self._post(july)
        totals = self._account_totals(july)
        self.assertEqual(totals["1156"][1], Decimal("2975.00"), "الاسترداد يقفل المديونية")
