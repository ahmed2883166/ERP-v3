"""مراجعة 15/12/2026 — الدفعة 13: HR (الصلاحيات، قرار الزيادة المستقبلي،
ملف البنك، سباق اعتماد الإجازة).

كل اختبار هنا يثبت السلوك الصحيح لبند من بنود المراجعة، وكان يفشل على
main قبل الإصلاح.
"""

import datetime
import threading
import time
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase

from core.models import User
from core.clock import today as clock_today
from hr.models import (
    Department,
    Employee,
    EmployeeSalaryHistory,
    JobGrade,
    JobPosition,
    LeaveRequest,
    PayrollCycle,
    SalaryIncreaseDecision,
)
from hr.services import apply_salary_increase, approve_salary_increase
from hr.tests import HrTestBase
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from audit.models import AuditLog


def make_limited_role(company, code, pairs):
    """دور بصلاحيات محددة فقط (بلا core:branch_all)."""
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


def make_branch_user(company, branch, username, pairs):
    """مستخدم «فرعي»: دوره مسند على فرع واحد فقط (بلا صلاحية كل الفروع)."""
    role = make_limited_role(company, f"role-{username}", pairs)
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        company=company,
        branch=branch,
    )
    assign_role(user, role, company, branch)
    return user


HR_EDIT = [("hr", "view"), ("hr", "create"), ("hr", "edit"), ("hr", "post"), ("hr", "approve"), ("hr", "delete")]


