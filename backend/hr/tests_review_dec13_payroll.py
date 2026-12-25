"""بنود مراجعة 2026-12-13 — القسم الخامس، HR مرتبات (المجموعة الثانية).

27 مكافأة تُدفع مرتين، 28 مكافأة تُؤكَّد بلا دفع، 32 فرع بصافي صفر،
34 قرارا زيادة بنفس تاريخ السريان، 35 قفل بلا معاملة.
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import get_account
from core.models import Branch
from hr.models import (
    BonusLine,
    BonusRun,
    Employee,
    EmployeeComponent,
    PayrollComponent,
    SalaryIncreaseDecision,
)
from hr.services import approve_salary_increase, change_employee_salary
from hr.services import salary_for_date
from hr.tests import FUTURE_START, HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class BonusDoublePayTests(HrTestBase):
    """27: فك قفل المكافأة ثم احتساب دورة أخرى يدفعها مرتين."""

    def _run(self):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-ALLOW",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {"title": "مكافأة", "component": component.pk, "scope": "list", "value": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/bonus-lines/", {"run": run_id, "employee": employee.pk, "amount": "1000"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        return run_id, employee

    def test_release_after_approval_of_the_claiming_cycle_is_refused(self):
        run_id, _employee = self._run()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        self.assertEqual(BonusRun.objects.get(pk=run_id).status, "included")
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/release/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_released_line_cannot_be_confirmed_by_the_old_cycle(self):
        run_id, _employee = self._run()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/release/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # الاعتماد بعد فك القفل كان يؤكد الإدراج ويضيع المكافأة أو يدفعها مرتين.
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أعد احتساب", str(resp.json()))
        self.assertIsNone(BonusLine.objects.get(run_id=run_id).included_at)


class BonusConfirmedWithoutPaymentTests(HrTestBase):
    """28: مكافأة تُؤكَّد مُدرجة وهي لم تُدفع لأن الموظف خرج من الاحتساب."""

    def test_line_released_when_employee_leaves_the_calculation(self):
        employee = self._employee()
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-TEST",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {"title": "مكافأة", "component": component.pk, "scope": "list", "value": "1000"},
            format="json",
        )
        run_id = resp.data["id"]
        self.client.post(
            "/api/hr/bonus-lines/", {"run": run_id, "employee": employee.pk, "amount": "1000"}, format="json"
        )
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)

        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        line = BonusLine.objects.get(run_id=run_id)
        self.assertEqual(line.included_cycle_id, cycle_id)

        # الموظف استقال قبل بداية الفترة: خرج من الاحتساب، والسطر يجب ألا يبقى محجوزًا.
        employee.termination_date = datetime.date(2026, 12, 1)
        employee.status = Employee.Status.RESIGNED
        employee.save(update_fields=("termination_date", "status"))
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        line.refresh_from_db()
        self.assertIsNone(line.included_cycle_id)
        self.assertIsNone(line.included_at)
        self.assertNotEqual(BonusRun.objects.get(pk=run_id).status, "included")


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class ZeroNetBranchTests(HrTestBase):
    """32: فرع بصافي صفر يعطّل صرف دورة الشركة كلها."""

    def test_zero_net_branch_does_not_block_the_others(self):
        other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self._employee(code="E-A", basic="30000", hire="2026-01-01")
        employee_b = Employee.objects.create(
            company=self.company,
            code="E-B",
            full_name_ar="موظف فرع ثانٍ",
            branch=other,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("3000"),
            currency=self.company.currency,
            is_insured=False,
        )
        deduction = PayrollComponent.objects.create(
            company=self.company,
            code="DED-ZERO",
            name_ar="استقطاع كامل",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2120"),
        )
        EmployeeComponent.objects.create(
            employee=employee_b,
            component=deduction,
            value=Decimal("3000"),
            effective_from=datetime.date(2026, 1, 1),
        )

        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        result_b = cycle.results.get(employee=employee_b)
        self.assertEqual(result_b.net_pay, Decimal("0.00"))

        self._fund("500000")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        payments = resp.data["payments"]
        self.assertEqual(len(payments), 1)
        net_a = cycle.results.exclude(employee=employee_b).first().net_pay
        self.assertEqual(Decimal(payments[0]["amount"]), net_a)
        self.assertEqual(JournalLine.objects.filter(entry__company=self.company, account__code="2120").count(), 1)


class SameMonthIncreaseTests(HrTestBase):
    """34: قرارا زيادة بنفس شهر السريان — الثاني يمحو الأول."""

    def _decision(self, title):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            {
                "title": title,
                "scope": "list",
                "increase_type": "percent",
                "value": "10",
                "effective_year": FUTURE_START.year,
                "effective_month": FUTURE_START.month,
                "employees": [self._employee(code="E001", basic="10000").pk],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        return decision_id

    def test_second_decision_same_effective_date_is_refused(self):
        first = self._decision("زيادة أولى")
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{first}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        employee = Employee.objects.get(company=self.company, code="E001")
        # السريان يناير 2028 مستقبلي: الزيادة في السجل التاريخي وحده
        # (مراجعة 15/12 — بند D4).
        self.assertEqual(employee.basic_salary, Decimal("10000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START), Decimal("11000.00"))

        # قرار ثانٍ بنفس تاريخ السريان: تطبيقه كان يحسب من الراتب الأصلي فيمحو الأول.
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            {
                "title": "زيادة ثانية",
                "scope": "list",
                "increase_type": "percent",
                "value": "20",
                "effective_year": FUTURE_START.year,
                "effective_month": FUTURE_START.month,
                "employees": [employee.pk],
            },
            format="json",
        )
        second = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/hr/salary-increase-decisions/{second}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{second}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        employee.refresh_from_db()
        self.assertEqual(salary_for_date(employee, FUTURE_START), Decimal("11000.00"))
        self.assertEqual(SalaryIncreaseDecision.objects.get(pk=second).status, "approved")


class AtomicLockTests(HrTestBase):
    """35: select_for_update بلا معاملة يُحرَّر فورًا."""

    def test_salary_change_and_approval_run_inside_a_transaction(self):
        self.assertTrue(hasattr(change_employee_salary, "__wrapped__"))
        self.assertTrue(hasattr(approve_salary_increase, "__wrapped__"))
