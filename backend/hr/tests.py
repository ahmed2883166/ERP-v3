"""اختبارات الموارد البشرية: الموظفون، الحضور، الإجازات، دورات المرتبات،
التسويات، السلف، الصلاحيات، مجموعات القواعد."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import (
    Employee,
    EmployeeComponent,
    EmployeeLoan,
    PayrollCycle,
    PayrollRuleSet,
)
from hr.services import assign_default_components, salary_for_date, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


def link_leave_provision_accounts(company, liability="2120", expense="6200"):
    """ربط حسابي مخصص الإجازات للاختبارات — الإنتاج يربطهما من الشاشة.

    البرنامج لا يُنشئ الحسابين ولا يفترض كودهما؛ تستات المخصص تربطهما
    بحسابين قائمين في الدليل الافتراضي حتى تبقى اختباراتها عن منطق
    المخصص نفسه لا عن الربط.
    """
    from accounting.models import AccountingSettings

    settings_row, _ = AccountingSettings.objects.get_or_create(company=company)
    settings_row.leave_provision_account = get_account(company, liability)
    settings_row.leave_provision_expense_account = get_account(company, expense)
    settings_row.save(update_fields=["leave_provision_account", "leave_provision_expense_account"])
    return settings_row


def make_company(country="EG", currency="EGP", username="admin"):
    company = create_company_with_setup(
        name=unique_company_name(),
        currency_code=currency,
        country=country,
    )
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=username,
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_user(company, branch, username, role_name, roles):
    user = User.objects.create_user(
        username=username,
        password="<redacted>",
        role=User.Role.HR,
        company=company,
        branch=branch,
    )
    assign_role(user, roles[role_name], company, branch)
    return user


# ساعة الاختبارات: اليوم الحقيقي أو نهاية 2027 — أيهما أبعد.
# تواريخ بيانات HR المثبتة كلها 2027، وحارس «لا مستند مالي بتاريخ لم يأت
# بعد» يرفض أي حركة خزينة/سند في المستقبل، فالساعة الحقيقية اليوم تجعل
# بيانات التستات نفسها مستقبلية. الربط بـmax يعني: لا تعود للخلف أبدًا
# (فلا تنفجر القنبلة بعد 2027 كما كانت قبل 2027)، وتتبع اليوم بعده.
# ساعة HR ثابتة لا تتحرك مع الوقت. الربط بـmax(اليوم، …) كان يجعل كل
# تاريخ «مستقبلي» مكتوب بإيد يصبح ماضيًا بعد سنتين فتنقلب تستات الزيادات.
HR_TEST_TODAY = datetime.date(2027, 12, 31)


def future_month_start(months=1):
    """أول شهر بعد HR_TEST_TODAY بـ`months` — مشتق من الثابت، لا مكتوب بإيد."""
    year = HR_TEST_TODAY.year + (HR_TEST_TODAY.month - 1 + months) // 12
    month = (HR_TEST_TODAY.month - 1 + months) % 12 + 1
    return datetime.date(year, month, 1)


def future_month_end(months=1):
    """آخر يوم في الشهر المشتق من HR_TEST_TODAY."""
    start = future_month_start(months)
    year = start.year + (start.month == 12)
    month = start.month % 12 + 1
    return datetime.date(year, month, 1) - datetime.timedelta(days=1)


# التواريخ المستقبلية المستخدمة في تستات HR — كلها مشتقة من الثابت.
FUTURE_START = future_month_start(1)  # 2028-01-01
FUTURE_END = future_month_end(1)  # 2028-01-31
FUTURE_START_2 = future_month_start(2)  # 2028-02-01
FUTURE_START_3 = future_month_start(3)  # 2028-03-01
FUTURE_LATER = future_month_start(6)  # 2028-06-01


@override_settings(TEST_TODAY=HR_TEST_TODAY)
class HrTestBase(TestCase):
    """ساعة ثابتة داخل الاختبارات، مش مستقبلية أبدًا بعد نهاية بياناتها."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        # دورات الاختبار في يناير 2027 — تحتاج سنة مالية 2027 بفتراتها.
        create_fiscal_year(cls.company, 2027)
        # معتمِد مختلف عن منشئ الدورة (لا يعتمد المنشئ دورته بنفسه).
        cls.approver = make_user(cls.company, cls.branch, "approver", "admin", cls.roles)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.ruleset = PayrollRuleSet.objects.get(company=cls.company)
        link_leave_provision_accounts(cls.company)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _employee(self, code="E001", basic="30000", insured=True, insurance_wage="30000", hire="2026-01-01"):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar="موظف اختبار",
            branch=self.branch,
            hire_date=hire,
            basic_salary=Decimal(basic),
            currency=self.company.currency,
            is_insured=insured,
            insurance_wage=Decimal(insurance_wage),
        )
        # الإنشاء المباشر من النموذج يتخطى perform_create — نسند العناصر يدويًا.
        assign_default_components(employee)
        return employee

    def _fund(self, amount="100000"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            # تاريخ ماضٍ دائمًا: حركة خزينة بتاريخ مستقبلي مرفوضة مركزيًا،
            # وتمويل الصندوق ليس حدثًا مجدولًا.
            transaction_date=datetime.date(2026, 12, 1),
            description="تمويل الصندوق",
        )

    def _cycle(self, period=JAN_2027, payment="2027-02-05"):
        body = {
            "period_start": str(period[0]),
            "period_end": str(period[1]),
            "payment_date": payment,
            "rule_set": self.ruleset.pk,
        }
        resp = self.client.post("/api/hr/payroll-cycles/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _run_cycle_to(self, cycle_id, stage):
        stages = {
            "calculated": [("calculate", {})],
            "review": [("calculate", {}), ("send_to_review", {})],
            "approved": [
                ("calculate", {}),
                ("send_to_review", {}),
                ("approve", {}),
            ],
            "posted": [
                ("calculate", {}),
                ("send_to_review", {}),
                ("approve", {}),
                ("post", {}),
            ],
        }
        for action_name, payload in stages[stage]:
            if action_name == "approve":
                self.client.force_authenticate(user=self.approver)
            resp = self.client.post(
                f"/api/hr/payroll-cycles/{cycle_id}/{action_name}/",
                payload,
                format="json",
            )
            self.client.force_authenticate(user=self.user)
            self.assertEqual(resp.status_code, 200, resp.content)
        return PayrollCycle.objects.get(pk=cycle_id)


class EmployeeApiTests(HrTestBase):
    def test_create_employee_assigns_statutory_components(self):
        body = {
            "code": "E100",
            "full_name_ar": "أحمد محمد",
            "branch": self.branch.pk,
            "hire_date": "2026-01-01",
            "basic_salary": "25000",
            "currency": self.company.currency.pk,
            "is_insured": True,
            "insurance_wage": "25000",
        }
        resp = self.client.post("/api/hr/employees/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        employee = Employee.objects.get(pk=resp.data["id"])
        codes = set(EmployeeComponent.objects.filter(employee=employee).values_list("component__code", flat=True))
        self.assertEqual(codes, {"TAX", "INS-EMP", "INS-EMPR"})

    def test_create_uninsured_employee_skips_insurance(self):
        body = {
            "code": "E101",
            "full_name_ar": "موظف غير مؤمن",
            "branch": self.branch.pk,
            "hire_date": "2026-01-01",
            "basic_salary": "25000",
            "currency": self.company.currency.pk,
            "is_insured": False,
            "insurance_wage": "0",
        }
        resp = self.client.post("/api/hr/employees/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        employee = Employee.objects.get(pk=resp.data["id"])
        codes = set(EmployeeComponent.objects.filter(employee=employee).values_list("component__code", flat=True))
        self.assertEqual(codes, {"TAX"})

    def test_direct_salary_change_rejected(self):
        employee = self._employee()
        resp = self.client.patch(
            f"/api/hr/employees/{employee.pk}/",
            {"basic_salary": "35000"},
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="True",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("30000"))

    def test_change_salary_action_records_history(self):
        employee = self._employee()
        resp = self.client.post(
            f"/api/hr/employees/{employee.pk}/change_salary/",
            {
                "new_salary": "35000",
                "effective_date": str(FUTURE_LATER),
                "change_type": "raise",
                "reason": "زيادة سنوية",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["previous_salary"]), Decimal("30000"))
        self.assertEqual(Decimal(resp.data["new_salary"]), Decimal("35000"))
        employee.refresh_from_db()
        # زيادة بسريان مستقبلي تبقى في السجل ولا تغيّر راتب البطاقة اليوم
        # (مراجعة 14/12): البطاقة تعكس الراتب الساري، والاحتساب يقرأ التاريخية.
        self.assertEqual(employee.basic_salary, Decimal("30000"))
        self.assertEqual(salary_for_date(employee, FUTURE_LATER), Decimal("35000.00"))

    def test_sa_tax_component_rejected(self):
        company, branch, admin, roles = make_company(country="SA", currency="SAR", username="admin-sa")
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            "/api/hr/payroll-components/",
            {
                "code": "TAX-SA",
                "name_ar": "ضريبة",
                "kind": "deduction",
                "method": "progressive_tax",
                "default_value": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayrollCycleTests(HrTestBase):
    def test_full_cycle_flow_exact_numbers(self):
        # راتب 30000، أجر تأميني 30000 (يُقيد عند 16700):
        # تأمين موظف 1837.00، تأمين صاحب عمل 3131.25، ضريبة 4690.73،
        # صافي 23472.27.
        self._employee()
        cycle_id = self._cycle()
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/calculate/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["employee_count"], 1)
        self.assertEqual(resp.data["earnings"], "30000.00")
        self.assertEqual(resp.data["employee_deductions"], "6527.73")
        self.assertEqual(resp.data["employer_share"], "3131.25")
        self.assertEqual(resp.data["net"], "23472.27")

        cycle = self._run_cycle_to(cycle_id, "posted")
        self.assertEqual(cycle.status, PayrollCycle.Status.POSTED)
        entry = cycle.journal_entry
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = {(line.account.code, str(line.debit), str(line.credit)) for line in entry.lines.all()}
        self.assertIn(("6200", "30000.00", "0.00"), lines)
        self.assertIn(("6210", "3131.25", "0.00"), lines)
        self.assertIn(("2200", "0.00", "23472.27"), lines)
        # التأمينات سطران منفصلان: موظف 1837.00 + صاحب عمل 3131.25.
        self.assertIn(("2210", "0.00", "1837.00"), lines)
        self.assertIn(("2210", "0.00", "3131.25"), lines)
        self.assertIn(("2110", "0.00", "4690.73"), lines)
        total_debit = sum(line.debit for line in entry.lines.all())
        total_credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(total_debit, total_credit)

        # ترحيل مكرر مرفوض.
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/post/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        # الصرف يتوقف بتحذير الرصيد السالب عند عدم كفاية الرصيد، ثم ينجح بعد التمويل.
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self._fund()
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.PAID)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("76527.73"))

        # عكس الصرف يعيد الدورة مرحّلة، وعكس الترحيل يعيدها معتمدة.
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/reverse_payment/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.POSTED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/reverse_posting/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.APPROVED)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)

    def test_three_employees_one_branch_post_and_pay_once(self):
        from hr.models import PayrollPosting

        for code in ("E001", "E002", "E003"):
            self._employee(code=code, basic="10000", insurance_wage="10000")
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        net_total = sum((row.net_pay for row in cycle.results.all()), Decimal("0"))
        self.assertEqual(PayrollPosting.objects.filter(cycle=cycle, is_current=True).count(), 1)
        self.assertEqual(JournalEntry.objects.filter(source_type="payroll", source_id=str(cycle.pk)).count(), 1)
        self._fund("100000")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["payments"]), 1)
        self.assertEqual(Decimal(resp.data["payments"][0]["amount"]), net_total)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000") - net_total)

    def test_multi_branch_payroll_posts_once_per_branch(self):
        from core.models import Branch
        from hr.models import PayrollPosting

        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self._employee(code="E001", basic="10000", insurance_wage="10000")
        self._employee(code="E002", basic="10000", insurance_wage="10000")
        third = self._employee(code="E003", basic="10000", insurance_wage="10000")
        third.branch = branch2
        third.save(update_fields=("branch",))
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        postings = PayrollPosting.objects.filter(cycle=cycle, is_current=True)
        self.assertEqual(postings.count(), 2)
        self.assertEqual(set(postings.values_list("branch_id", flat=True)), {self.branch.pk, branch2.pk})
        self.assertEqual(JournalEntry.objects.filter(source_type="payroll", source_id=str(cycle.pk)).count(), 2)

    def test_calculate_refused_when_ruleset_does_not_cover_period(self):
        self._employee()
        # مجموعة القواعد الافتراضية بقت تبدأ من أول السنة المالية (لا من اليوم)،
        # فنجعلها سارية بعد الدورة صراحةً حتى يبقى الشرط المُختبَر قائمًا:
        # دورة يناير 2026 قبل سريان القواعد — تُرفض عند الإنشاء (fixes19).
        self.ruleset.effective_from = datetime.date(2026, 12, 1)
        self.ruleset.save(update_fields=["effective_from"])
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": "2026-01-01",
                "period_end": "2026-01-31",
                "payment_date": "2026-02-05",
                "rule_set": self.ruleset.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("rule_set", resp.data)

    def test_unpaid_leave_proration(self):
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": employee.pk,
                "kind": "unpaid",
                "start_date": "2027-01-10",
                "end_date": "2027-01-11",
                "days": 2,
                "reason": "إجازة بدون راتب",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/hr/leave-requests/{resp.data['id']}/approve/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cycle_id = self._cycle()
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/calculate/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # راتب 30000 × 28 يوم / 30 = 28000.
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        result = cycle.results.get(employee=employee)
        # الأساسي وقت الاحتساب = المحتسب فعلًا (راتب 30000 × 28/30 = 28000)،
        # والراتب التعاقدي مكانه سجل الموظف.
        self.assertEqual(result.basic_salary_snapshot, Decimal("28000.0000"))
        basic_line = result.lines.get(code_snapshot="BASIC")
        self.assertEqual(basic_line.amount, Decimal("28000.00"))

    def test_attendance_locked_after_posting(self):
        employee = self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.post(
            "/api/hr/attendance/",
            {
                "employee": employee.pk,
                "work_date": "2027-01-15",
                "status": "present",
                "worked_hours": "8",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_loan_installment_deducted_in_cycle(self):
        employee = self._employee()
        self._fund()
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": employee.pk,
                "reference": "LOAN-001",
                "issue_date": "2027-01-01",
                "principal": "12000",
                "installment_count": 12,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        loan_id = resp.data["id"]
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan_id}/disburse/",
            # تاريخ الصرف = تاريخ الإصدار: لا صرف قبل الإصدار، والـ12 قسط
            # تبدأ 2027-01-01 فيُخصم قسط يناير في دورته كما كان.
            {"treasury_account": self.cash.pk, "disbursement_date": "2027-01-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["installments_created"], 12)
        loan = EmployeeLoan.objects.get(pk=loan_id)
        self.assertEqual(loan.outstanding_balance, Decimal("12000"))
        # M-050: أول قسط يستحق بعد شهر من الصرف (2027-02-01)، فلا قسط في دورة
        # يناير. القسط يُخصم في الدورة اللي تاريخ استحقاقه جواها — فبراير.
        cycle_id = self._cycle(period=(datetime.date(2027, 2, 1), datetime.date(2027, 2, 28)), payment="2027-03-05")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/calculate/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # صافي 23472.27 − قسط 1000 = 22472.27.
        self.assertEqual(resp.data["net"], "22472.27")
        self.assertEqual(resp.data["employee_deductions"], "7527.73")


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class SettlementTests(HrTestBase):
    def _posted_cycle(self):
        self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        return cycle_id

    def test_available_balance_settle_and_reverse(self):
        self._posted_cycle()
        resp = self.client.get("/api/hr/payroll-liability-settlements/available-balance/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["available_balance"], "23472.27")

        self._fund()
        # التسوية هنا بلا ربط بالدورة: الدورة مرحّلة وغير مصروفة، وربط
        # التسوية بها مرفوض (HR-01) لأن صرفها من شاشة الدورة يصرف الصافي
        # نفسه — والتسوية الجزئية غير المرتبطة تبقى مسموحة بالرصيد.
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": "10000",
                "settlement_date": "2027-02-06",
                "description": "تسوية جزئية",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.get("/api/hr/payroll-liability-settlements/available-balance/")
        self.assertEqual(resp.data["available_balance"], "13472.27")

        # تسوية تتجاوز الرصيد المتاح مرفوضة.
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": "20000",
                "settlement_date": "2027-02-06",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self.client.post(
            f"/api/hr/payroll-liability-settlements/{settlement_id}/reverse/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get("/api/hr/payroll-liability-settlements/available-balance/")
        self.assertEqual(resp.data["available_balance"], "23472.27")


class RuleSetTests(HrTestBase):
    def test_overlap_refused(self):
        resp = self.client.post(
            "/api/hr/payroll-rule-sets/",
            {
                "country": "EG",
                "name": "قواعد متداخلة",
                "effective_from": "2026-06-01",
                "effective_to": None,
                "configuration": {
                    "insurance": {
                        "min_base": "2700",
                        "max_base": "16700",
                        "employee_rate": "11",
                        "employer_rate": "18.75",
                    }
                },
                "retirement_age": 60,
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_tax_key_in_configuration_rejected(self):
        resp = self.client.post(
            "/api/hr/payroll-rule-sets/",
            {
                "country": "EG",
                "name": "قواعد بضريبة مضمّنة",
                "effective_from": "2027-01-01",
                "effective_to": None,
                "configuration": {"tax": {"annual_personal_exemption": "20000"}},
                "retirement_age": 60,
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_ruleset_immutable_after_cycle_linked(self):
        self._employee()
        self._cycle()
        resp = self.client.patch(
            f"/api/hr/payroll-rule-sets/{self.ruleset.pk}/",
            {"name": "اسم جديد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_sa_ruleset_with_tax_rejected(self):
        company, branch, admin, roles = make_company(country="SA", currency="SAR", username="admin-sa")
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            "/api/hr/payroll-rule-sets/",
            {
                "country": "SA",
                "name": "قواعد سعودية بضريبة",
                "effective_from": "2027-01-01",
                "effective_to": None,
                "configuration": {"tax": {"annual_personal_exemption": "0"}},
                "retirement_age": 60,
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class PermissionTests(HrTestBase):
    def test_hr_role_can_create_employee(self):
        hr_user = make_user(self.company, self.branch, "hruser", "hr", self.roles)
        client = APIClient()
        client.force_authenticate(user=hr_user)
        resp = client.post(
            "/api/hr/employees/",
            {
                "code": "E200",
                "full_name_ar": "موظف HR",
                "branch": self.branch.pk,
                "hire_date": "2026-01-01",
                "basic_salary": "20000",
                "currency": self.company.currency.pk,
                "is_insured": True,
                "insurance_wage": "16700",
            },
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="True",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_viewer_cannot_create_employee(self):
        viewer = make_user(self.company, self.branch, "viewer1", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(
            "/api/hr/employees/",
            {
                "code": "E201",
                "full_name_ar": "موظف",
                "branch": self.branch.pk,
                "hire_date": "2026-01-01",
                "basic_salary": "20000",
                "currency": self.company.currency.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_viewer_can_read_employees(self):
        viewer = make_user(self.company, self.branch, "viewer2", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.get("/api/hr/employees/")
        self.assertEqual(resp.status_code, 200, resp.content)