class PayrollRulesCompanyWideTests(HrTestBase):
    """D1/D2: قواعد المرتبات ودوراتها مستندات شركة — لا يعدّلها مستخدم فرعي."""

    def setUp(self):
        super().setUp()
        self.sub = make_branch_user(self.company, self.branch, "sub-hr", HR_EDIT)

    def test_sub_user_cannot_update_company_payroll_rules(self):
        self.client.force_authenticate(user=self.sub)
        resp = self.client.patch(
            f"/api/hr/payroll-rule-sets/{self.ruleset.pk}/",
            {"name": "قواعد معدلة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.ruleset.refresh_from_db()
        self.assertNotEqual(self.ruleset.name, "قواعد معدلة")

    def test_sub_user_cannot_create_payroll_rules(self):
        # إصدار جديد يبدأ بعد نهاية الإصدار القائم: الطلب صالح تمامًا،
        # فلا شيء يمنعه إلا حارس الصلاحية.
        self.ruleset.effective_to = datetime.date(2026, 12, 31)
        self.ruleset.save(update_fields=["effective_to"])
        self.client.force_authenticate(user=self.sub)
        resp = self.client.post(
            "/api/hr/payroll-rule-sets/",
            {
                "country": "EG",
                "name": "قواعد موازية",
                "effective_from": "2027-01-01",
                "configuration": {},
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_sub_user_cannot_create_payroll_cycle(self):
        self.client.force_authenticate(user=self.sub)
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": "2027-01-01",
                "period_end": "2027-01-31",
                "payment_date": "2027-02-05",
                "rule_set": self.ruleset.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(PayrollCycle.objects.filter(company=self.company).exists())

    def test_sub_user_cannot_delete_payroll_cycle(self):
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            payment_date=datetime.date(2027, 2, 5),
            rule_set=self.ruleset,
            created_by=self.user,
        )
        self.client.force_authenticate(user=self.sub)
        resp = self.client.delete(f"/api/hr/payroll-cycles/{cycle.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(PayrollCycle.objects.filter(pk=cycle.pk).exists())

    def test_company_admin_still_manages_payroll_rules(self):
        resp = self.client.patch(
            f"/api/hr/payroll-rule-sets/{self.ruleset.pk}/",
            {"name": "قواعد محدثة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class HrMasterDataCompanyWideTests(HrTestBase):
    """D3: الدرجات والوظائف وإدارات الشركة بيانات هيكل شركة لا يكتبها مستخدم فرعي."""

    def setUp(self):
        super().setUp()
        self.sub = make_branch_user(self.company, self.branch, "sub-hr2", HR_EDIT)

    def test_sub_user_cannot_create_job_grade(self):
        self.client.force_authenticate(user=self.sub)
        resp = self.client.post(
            "/api/hr/job-grades/",
            {"code": "G-9", "name_ar": "درجة ٩", "min_salary": "5000", "max_salary": "9000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(JobGrade.objects.filter(company=self.company, code="G-9").exists())

    def test_sub_user_cannot_update_job_position(self):
        position = JobPosition.objects.create(company=self.company, code="P-1", name_ar="محاسب")
        self.client.force_authenticate(user=self.sub)
        resp = self.client.patch(
            f"/api/hr/job-positions/{position.pk}/",
            {"approved_headcount": 40},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        position.refresh_from_db()
        self.assertNotEqual(position.approved_headcount, 40)

    def test_sub_user_cannot_move_department_to_another_branch(self):
        from core.models import Branch

        other = Branch.objects.create(company=self.company, name="فرع آخر")
        department = Department.objects.create(company=self.company, code="D-1", name_ar="إدارة", branch=self.branch)
        self.client.force_authenticate(user=self.sub)
        resp = self.client.patch(
            f"/api/hr/departments/{department.pk}/",
            {"branch": other.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        department.refresh_from_db()
        self.assertEqual(department.branch_id, self.branch.pk)


class FutureSalaryIncreaseTests(HrTestBase):
    """D4: قرار زيادة بسريان مستقبلي لا يرفع الراتب وأجر التأمين اليوم."""

    def _decision(self, year, month):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة السنة القادمة",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            effective_year=year,
            effective_month=month,
            created_by=self.user,
        )
        approve_salary_increase(decision.pk, actor=self.approver)
        return decision

    def test_future_effective_date_keeps_current_salary_and_insurance_wage(self):
        employee = self._employee(code="E-FUT", basic="10000", insured=True, insurance_wage="10000")
        # الساعة المثبتة في HrTestBase — التاريخ الحقيقي يقع قبلها فيُحسب
        # «المستقبلي» ماضيًا ويُطبَّق فورًا.
        today = clock_today()
        future = today + datetime.timedelta(days=70)
        # شهر مراجعة التأمين = شهر السريان، حتى يُثبت أن الأجر لم يُرفع الآن.
        self.company.insurance_review_month = future.month
        self.company.insurance_wage_policy = "auto"
        self.company.save(update_fields=["insurance_review_month", "insurance_wage_policy"])
        decision = self._decision(future.year, future.month)

        apply_salary_increase(decision.pk, actor=self.user)

        employee.refresh_from_db()
        # السجل التاريخي كُتب بالسريان الصحيح...
        history = EmployeeSalaryHistory.objects.get(employee=employee)
        self.assertEqual(history.effective_date, future.replace(day=1))
        self.assertEqual(history.new_salary, Decimal("11000.00"))
        # ...وبطاقة الموظف وأجر التأمين لم يتغيّرا اليوم.
        self.assertEqual(employee.basic_salary, Decimal("10000.00"))
        self.assertEqual(employee.insurance_wage, Decimal("10000.00"))

    def test_past_effective_date_still_applies_immediately(self):
        employee = self._employee(code="E-PAST", basic="10000", insured=True, insurance_wage="10000")
        decision = self._decision(2026, 1)
        apply_salary_increase(decision.pk, actor=self.user)
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("11000.00"))


class BankFilePreviewTests(HrTestBase):
    """D11: معاينة ملف البنك لا تكشف رقم الحساب كاملًا، ولكل معاينة أثر تدقيق."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-BANK", basic="20000")
        self.employee.payment_method = "bank"
        self.employee.bank_name = "البنك الأهلي"
        self.employee.bank_account = "1234567890123456"
        self.employee.save(update_fields=["payment_method", "bank_name", "bank_account"])
        self.cycle = self._cycle()

    def test_preview_masks_account_reference_and_is_audited(self):
        cycle = self._run_cycle_to(self.cycle, "calculated")
        before = AuditLog.objects.filter(resource_type="payroll_cycle", action="export").count()
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle.pk}/bank-file/?file=json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["rows"]
        self.assertEqual(len(rows), 1)
        self.assertNotEqual(rows[0]["reference"], "1234567890123456")
        self.assertTrue(rows[0]["reference"].endswith("3456"), rows[0]["reference"])
        self.assertIn("*", rows[0]["reference"])
        self.assertEqual(
            AuditLog.objects.filter(resource_type="payroll_cycle", action="export", object_id=cycle.pk).count(),
            before + 1,
            "معاينة ملف البنك بلا سجل تدقيق",
        )


class LeaveApprovalRaceTests(TransactionTestCase):
    """D13: اعتماد إجازتين متداخلتين متزامنًا — واحدة فقط تُعتمد."""

    serialized_rollback = True

    def setUp(self):
        from hr.tests import make_company

        self.company, self.branch, self.user, self.roles = make_company()
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-RACE",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
        )
        self.first = LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 3, 1),
            end_date=datetime.date(2027, 3, 5),
            days=Decimal("5"),
        )
        self.second = LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 3, 3),
            end_date=datetime.date(2027, 3, 8),
            days=Decimal("6"),
        )

    def test_two_overlapping_approvals_concurrently(self):
        from rest_framework.test import APIClient

        from hr import views as hr_views

        original = hr_views._assert_leave_balance

        def slow(leave):
            # توسيع نافذة السباق: كلا الطلبين يمرّان فحص التداخل قبل أي حفظ.
            time.sleep(0.6)
            return original(leave)

        results = []

        def approve(leave_id):
            try:
                client = APIClient()
                client.force_authenticate(user=self.user)
                resp = client.post(f"/api/hr/leave-requests/{leave_id}/approve/", {}, format="json")
                results.append(resp.status_code)
            finally:
                connection.close()

        with mock.patch.object(hr_views, "_assert_leave_balance", side_effect=slow):
            threads = [threading.Thread(target=approve, args=(leave.pk,)) for leave in (self.first, self.second)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        approved = LeaveRequest.objects.filter(status=LeaveRequest.Status.APPROVED).count()
        self.assertEqual(approved, 1, f"اعتُمدت {approved} إجازتين متداخلتين — سباق بلا قفل. الردود: {results}")
