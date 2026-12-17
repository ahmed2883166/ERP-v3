"""دفعة 3 من إصلاح تقرير مراجعة 14/12 — بنود المرتبات.

كل اختبار هنا يثبت العيب أولًا (أو يثبت الإصلاح بعده): الأرقام مكتوبة
يدويًا من قواعد القانون لا من كود التطبيق.
"""

import datetime
from decimal import Decimal


from accounting.services import get_account
from core.models import Branch, User
from core.services import create_fiscal_year
from hr.models import (
    BonusRun,
    Employee,
    EmployeeComponent,
    EmployeeLoan,
    EndOfServiceSettlement,
    PayrollComponent,
    PayrollCycle,
    PayrollResultLine,
    SalaryIncreaseDecision,
)
from hr.services import (
    _insurance_rates,
    _rule_configuration_for,
    change_employee_salary,
    salary_for_date,
)
from hr.tests import HrTestBase, make_company, make_user
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from treasury.models import TreasuryAccount


def _user_with_modules(test, username, modules, branch=None, role_code=None):
    """مستخدم بدور يحمل كل صلاحيات موديولات محددة — لا core:branch_all."""
    role = Role.objects.create(company=test.company, code=role_code or f"role_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code__in=modules):
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username,
        password="x",
        role=User.Role.HR,
        company=test.company,
        branch=branch or test.branch,
    )
    assign_role(user, role, test.company, branch or test.branch)
    return user


class InactiveComponentTests(HrTestBase):
    """بند 3: عنصر مرتبات غير نشط ما زال يُحتسب."""

    def test_inactive_component_is_not_calculated(self):
        employee = self._employee(code="E001", basic="30000")
        component = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-X",
            name_ar="بدل خاص",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1000"),
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
            is_active=True,
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("1000"),
            effective_from=datetime.date(2026, 1, 1),
        )
        # العنصر نفسه أُوقف من شاشة العناصر — ربط الموظف به يبقى كما هو.
        component.is_active = False
        component.save(update_fields=("is_active",))
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        codes = set(PayrollResultLine.objects.filter(result__cycle_id=cycle_id).values_list("code_snapshot", flat=True))
        self.assertNotIn("ALLOW-X", codes)


class FutureSalaryTests(HrTestBase):
    """بند 4: راتب مستقبلي (2028) يغيّر الراتب الحالي فورًا."""

    def test_future_salary_change_does_not_touch_current_basic(self):
        employee = self._employee(code="E001", basic="30000")
        change_employee_salary(
            employee,
            Decimal("40000"),
            datetime.date(2028, 1, 1),
            "raise",
            reason="زيادة مقررة 2028",
            actor=self.user,
        )
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("30000.00"))
        self.assertEqual(salary_for_date(employee, datetime.date(2026, 12, 14)), Decimal("30000.00"))
        self.assertEqual(salary_for_date(employee, datetime.date(2028, 6, 1)), Decimal("40000.00"))

    def test_effective_salary_change_updates_current_basic(self):
        employee = self._employee(code="E002", basic="30000")
        change_employee_salary(
            employee, Decimal("35000"), datetime.date(2026, 12, 1), "raise", reason="زيادة سارية", actor=self.user
        )
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("35000.00"))


class LoanDisbursementGuardTests(HrTestBase):
    """بند 5: سلفة لمنتهي الخدمة أو بتاريخ مستقبلي تُصرف الآن."""

    def _loan(self, employee, issue_date):
        return EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LN-1",
            issue_date=issue_date,
            principal=Decimal("6000"),
            installment_count=3,
            installment_amount=Decimal("2000"),
            outstanding_balance=Decimal("0"),
        )

    def test_loan_of_resigned_employee_is_refused(self):
        employee = self._employee(code="E001", basic="30000")
        employee.status = Employee.Status.RESIGNED
        employee.termination_date = datetime.date(2026, 11, 30)
        employee.save(update_fields=("status", "termination_date"))
        self._fund("100000")
        loan = self._loan(employee, datetime.date(2026, 12, 1))
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction_id)

    def test_loan_of_terminated_employee_with_future_date_is_refused(self):
        """الحالة المرصودة: منتهي الخدمة بسلفة بتاريخ 2027 — تُصرف الآن."""
        employee = self._employee(code="E002", basic="30000")
        employee.status = Employee.Status.RESIGNED
        employee.termination_date = datetime.date(2026, 11, 30)
        employee.save(update_fields=("status", "termination_date"))
        self._fund("100000")
        loan = self._loan(employee, datetime.date(2027, 6, 1))
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))


