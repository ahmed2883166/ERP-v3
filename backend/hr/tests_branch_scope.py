"""نطاق الفرع في الموارد البشرية (ملاحظة ٨).

الشركة معزولة في كل واجهات HR، لكن سجلات الموظف التابعة (عقود، رواتب،
حضور، إجازات، سلف، مكافآت، جزاءات، نهاية خدمة، أسرة/تأمين/مزايا،
مهمات) كانت تُصفّى بـ employee__company وحده. فمستخدم HR مقيّد بفرع
يقرأ سجلات موظفي فروع أخرى، ويكتب عليها. هنا: فرعه فقط، و«كل الفروع»
(X-Branch: all) تبقى لمدير الشركة/حامل branch:all.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from core.models import Branch, Currency
from core.services import create_fiscal_year
from hr.models import (
    AttendanceRecord,
    BonusLine,
    Department,
    Employee,
    EmployeeBenefit,
    EmployeeBonus,
    EmployeeComponent,
    EmployeeContract,
    EmployeeDisciplinary,
    EmployeeFamilyMember,
    EmployeeInsuranceEvent,
    EmployeeLoan,
    EmployeeSalaryHistory,
    EndOfServiceSettlement,
    PayrollLiabilitySettlement,
    LeaveRequest,
    PayrollComponent,
    RecruitmentCandidate,
    RecruitmentOffer,
    RecruitmentRequest,
)
from hr.services import assign_default_components
from hr.tests import make_company, make_user
from permissions.models import Permission, RolePermission
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_employee(company, branch, code):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=f"موظف {code}",
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal("10000"),
        currency=company.currency,
    )
    assign_default_components(employee)
    return employee


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class HrBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        create_fiscal_year(self.company, 2027)
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.hr = make_user(self.company, self.branch, "hr_branch_scope", "hr", self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.emp = make_employee(self.company, self.branch, "E001")
        self.other_emp = make_employee(self.company, self.other_branch, "E002")
        self.currency, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        self.records = self._seed_records()

    # --- تجهيز سجلات في الفرعين -------------------------------------------

    def _seed_records(self):
        day = datetime.date(2027, 1, 15)
        # بند غير قانوني: البنود المحسوبة بقواعد (ضريبة/تأمينات) صار إسنادها
        # اليدوي مرفوضًا، وهذا الاختبار يقيس **نطاق الفرع** لا قواعد البند.
        component = (
            PayrollComponent.objects.filter(company=self.company)
            .exclude(
                method__in=(
                    PayrollComponent.Method.EMPLOYEE_INSURANCE,
                    PayrollComponent.Method.EMPLOYER_INSURANCE,
                    PayrollComponent.Method.PROGRESSIVE_TAX,
                )
            )
            .first()
        )
        records = {}

        def add(path, model, own, other):
            records[path] = (model, own, other)

        add(
            "employee-contracts",
            EmployeeContract,
            EmployeeContract.objects.create(
                employee=self.emp,
                contract_type="permanent",
                start_date=datetime.date(2026, 1, 1),
                end_date=datetime.date(2026, 12, 31),
                salary=Decimal("10000"),
            ),
            EmployeeContract.objects.create(
                employee=self.other_emp,
                contract_type="permanent",
                start_date=datetime.date(2026, 1, 1),
                end_date=datetime.date(2026, 12, 31),
                salary=Decimal("12000"),
            ),
        )
        add(
            "salary-history",
            EmployeeSalaryHistory,
            EmployeeSalaryHistory.objects.create(
                employee=self.emp,
                effective_date=day,
                previous_salary=Decimal("9000"),
                new_salary=Decimal("10000"),
            ),
            EmployeeSalaryHistory.objects.create(
                employee=self.other_emp,
                effective_date=day,
                previous_salary=Decimal("11000"),
                new_salary=Decimal("12000"),
            ),
        )
        add(
            "employee-components",
            EmployeeComponent,
            EmployeeComponent.objects.filter(employee=self.emp).first(),
            EmployeeComponent.objects.filter(employee=self.other_emp).first(),
        )
        add(
            "attendance",
            AttendanceRecord,
            AttendanceRecord.objects.create(
                employee=self.emp, work_date=day, status="present", worked_hours=Decimal("8")
            ),
            AttendanceRecord.objects.create(
                employee=self.other_emp, work_date=day, status="present", worked_hours=Decimal("8")
            ),
        )
        add(
            "leave-requests",
            LeaveRequest,
            LeaveRequest.objects.create(
                employee=self.emp,
                kind="annual",
                start_date=day,
                end_date=day + datetime.timedelta(days=1),
                days=Decimal("2"),
            ),
            LeaveRequest.objects.create(
                employee=self.other_emp,
                kind="annual",
                start_date=day,
                end_date=day + datetime.timedelta(days=1),
                days=Decimal("2"),
            ),
        )
        add(
            "employee-loans",
            EmployeeLoan,
            EmployeeLoan.objects.create(
                employee=self.emp,
                company=self.company,
                reference="L-1",
                issue_date=day,
                principal=Decimal("1200"),
                installment_count=12,
                installment_amount=Decimal("100"),
                outstanding_balance=Decimal("0"),
            ),
            EmployeeLoan.objects.create(
                employee=self.other_emp,
                company=self.company,
                reference="L-2",
                issue_date=day,
                principal=Decimal("2400"),
                installment_count=12,
                installment_amount=Decimal("200"),
                outstanding_balance=Decimal("0"),
            ),
        )
        add(
            "employee-bonuses",
            EmployeeBonus,
            EmployeeBonus.objects.create(employee=self.emp, amount=Decimal("100"), bonus_date=day, reason="أداء"),
            EmployeeBonus.objects.create(employee=self.other_emp, amount=Decimal("200"), bonus_date=day, reason="أداء"),
        )
        add(
            "employee-disciplinary",
            EmployeeDisciplinary,
            EmployeeDisciplinary.objects.create(
                employee=self.emp, action="warning", action_date=day, description="تأخير"
            ),
            EmployeeDisciplinary.objects.create(
                employee=self.other_emp, action="warning", action_date=day, description="تأخير"
            ),
        )
        add(
            "employee-family-members",
            EmployeeFamilyMember,
            EmployeeFamilyMember.objects.create(employee=self.emp, full_name="ابن أول", relationship="son"),
            EmployeeFamilyMember.objects.create(employee=self.other_emp, full_name="ابن ثانٍ", relationship="son"),
        )
        add(
            "employee-insurance-events",
            EmployeeInsuranceEvent,
            EmployeeInsuranceEvent.objects.create(
                employee=self.emp, action="enroll", event_date=day, insurance_wage_snapshot=Decimal("10000")
            ),
            EmployeeInsuranceEvent.objects.create(
                employee=self.other_emp, action="enroll", event_date=day, insurance_wage_snapshot=Decimal("12000")
            ),
        )
        add(
            "employee-benefits",
            EmployeeBenefit,
            EmployeeBenefit.objects.create(
                employee=self.emp, benefit_type="medical", monthly_cost=Decimal("100"), employee_share=Decimal("20")
            ),
            EmployeeBenefit.objects.create(
                employee=self.other_emp,
                benefit_type="medical",
                monthly_cost=Decimal("300"),
                employee_share=Decimal("60"),
            ),
        )
        # نهاية الخدمة تُنشأ بالخدمة (حقول محسوبة) — بالواجهة كمدير للفرعين.
        self.eos_own = self._eos(self.emp, None)
        self.eos_other = self._eos(self.other_emp, self.other_branch)
        add("eos-settlements", EndOfServiceSettlement, self.eos_own, self.eos_other)
        self.component = component
        return records

    def _eos(self, employee, branch):
        headers = {"HTTP_X_BRANCH": str(branch.pk)} if branch is not None else {}
        resp = self.admin_client.post(
            "/api/hr/eos-settlements/",
            {"employee": employee.pk, "termination_date": "2027-01-31", "reason": "resignation"},
            format="json",
            **headers,
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return EndOfServiceSettlement.objects.get(pk=resp.data["id"])

    # --- القراءة -----------------------------------------------------------

    def test_lists_show_only_user_branch_records(self):
        for path, (_model, own, _other) in self.records.items():
            with self.subTest(path=path):
                resp = self.client.get(f"/api/hr/{path}/")
                self.assertEqual(resp.status_code, 200, resp.content)
                ids = {row["id"] for row in resp.data["results"]}
                self.assertIn(own.pk, ids)
                self.assertNotIn(_other.pk, ids)

    def test_detail_of_other_branch_record_is_not_found(self):
        for path, (_model, _own, other) in self.records.items():
            with self.subTest(path=path):
                resp = self.client.get(f"/api/hr/{path}/{other.pk}/")
                self.assertEqual(resp.status_code, 404, resp.content)

    def test_company_level_user_sees_all_branches(self):
        for path, (_model, own, other) in self.records.items():
            with self.subTest(path=path):
                resp = self.admin_client.get(f"/api/hr/{path}/", HTTP_X_BRANCH="all")
                self.assertEqual(resp.status_code, 200, resp.content)
                ids = {row["id"] for row in resp.data["results"]}
                self.assertEqual(ids, {own.pk, other.pk})

    # --- الكتابة -----------------------------------------------------------

    def _create_bodies(self, employee):
        return {
            "employee-contracts": {
                "employee": employee.pk,
                "contract_type": "permanent",
                "start_date": "2026-02-01",
                "end_date": "2026-12-31",
                "salary": "10000",
            },
            "employee-components": {
                "employee": employee.pk,
                "component": self.component.pk,
                "effective_from": "2026-02-01",
            },
            "attendance": {
                "employee": employee.pk,
                "work_date": "2026-02-02",
                "status": "present",
                "worked_hours": "8",
            },
            "leave-requests": {
                "employee": employee.pk,
                "kind": "annual",
                "start_date": "2026-02-03",
                "end_date": "2026-02-04",
                "days": 2,
                "reason": "إجازة",
            },
            "employee-loans": {
                "employee": employee.pk,
                "reference": "L-9",
                "issue_date": "2026-02-01",
                "principal": "1200",
                "installment_count": 12,
                "installment_amount": "100",
            },
            "employee-bonuses": {
                "employee": employee.pk,
                "bonus_date": "2026-02-01",
                "amount": "100",
                "reason": "أداء",
            },
            "employee-disciplinary": {
                "employee": employee.pk,
                "action_date": "2026-02-01",
                "action": "warning",
                "description": "تأخير",
            },
            "employee-family-members": {
                "employee": employee.pk,
                "full_name": "ابن",
                "relationship": "son",
                "birth_date": "2015-05-01",
                "is_dependent": True,
            },
            "employee-insurance-events": {
                "employee": employee.pk,
                "action": "wage_change",
                "event_date": "2026-02-01",
                "insurance_wage_snapshot": "11000",
            },
            "employee-benefits": {
                "employee": employee.pk,
                "benefit_type": "medical",
                "provider": "شركة تأمين",
                "monthly_cost": "100",
                "employee_share": "20",
            },
            "eos-settlements": {
                "employee": employee.pk,
                "termination_date": "2026-12-31",
                "reason": "resignation",
            },
        }

    def test_cannot_create_record_for_other_branch_employee(self):
        for path, body in self._create_bodies(self.other_emp).items():
            with self.subTest(path=path):
                resp = self.client.post(f"/api/hr/{path}/", body, format="json")
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("employee", resp.data)

    def test_company_level_user_creates_in_any_branch(self):
        bodies = self._create_bodies(self.other_emp)
        # حارس M-054 يرفض عقدًا متداخلًا براتب مختلف قبل فحص الفرع،
        # فنوحّد الراتب مع عقد setUp عشان الاختبار يقيس الفرع وحده.
        bodies["employee-contracts"]["salary"] = "12000"
        # تسوية نهاية الخدمة أُنشئت أصلًا في setUp كمدير بترويسة الفرع الثاني
        # (تسوية واحدة لكل موظف)، فإعادة إنشائها تُرفض لتكرارها لا للفرع.
        bodies.pop("eos-settlements")
        for path, body in bodies.items():
            with self.subTest(path=path):
                resp = self.admin_client.post(
                    f"/api/hr/{path}/",
                    body,
                    format="json",
                    HTTP_X_BRANCH=str(self.other_branch.pk),
                )
                self.assertIn(resp.status_code, (200, 201), resp.content)

    def test_cannot_move_record_to_other_branch_employee(self):
        own_contract = self.records["employee-contracts"][1]
        resp = self.client.patch(
            f"/api/hr/employee-contracts/{own_contract.pk}/",
            {"employee": self.other_emp.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("employee", resp.data)
        own_contract.refresh_from_db()
        self.assertEqual(own_contract.employee_id, self.emp.pk)

        own_attendance = self.records["attendance"][1]
        resp = self.client.patch(
            f"/api/hr/attendance/{own_attendance.pk}/",
            {"employee": self.other_emp.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        own_attendance.refresh_from_db()
        self.assertEqual(own_attendance.employee_id, self.emp.pk)

    # --- الموظف نفسه -------------------------------------------------------

    def _employee_body(self, branch):
        return {
            "code": "E900",
            "full_name_ar": "موظف جديد",
            "branch": branch.pk,
            "hire_date": "2026-02-01",
            "basic_salary": "10000",
            "currency": self.company.currency.pk,
        }

    def test_branch_user_cannot_create_or_move_employee_outside_branch(self):
        resp = self.client.post("/api/hr/employees/", self._employee_body(self.other_branch), format="json")
        self.assertIn(resp.status_code, (400, 403), resp.content)
        self.assertFalse(Employee.objects.filter(code="E900").exists())

        resp = self.client.patch(
            f"/api/hr/employees/{self.emp.pk}/",
            {"branch": self.other_branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.emp.refresh_from_db()
        self.assertEqual(self.emp.branch_id, self.branch.pk)

    def test_company_level_user_creates_employee_in_any_branch(self):
        resp = self.admin_client.post(
            "/api/hr/employees/",
            self._employee_body(self.other_branch),
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Employee.objects.get(code="E900").branch_id, self.other_branch.pk)

    # --- مسارات الصرف والترحيل (مالية) ------------------------------------

    def _treasury(self, branch, name):
        account = TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=timezone.localdate(),
            description=f"تمويل {name}",
            branch=branch,
        )
        return account

    def test_loan_disbursement_refused_from_other_branch_treasury(self):
        own_cash = self._treasury(self.branch, "صندوق الفرع الأول")
        other_cash = self._treasury(self.other_branch, "صندوق الفرع الثاني")
        loan = self.records["employee-loans"][1]
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/",
            {"treasury_account": other_cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction)
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/",
            {"treasury_account": own_cash.pk, "disbursement_date": str(loan.issue_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_cannot_disburse_other_branch_loan(self):
        own_cash = self._treasury(self.branch, "صندوق الفرع الأول")
        other_loan = self.records["employee-loans"][2]
        resp = self.client.post(
            f"/api/hr/employee-loans/{other_loan.pk}/disburse/",
            {"treasury_account": own_cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_eos_payment_refused_from_other_branch_treasury(self):
        own_cash = self._treasury(self.branch, "صندوق الفرع الأول")
        other_cash = self._treasury(self.other_branch, "صندوق الفرع الثاني")
        resp = self.client.post(f"/api/hr/eos-settlements/{self.eos_own.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/hr/eos-settlements/{self.eos_own.pk}/pay/",
            {"treasury_account": other_cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.eos_own.refresh_from_db()
        self.assertEqual(self.eos_own.status, EndOfServiceSettlement.Status.POSTED)
        resp = self.client.post(
            f"/api/hr/eos-settlements/{self.eos_own.pk}/pay/",
            {"treasury_account": own_cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_cannot_post_other_branch_eos_settlement(self):
        resp = self.client.post(f"/api/hr/eos-settlements/{self.eos_other.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.eos_other.refresh_from_db()
        self.assertEqual(self.eos_other.status, EndOfServiceSettlement.Status.DRAFT)

    # --- الحماية من الانحدار ----------------------------------------------

    def test_hr_employee_record_viewsets_carry_branch_mixin(self):
        from core.permissions import BranchScopedMixin
        from hr import views

        for name in (
            "EmployeeViewSet",
            "EmployeeContractViewSet",
            "EmployeeSalaryHistoryViewSet",
            "EmployeeComponentViewSet",
            "AttendanceViewSet",
            "LeaveRequestViewSet",
            "EmployeeLoanViewSet",
            "EmployeeBonusViewSet",
            "EmployeeDisciplinaryViewSet",
            "EndOfServiceSettlementViewSet",
            "EmployeeFamilyMemberViewSet",
            "EmployeeInsuranceEventViewSet",
            "EmployeeBenefitViewSet",
            "BusinessTripViewSet",
        ):
            viewset = getattr(views, name)
            self.assertTrue(issubclass(viewset, BranchScopedMixin), name)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayrollLiabilitySettlementBranchScopeTests(TestCase):
    """تسوية التزام المرتبات: فرعها فرع حساب الخزينة الذي خرج منه المبلغ."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        create_fiscal_year(self.company, 2027)
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.hr = make_user(self.company, self.branch, "hr_liability_scope", "hr", self.roles)
        # دور المحاسب الافتراضي بلا عكس في الموارد البشرية — يُمنح له أدناه.
        self.accountant = make_user(self.company, self.branch, "acc_liability_scope", "accountant", self.roles)
        # دور المحاسب الافتراضي لم يعد يمنح صلاحيات الموارد البشرية التشغيلية
        # (تقليم 0013) — تُمنح هنا مرة واحدة لإعداد الملف، حتى يُختبر عزل الفرع
        # لا غياب الصلاحية.
        for permission in Permission.objects.filter(
            module__code="hr", action__in=["create", "edit", "post", "reverse", "approve"]
        ):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.accountant_client = APIClient()
        self.accountant_client.force_authenticate(user=self.accountant)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.own_cash = self._treasury(self.branch, "صندوق الفرع الأول")
        self.other_cash = self._treasury(self.other_branch, "صندوق الفرع الثاني")
        self.own_settlement = self._settlement(self.own_cash)
        self.other_settlement = self._settlement(self.other_cash)

    def _treasury(self, branch, name):
        account = TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=timezone.localdate(),
            description=f"تمويل {name}",
            branch=branch,
        )
        return account

    def _liability_credit(self, branch, amount):
        post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 5),
            description=f"ترحيل مرتبات فرع {branch.name}",
            lines=[
                {"account": get_account(self.company, "2200"), "debit": Decimal("0"), "credit": amount},
                {"account": get_account(self.company, "6000"), "debit": amount, "credit": Decimal("0")},
            ],
            branch=branch,
        )

    def _settlement(self, treasury):
        return PayrollLiabilitySettlement.objects.create(
            company=self.company,
            treasury_account=treasury,
            amount=Decimal("100"),
            settlement_date=datetime.date(2027, 1, 15),
            description="تسوية اختبار",
        )

    def test_list_and_detail_scoped_to_treasury_branch(self):
        resp = self.client.get("/api/hr/payroll-liability-settlements/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.own_settlement.pk})
        resp = self.client.get(f"/api/hr/payroll-liability-settlements/{self.other_settlement.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_cannot_reverse_other_branch_settlement(self):
        resp = self.accountant_client.post(
            f"/api/hr/payroll-liability-settlements/{self.other_settlement.pk}/reverse/", {}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.other_settlement.refresh_from_db()
        self.assertEqual(self.other_settlement.status, PayrollLiabilitySettlement.Status.POSTED)

    def test_cannot_settle_from_other_branch_treasury(self):
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.other_cash.pk,
                "amount": "100",
                "settlement_date": "2027-01-20",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        self.assertFalse(
            PayrollLiabilitySettlement.objects.filter(
                treasury_account=self.other_cash, settlement_date=datetime.date(2027, 1, 20)
            ).exists()
        )

    def test_branch_user_settles_from_own_treasury(self):
        self._liability_credit(self.branch, Decimal("1000"))
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.own_cash.pk,
                "amount": "100",
                "settlement_date": "2027-01-20",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_available_balance_is_branch_scoped(self):
        self._liability_credit(self.branch, Decimal("1000"))
        self._liability_credit(self.other_branch, Decimal("600"))
        resp = self.client.get("/api/hr/payroll-liability-settlements/available-balance/")
        self.assertEqual(resp.status_code, 200, resp.content)
        # تسويتا setUp صفوف فقط بلا قيد (أُنشئتا للنطاق لا للمال)، فالرصيد هو الائتمان وحده.
        self.assertEqual(Decimal(resp.data["available_balance"]), Decimal("1000.00"))
        resp = self.admin_client.get("/api/hr/payroll-liability-settlements/available-balance/", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["available_balance"]), Decimal("1600.00"))

    def test_company_level_user_sees_every_branch(self):
        resp = self.admin_client.get("/api/hr/payroll-liability-settlements/", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.own_settlement.pk, self.other_settlement.pk})

    def test_reversal_entry_keeps_the_settlement_branch(self):
        """عكس بلا فرع نشط في الطلب لا يترك قيد العكس بلا فرع.

        الترحيل الأصلي يحمل فرع المستخدم، وقيد العكس كان يحمل فلتر النطاق
        (None للمدير) فيُرحَّل بلا فرع — فيُحمَّل الفرع بالصرف ولا يُردّ عليه.
        """
        self._liability_credit(self.branch, Decimal("1000"))
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.own_cash.pk,
                "amount": "100",
                "settlement_date": "2027-01-20",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = PayrollLiabilitySettlement.objects.get(pk=resp.data["id"])

        resp = self.admin_client.post(
            f"/api/hr/payroll-liability-settlements/{settlement.pk}/reverse/", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        settlement.refresh_from_db()
        reversal = settlement.reversal_transaction.journal_entry
        self.assertEqual(set(reversal.lines.values_list("branch_id", flat=True)), {self.branch.pk})


class BonusRunBranchScopeTests(TestCase):
    """تشغيل المكافآت: دورة فرع واحد لا تعتمد دورة تشمل فروعًا أخرى.

    السطور هي باب دخول المكافأة إلى دورة المرتبات، فالتقييد على
    الاعتماد (حيث تُولَّد السطور) لا على العرض وحده.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.hr = make_user(cls.company, cls.branch, "hr_bonus_scope", "hr", cls.roles)
        cls.approver = make_user(cls.company, cls.branch, "bonus_approver", "admin", cls.roles)
        cls.emp = make_employee(cls.company, cls.branch, "E001")
        cls.other_emp = make_employee(cls.company, cls.other_branch, "E002")
        cls.component = PayrollComponent.objects.create(
            company=cls.company,
            code="BONUS",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)

    def _run_body(self, **extra):
        body = {
            "title": "دورة مكافآت",
            "component": self.component.pk,
            "scope": "list",
            "employees": [],
            "calculation": "fixed",
            "value": "100",
        }
        body.update(extra)
        return body

    def test_branch_user_cannot_create_company_wide_run(self):
        resp = self.client.post("/api/hr/bonus-runs/", self._run_body(scope="all"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("scope", resp.data)

    def test_branch_user_cannot_create_run_with_other_branch_employee(self):
        resp = self.client.post("/api/hr/bonus-runs/", self._run_body(employees=[self.other_emp.pk]), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("employees", resp.data)
        resp = self.client.post("/api/hr/bonus-runs/", self._run_body(employees=[self.emp.pk]), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_user_cannot_approve_company_wide_run(self):
        resp = self.admin_client.post(
            "/api/hr/bonus-runs/", self._run_body(scope="all"), format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        # دورة الشركة لم تعد ظاهرة لمستخدم الفرع (قائمة مثل قرار الزيادة): 404.
        self.assertIn(resp.status_code, (403, 404), resp.content)
        self.assertFalse(BonusLine.objects.filter(run_id=run_id).exists())

    def test_company_level_approval_generates_lines_for_every_branch(self):
        resp = self.admin_client.post(
            "/api/hr/bonus-runs/", self._run_body(scope="all"), format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        resp = self.approver_client.post(
            f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        lines = BonusLine.objects.filter(run_id=run_id)
        self.assertEqual(
            set(lines.values_list("employee__branch_id", flat=True)), {self.branch.pk, self.other_branch.pk}
        )


class SalaryIncreaseBranchScopeTests(TestCase):
    """قرار زيادة جماعي: نفس معاملة دورة المكافآت (مستند شركة، سطور فرع)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.hr = make_user(cls.company, cls.branch, "hr_raise_scope", "hr", cls.roles)
        cls.approver = make_user(cls.company, cls.branch, "raise_approver", "admin", cls.roles)
        cls.emp = make_employee(cls.company, cls.branch, "E001")
        cls.other_emp = make_employee(cls.company, cls.other_branch, "E002")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)

    def _body(self, **extra):
        body = {
            "title": "زيادة سنوية",
            "increase_type": "percent",
            "value": "10",
            "scope": "list",
            "employees": [],
            "effective_year": 2027,
            "effective_month": 1,
        }
        body.update(extra)
        return body

    def test_branch_user_cannot_create_company_wide_decision(self):
        resp = self.client.post("/api/hr/salary-increase-decisions/", self._body(scope="all"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("scope", resp.data)

    def test_branch_user_cannot_include_other_branch_employee(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/", self._body(employees=[self.other_emp.pk]), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("employees", resp.data)
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/", self._body(employees=[self.emp.pk]), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_user_cannot_scope_to_company_level_department(self):
        company_department = Department.objects.create(company=self.company, code="D0", name_ar="إدارة مركزية")
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="department", department=company_department.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("department", resp.data)
        own_department = Department.objects.create(
            company=self.company, branch=self.branch, code="D1", name_ar="إدارة الفرع"
        )
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="department", department=own_department.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_user_cannot_move_decision_to_other_branch(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/", self._body(employees=[self.emp.pk]), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision_id = resp.data["id"]
        other_department = Department.objects.create(
            company=self.company, branch=self.other_branch, code="D2", name_ar="إدارة الفرع الثاني"
        )
        resp = self.client.patch(
            f"/api/hr/salary-increase-decisions/{decision_id}/", {"department": other_department.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("department", resp.data)
        resp = self.client.patch(f"/api/hr/salary-increase-decisions/{decision_id}/", {"scope": "all"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("scope", resp.data)

    def test_branch_user_cannot_approve_or_apply_company_wide_decision(self):
        resp = self.admin_client.post(
            "/api/hr/salary-increase-decisions/", self._body(scope="all"), format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.approver_client.post(
            f"/api/hr/salary-increase-decisions/{decision_id}/approve/", {}, format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # قرار معتمد على الشركة كلها لا يطبّقه مستخدم فرع.
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(EmployeeSalaryHistory.objects.filter(employee=self.other_emp).exists())

    def test_branch_user_applies_own_branch_decision(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/", self._body(employees=[self.emp.pk]), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision_id = resp.data["id"]
        resp = self.approver_client.post(f"/api/hr/salary-increase-decisions/{decision_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(EmployeeSalaryHistory.objects.filter(employee=self.emp).exists())
        self.assertFalse(EmployeeSalaryHistory.objects.filter(employee=self.other_emp).exists())

    def test_branch_user_reads_only_decisions_of_own_branch(self):
        """القائمة والسجل: قرار فرع آخر أو قرار شركة كامل لا يُقرأ من فرع."""
        own = self.client.post("/api/hr/salary-increase-decisions/", self._body(employees=[self.emp.pk]), format="json")
        self.assertEqual(own.status_code, 201, own.content)
        other = self.admin_client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(employees=[self.other_emp.pk]),
            format="json",
            HTTP_X_BRANCH=str(self.other_branch.pk),
        )
        self.assertEqual(other.status_code, 201, other.content)
        company_wide = self.admin_client.post(
            "/api/hr/salary-increase-decisions/", self._body(scope="all"), format="json", HTTP_X_BRANCH="all"
        )
        self.assertEqual(company_wide.status_code, 201, company_wide.content)

        resp = self.client.get("/api/hr/salary-increase-decisions/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(own.data["id"], ids)
        self.assertNotIn(other.data["id"], ids)
        self.assertNotIn(company_wide.data["id"], ids)

        resp = self.client.get(f"/api/hr/salary-increase-decisions/{other.data['id']}/")
        self.assertEqual(resp.status_code, 404, resp.content)

        resp = self.admin_client.get("/api/hr/salary-increase-decisions/", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertTrue({own.data["id"], other.data["id"], company_wide.data["id"]} <= ids)

    def test_mixed_decisions_require_company_wide_access(self):
        from hr.models import SalaryIncreaseDecision, SalaryIncreaseLine

        decisions = []
        for label in ("mixed targets", "foreign exclusion", "foreign applied line", "company-wide applied"):
            decision = SalaryIncreaseDecision.objects.create(
                company=self.company,
                title=label,
                increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
                value=10,
                scope=SalaryIncreaseDecision.Scope.ALL if label == "company-wide applied" else "list",
                effective_year=2027,
                effective_month=1,
            )
            if label != "company-wide applied":
                decision.employees.add(self.emp)
            if label == "mixed targets":
                decision.employees.add(self.other_emp)
            elif label == "foreign exclusion":
                decision.excluded_employees.add(self.other_emp)
            else:
                employees = (self.emp, self.other_emp) if label == "company-wide applied" else (self.other_emp,)
                for employee in employees:
                    SalaryIncreaseLine.objects.create(
                        decision=decision, employee=employee, previous_salary=10000, new_salary=11000
                    )
            decisions.append(decision)

        path = "/api/hr/salary-increase-decisions/"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.content)
        decisions_listed = {row["id"] for row in response.data["results"]}
        for decision in decisions:
            with self.subTest(decision=decision.title):
                self.assertNotIn(decision.pk, decisions_listed)
                self.assertEqual(self.client.get(f"{path}{decision.pk}/").status_code, 404)
                response = self.admin_client.get(f"{path}{decision.pk}/", HTTP_X_BRANCH="all")
                self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.data["lines"]), 2)


class BranchAllWriteTests(TestCase):
    """ترويسة الفرع تُضيّق الرؤية لا السلطة: صاحب branch:all يكتب في أي فرع."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.other_emp = make_employee(cls.company, cls.other_branch, "E002")

    def setUp(self):
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_branch_all_user_writes_with_header(self):
        resp = self.admin_client.post(
            "/api/hr/attendance/",
            {"employee": self.other_emp.pk, "work_date": "2026-12-02", "status": "present", "worked_hours": "8"},
            format="json",
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class RecruitmentBranchScopeTests(TestCase):
    """التوظيف: فرع الطلب من إدارته، والمرشح والمقابلة يتبعان الطلب،
    والعرض لا يُصدر ولا يُحسم على فرع آخر."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.hr = make_user(cls.company, cls.branch, "hr_recruit_scope", "hr", cls.roles)
        cls.own_department = Department.objects.create(
            company=cls.company, branch=cls.branch, code="RD1", name_ar="إدارة فرعي"
        )
        cls.other_department = Department.objects.create(
            company=cls.company, branch=cls.other_branch, code="RD2", name_ar="إدارة الفرع الثاني"
        )
        cls.own_request = RecruitmentRequest.objects.create(
            company=cls.company, title="محاسب", department=cls.own_department
        )
        cls.other_request = RecruitmentRequest.objects.create(
            company=cls.company, title="أمين مخزن", department=cls.other_department
        )
        cls.company_request = RecruitmentRequest.objects.create(company=cls.company, title="مدير مالي")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)

    def test_branch_user_sees_own_and_company_level_requests_only(self):
        resp = self.client.get("/api/hr/recruitment-requests/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(self.own_request.pk, ids)
        self.assertIn(self.company_request.pk, ids)
        self.assertNotIn(self.other_request.pk, ids)
        resp = self.client.get(f"/api/hr/recruitment-requests/{self.other_request.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_branch_user_creates_request_inside_own_branch_only(self):
        resp = self.client.post("/api/hr/recruitment-requests/", {"title": "بلا إدارة"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/hr/recruitment-requests/",
            {"title": "طلب فرع آخر", "department": self.other_department.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/hr/recruitment-requests/",
            {"title": "طلب فرعي", "department": self.own_department.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_user_cannot_approve_other_branch_or_company_request(self):
        resp = self.client.post(f"/api/hr/recruitment-requests/{self.other_request.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(f"/api/hr/recruitment-requests/{self.company_request.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.company_request.refresh_from_db()
        self.assertEqual(self.company_request.status, RecruitmentRequest.Status.DRAFT)
        resp = self.client.post(f"/api/hr/recruitment-requests/{self.own_request.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_user_cannot_add_candidate_to_other_branch_request(self):
        resp = self.client.post(
            "/api/hr/recruitment-candidates/",
            {"request": self.other_request.pk, "full_name": "مرشح فرع آخر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/hr/recruitment-candidates/",
            {"request": self.company_request.pk, "full_name": "مرشح مستند شركة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/hr/recruitment-candidates/",
            {"request": self.own_request.pk, "full_name": "مرشح فرعي"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_branch_user_cannot_offer_another_branch(self):
        candidate = RecruitmentCandidate.objects.create(
            request=self.own_request, full_name="مرشح", status=RecruitmentCandidate.Status.INTERVIEW
        )
        body = {"salary": "8000", "start_date": "2027-01-01"}
        resp = self.client.post(
            f"/api/hr/recruitment-candidates/{candidate.pk}/create-offer/",
            {**body, "branch": self.other_branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(RecruitmentOffer.objects.filter(candidate=candidate).exists())
        resp = self.client.post(
            f"/api/hr/recruitment-candidates/{candidate.pk}/create-offer/",
            {**body, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(RecruitmentOffer.objects.filter(candidate=candidate, branch=self.branch).exists())
