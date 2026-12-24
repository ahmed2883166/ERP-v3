"""استقالة في نص الشهر: البدلات تُنسب، وصرف التسوية بتاريخ التسوية."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from hr.models import Employee, EndOfServiceSettlement, PayrollComponent, PayrollResult
from hr.services import assign_default_components, seed_default_components, seed_default_ruleset, seed_egypt_tax_table
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class MidMonthResignationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة استقالة")
        activate_core_modules(self.company)
        seed_default_chart(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.branch = branch
        self.user = User.objects.create_user(
            username="hr3",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        from core.services import create_fiscal_year

        create_fiscal_year(self.company, 2027)
        seed_default_ruleset(self.company)
        seed_default_components(self.company)
        # جدول ضريبة الدخل يُبذر بهجرة بيانات مرة واحدة، وأي TransactionTestCase
        # قبله في نفس التشغيل يفرّغ القاعدة فلا يُعاد البذر. الاختبار يحتاج
        # الإصدار الساري لاحتساب الضريبة، فيبذره بنفسه (get_or_create آمن).
        seed_egypt_tax_table()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="R1",
            full_name_ar="مستقيل",
            branch=branch,
            hire_date=datetime.date(2023, 1, 1),
            basic_salary=Decimal("10000"),
            insurance_wage=Decimal("10000"),
            is_insured=True,
            currency=self.company.currency,
            termination_date=datetime.date(2027, 5, 15),
            status=Employee.Status.RESIGNED,
        )
        # موظف مؤمَّن عليه لازم يكون له إسناد البندين النظاميين قبل أي احتساب
        # (MH-005). الإنشاء المباشر من النموذج يتخطى perform_create، فنسندها هنا.
        assign_default_components(self.employee)
        allowance = PayrollComponent.objects.create(
            company=self.company,
            code="HRA-T",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("2000"),
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        from hr.models import EmployeeComponent

        EmployeeComponent.objects.create(
            employee=self.employee,
            component=allowance,
            value=Decimal("2000"),
            effective_from=datetime.date(2027, 1, 1),
        )

    def _cycle(self):
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {"period_start": "2027-05-01", "period_end": "2027-05-31", "payment_date": "2027-05-31"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)

    def test_mid_month_resignation_prorates_allowances(self):
        result = self._result = self._cycle()
        # 15 يومًا من 31 يومًا: 30 × 15/31 = 14.5161 يوم استحقاق، فالأساسي
        # 4,838.70 والبدل 967.74 (كانا 5,000 و1,000 على سقف 30 يومًا، أي
        # 16 يومًا من الشهر مدفوعة بلا خدمة).
        self.assertEqual(result.basic_salary_snapshot, Decimal("4838.7000"))
        # الإجمالي = 4,838.70 أساسي + 967.74 بدل سكن (منسوبين 15/31) + 27.42
        # ردّ ضريبة من التسوية السنوية. البدل بقى خاضعًا للضريبة، فالوعاء
        # 5,806.44 − تأمينات 532.26 = 5,274.18 → سنوي 63,290 − إعفاء 20,000
        # = 43,290 → 10% فوق 40,000 = 329 ÷ 12 = 27.42 شهريًا. ودورة
        # الاستقالة تحتوي تاريخ الإنهاء، فالتسوية السنوية تقارن الضريبة على
        # الوعاء التراكمي (5,274.18 − 20,000 = صفر) بالمخصوم فتردّه كسطر
        # TAX-SETTLE نوعه استحقاق.
        self.assertEqual(result.earnings_total, Decimal("5833.86"))
        # الدليل إن اللي اتحرك ضريبة لا توزيع: الصافي كما هو بالقرش.
        # 5,833.86 − (تأمينات 532.26 + ضريبة 27.42) = 5,274.18.
        self.assertEqual(result.net_pay, Decimal("5274.18"))

    def test_eos_payment_defaults_to_settlement_date(self):
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": self.employee.pk,
                "termination_date": "2027-05-15",
                "reason": "resignation",
                "unused_leave_days": "10",
                "expense_account": get_account(self.company, "6200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        posted = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        paid = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        settlement = EndOfServiceSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, EndOfServiceSettlement.Status.PAID)
        self.assertEqual(settlement.payment_transaction.transaction_date, datetime.date(2027, 5, 15))