class EndOfServiceLeaveCapTests(HrTestBase):
    """بند 6: أيام إجازة نهاية خدمة بلا سقف (10,000 يوم = 3,333,333.33)."""

    def test_absurd_leave_days_are_refused(self):
        employee = self._employee(code="E001", basic="10000", hire="2024-01-01")
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2026-12-31",
                "reason": "resignation",
                "unused_leave_days": "10000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(EndOfServiceSettlement.objects.filter(employee=employee).exists())

    def test_leave_days_within_accrual_are_accepted(self):
        employee = self._employee(code="E002", basic="10000", hire="2024-01-01")
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2026-12-31",
                "reason": "resignation",
                "unused_leave_days": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = EndOfServiceSettlement.objects.get(employee=employee)
        self.assertEqual(settlement.unused_leave_amount, Decimal("3333.33"))


class PayslipScopeTests(HrTestBase):
    """بند 7: قسيمة بفرع الموظف الحالي وبرقم حساب بنكي كامل."""

    def test_payslip_uses_result_branch_and_masked_account(self):
        employee = self._employee(code="E001", basic="30000")
        employee.bank_account = "EG380019000500000000263180002"
        employee.bank_name = "بنك الاختبار"
        employee.payment_method = "bank"
        employee.save(update_fields=("bank_account", "bank_name", "payment_method"))
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # نقل الموظف بعد الاحتساب: القسيمة تبقى على فرع النتيجة.
        employee.branch = other_branch
        employee.save(update_fields=("branch",))
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["payslips"]), 1, "قسيمة الموظف تختفي من فرع الدورة بعد نقله")
        row = resp.data["payslips"][0]["employee"]
        self.assertEqual(row["branch"], self.branch.name)
        self.assertNotIn("bank_account", row)
        self.assertTrue(row["bank_account_masked"])


class NationalIdSearchTests(HrTestBase):
    """بند 8: البحث بالرقم القومي على عمود مشفّر يعيد 0."""

    def test_search_by_national_id_finds_employee(self):
        employee = self._employee(code="E001", basic="30000")
        employee.national_id = "29801011234567"
        employee.save(update_fields=("national_id",))
        resp = self.client.get("/api/hr/employees/", {"search": "29801011234567"})
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = (
            [row["code"] for row in resp.data["results"]] if "results" in resp.data else [r["code"] for r in resp.data]
        )
        self.assertEqual(codes, ["E001"])

    def test_search_by_name_still_works(self):
        self._employee(code="E001", basic="30000")
        resp = self.client.get("/api/hr/employees/", {"search": "موظف"})
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if "results" in resp.data else resp.data
        self.assertEqual(len(rows), 1)


