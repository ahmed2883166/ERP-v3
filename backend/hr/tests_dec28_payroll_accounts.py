"""ترحيل الأنواع المصنَّفة (٢٨ ديسمبر ٢٠٢٦): مكافآت · علاوات · بدل عطلات.

كل نوع بحساب مصروف وحساب مستحق باسمه من «ربط الحسابات»، والبنود العادية
تبقى على 6200/2200. غياب الربط يوقف الترحيل برسالة تسمّي الحقل الناقص.
"""

from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import get_account
from hr.models import EmployeeComponent, PayrollComponent
from hr.services import PAYROLL_ACCOUNT_TYPES, payroll_type_accounts
from hr.tests import HrTestBase


def _account(company, code, name, kind):
    return ChartOfAccount.objects.create(company=company, code=code, name_ar=name, kind=kind)


class PayrollTypeAccountMappingTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        self.bonus_expense = _account(self.company, "6910", "مصروف مكافآت", ChartOfAccount.Kind.EXPENSE)
        self.bonus_payable = _account(self.company, "2211", "مكافآت مستحقة", ChartOfAccount.Kind.LIABILITY)

    def test_missing_mapping_falls_back_to_the_standard_accounts(self):
        # قرار أحمد ٢٩/١٢: النوع غير المربوط لا يوقف الترحيل — يرجع للحسابين
        # القياسيين 6200/2200 ويعلّم `used_standard` ليطلّع تحذيرًا وسطر تدقيق.
        expense, payable, used_standard = payroll_type_accounts(self.company, "bonus")
        self.assertTrue(used_standard)
        self.assertEqual(expense.code, "6200")
        self.assertEqual(payable.code, "2200")

    def test_missing_mapping_refuses_only_when_standard_accounts_are_gone(self):
        # الحسابان القياسيان محميان من الحذف (مراجع PROTECT)، فبنحاكي غيابهما
        # بدل حذفهما: القاعدة ترفض فقط لما حتى القياسي مش موجود.
        with patch("hr.services.get_or_create_account", return_value=None):
            with self.assertRaises(ValidationError) as raised:
                payroll_type_accounts(self.company, "bonus")
        self.assertIn("6200/2200", str(raised.exception))

    def test_mapped_accounts_are_returned(self):
        self.settings.bonus_expense_account = self.bonus_expense
        self.settings.bonus_payable_account = self.bonus_payable
        self.settings.save(update_fields=("bonus_expense_account", "bonus_payable_account"))
        expense, payable, used_standard = payroll_type_accounts(self.company, "bonus")
        self.assertFalse(used_standard)
        self.assertEqual(expense.pk, self.bonus_expense.pk)
        self.assertEqual(payable.pk, self.bonus_payable.pk)

    def test_every_type_has_its_own_pair_of_fields(self):
        self.assertEqual(
            set(PAYROLL_ACCOUNT_TYPES),
            {"bonus", "salary_increase", "holiday_allowance"},
        )
        fields = [name for pair in PAYROLL_ACCOUNT_TYPES.values() for name in pair[:2]]
        self.assertEqual(len(fields), len(set(fields)))

    def test_regular_component_defaults_to_regular_type(self):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-TEST",
            name_ar="بدل اختبار",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("100"),
            expense_account=get_account(self.company, "6200"),
        )
        self.assertEqual(component.account_type, PayrollComponent.AccountType.REGULAR)

    def test_standalone_increase_component_is_typed_salary_increase(self):
        """البند المستقل يتصنّف «علاوة» فيقفل على حسابها لا على 6200."""
        from hr.models import SalaryIncreaseDecision
        from hr.services import apply_salary_increase

        employee = self._employee(code="E100", basic="10000", insurance_wage="10000")
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة سنوية ٢٠٢٦",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.LIST,
            apply_mode=SalaryIncreaseDecision.ApplyMode.STANDALONE,
            component_name="علاوة غلاء",
            effective_year=2027,
            effective_month=1,
            status=SalaryIncreaseDecision.Status.APPROVED,
            created_by=self.user,
            approved_by=self.approver,
        )
        decision.employees.set([employee])
        apply_salary_increase(decision.pk, actor=self.approver)
        component = (
            EmployeeComponent.objects.filter(employee=employee, component__kind=PayrollComponent.Kind.EARNING)
            .exclude(component__code__in=("TAX", "INS-EMP", "INS-EMPR"))
            .select_related("component")
            .get()
            .component
        )
        self.assertEqual(component.account_type, PayrollComponent.AccountType.SALARY_INCREASE)
        # اسم البند = اسم البند المستقل الذي كتبه المستخدم، لا عنوان القرار
        # (السلوك القائم المحمي بـtests_dec24 — رجعنا له بعد ما اتغيّر).
        self.assertEqual(component.name_ar, "علاوة غلاء")