class BonusRunBranchLeakTests(HrTestBase):
    """بند 9: دورات مكافآت تتسرب عبر الفروع."""

    def _component(self):
        return PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-R",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("500"),
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )

    def test_branch_limited_user_does_not_see_other_branch_run(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_employee = Employee.objects.create(
            company=self.company,
            code="E900",
            full_name_ar="موظف الفرع الثاني",
            branch=other_branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("20000"),
            currency=self.company.currency,
        )
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة الفرع الثاني",
            component=self._component(),
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.FIXED,
            value=Decimal("500"),
            status=BonusRun.Status.DRAFT,
            created_by=self.user,
        )
        run.employees.set([other_employee])
        limited = _user_with_modules(self, "branch_a_hr", ("hr",), branch=self.branch)
        self.client.force_authenticate(user=limited)
        resp = self.client.get("/api/hr/bonus-runs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if "results" in resp.data else resp.data
        self.assertEqual([row["id"] for row in rows], [])

    def test_branch_limited_user_cannot_release_other_branch_run(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_employee = Employee.objects.create(
            company=self.company,
            code="E901",
            full_name_ar="موظف آخر",
            branch=other_branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("20000"),
            currency=self.company.currency,
        )
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة معتمدة",
            component=self._component(),
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.FIXED,
            value=Decimal("500"),
            status=BonusRun.Status.APPROVED,
            created_by=self.user,
        )
        run.employees.set([other_employee])
        limited = _user_with_modules(self, "branch_a_hr2", ("hr",), branch=self.branch)
        self.client.force_authenticate(user=limited)
        resp = self.client.post(f"/api/hr/bonus-runs/{run.pk}/release/", {}, format="json")
        self.assertIn(resp.status_code, (403, 404), resp.content)


class PayrollCycleFreezeTests(HrTestBase):
    """بندا 1 و2: تعديل فترة/تاريخ دورة محسوبة يدفع شهرًا مرتين."""

    def test_calculated_cycle_period_is_frozen(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.patch(
            f"/api/hr/payroll-cycles/{cycle_id}/",
            {"period_start": "2025-02-01", "period_end": "2025-02-28"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_calculated_cycle_payment_date_still_editable(self):
        """سياسة HR-10: تاريخ الصرف يُضبط حتى الترحيل؛ المجمّد هو الفترة."""
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.patch(f"/api/hr/payroll-cycles/{cycle_id}/", {"payment_date": "2025-02-05"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_overlapping_cycle_is_refused(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": "2025-01-15",
                "period_end": "2025-02-14",
                "payment_date": "2025-02-20",
                "rule_set": self.ruleset.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_draft_cycle_period_can_change(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        resp = self.client.patch(
            f"/api/hr/payroll-cycles/{cycle_id}/",
            {"period_start": "2025-01-02", "period_end": "2025-01-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class PayrollApprovalSeparationTests(HrTestBase):
    """بند 13: المحتسِب يعتمد دورة المرتبات بنفسه."""

    def test_calculator_cannot_approve_the_same_cycle(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()  # منشئ الدورة: self.user
        calculator = make_user(self.company, self.branch, "calc", "admin", self.roles)
        self.client.force_authenticate(user=calculator)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/send_to_review/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        self.assertNotEqual(cycle.status, PayrollCycle.Status.APPROVED)


class SaudiPartialMonthInsuranceTests(HrTestBase):
    """بند 11: التأمينات السعودية لشهر جزئي بنسب غلط.

    القسيمة تحسب حصة الموظف بنسب _rule_configuration_for (سعودي/وافد،
    شريحة المعاش حسب تاريخ نهاية الدورة)، بينما كتلة الشهر الجزئي كانت
    تحسب الإجماليات بنسب إعداد مجموعة القواعد الخام — نسبتان مختلفتان
    في نفس القسيمة. الاختبار يقارن الاثنين ويثبت أنهما نسبة واحدة.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR")
        create_fiscal_year(cls.company, 2026)

        cls.approver = make_user(cls.company, cls.branch, "approver_sa", "admin", cls.roles)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.ruleset = cls.company.payrollruleset_set.first()

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _sa_employee(self):
        employee = Employee.objects.create(
            company=self.company,
            code="S001",
            full_name_ar="موظف سعودي",
            branch=self.branch,
            hire_date=datetime.date(2026, 12, 16),
            basic_salary=Decimal("3000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("3000"),
            is_saudi_national=True,
            is_gosi_new_law=True,
        )
        from hr.services import assign_default_components

        assign_default_components(employee)
        return employee

    def test_partial_month_uses_the_same_rates_as_the_lines(self):
        employee = self._sa_employee()
        cycle_id = self._cycle(period=(datetime.date(2026, 12, 1), datetime.date(2026, 12, 31)), payment="2026-12-28")
        self._run_cycle_to(cycle_id, "calculated")
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        rates = _insurance_rates(cycle, employee)
        expected = _rule_configuration_for(cycle, employee)["insurance"]
        self.assertEqual(rates[0], Decimal(str(expected["employee_rate"])))
        self.assertEqual(rates[1], Decimal(str(expected["employer_rate"])))


class PayrollComponentValidationTests(HrTestBase):
    """بند 12: نوع وطريقة عنصر مرتبات متناقضان يُقبلان، وتقليد الأكواد الداخلية."""

    def _body(self, **extra):
        body = {
            "code": "ALLOW-Y",
            "name_ar": "بدل",
            "kind": "earning",
            "method": "fixed",
            "default_value": "100",
            "expense_account": get_account(self.company, "6200").pk,
            "payable_account": get_account(self.company, "2200").pk,
        }
        body.update(extra)
        return body

    def test_insurance_method_requires_deduction_kind(self):
        resp = self.client.post(
            "/api/hr/payroll-components/",
            self._body(kind="earning", method="employee_insurance"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("kind", resp.data)

    def test_employer_insurance_requires_employer_share_kind(self):
        resp = self.client.post(
            "/api/hr/payroll-components/",
            self._body(kind="deduction", method="employer_insurance"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("kind", resp.data)

    def test_reserved_code_is_refused(self):
        resp = self.client.post("/api/hr/payroll-components/", self._body(code="INS-EMP"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("code", resp.data)

    def test_normal_component_is_accepted(self):
        resp = self.client.post("/api/hr/payroll-components/", self._body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class SalaryIncreaseBranchTests(HrTestBase):
    """بند 10: قرار زيادة يستبعد موظف فرع آخر."""

    def test_company_wide_decision_applies_to_every_branch(self):
        first = self._employee(code="E001", basic="30000")
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        second = Employee.objects.create(
            company=self.company,
            code="E002",
            full_name_ar="موظف الفرع الثاني",
            branch=other_branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("20000"),
            currency=self.company.currency,
        )
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة الشركة",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            effective_year=2027,
            effective_month=1,
            created_by=self.approver,
        )
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # مدير الشركة يعمل على الشركة كلها ولو كانت ترويسة فرع نشطة.
        resp = self.client.post(
            f"/api/hr/salary-increase-decisions/{decision.pk}/apply/",
            {},
            format="json",
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        first.refresh_from_db()
        second.refresh_from_db()
        # السريان يناير 2027 مستقبلي: الأثر في السجل التاريخي لكل موظف في
        # الفرعين، والراتب الساري اليوم لم يتغيّر (مراجعة 15/12 — بند D4).
        self.assertEqual(first.basic_salary, Decimal("30000.00"))
        self.assertEqual(second.basic_salary, Decimal("20000.00"))
        self.assertEqual(salary_for_date(first, datetime.date(2027, 1, 1)), Decimal("33000.00"))
        self.assertEqual(salary_for_date(second, datetime.date(2027, 1, 1)), Decimal("22000.00"))


class HrAuditBranchLeakTests(HrTestBase):
    """بند 14: تدقيق HR يكشف رواتب وفروعًا أخرى لمستخدم محدود."""

    def test_branch_limited_user_does_not_see_company_wide_payroll_audit(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        limited = _user_with_modules(self, "auditor_a", ("audit", "hr"), branch=self.branch)
        self.client.force_authenticate(user=limited)
        resp = self.client.get("/api/audit/logs/", {"resource_type": "payroll_cycle"})
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if "results" in resp.data else resp.data
        self.assertEqual(len(rows), 0)

    def test_branch_limited_user_sees_own_branch_employee_audit(self):
        employee = self._employee(code="E001", basic="30000")
        limited = _user_with_modules(self, "auditor_b", ("audit", "hr"), branch=self.branch)
        self.client.force_authenticate(user=limited)
        resp = self.client.patch(f"/api/hr/employees/{employee.pk}/", {"phone": "01000000000"}, format="json")
        self.assertIn(resp.status_code, (200, 403), resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self.client.patch(f"/api/hr/employees/{employee.pk}/", {"phone": "01000000001"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=limited)
        resp = self.client.get("/api/audit/logs/", {"resource_type": "employee"})
        rows = resp.data["results"] if "results" in resp.data else resp.data
        self.assertTrue(rows)
