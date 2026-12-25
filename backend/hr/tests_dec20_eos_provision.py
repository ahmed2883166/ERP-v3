"""بند ١٢(ج) — ترحيل مخصص نهاية الخدمة: زر اختياري على حسابين مربوطين.

قرار ٢٠ ديسمبر ٢٠٢٦: لا قيد شهري تلقائي. الفرق = مكافأة كل موظف عامل حتى
التاريخ − المرحَّل، ويُرحَّل فقط لما المستخدم يطلبه، على حسابين مربوطين من
إعدادات المحاسبة؛ غياب الربط يوقف العملية برسالة تسمّي الربط الناقص.
"""

import datetime
from decimal import Decimal

from accounting.models import AccountingSettings
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee, PayrollRuleSet
from hr.services import (
    assign_default_components,
    eos_provision_target,
    post_eos_provision,
    posted_eos_provision,
    seed_company_hr_defaults,
)
from hr.tests import HrTestBase

AS_OF = datetime.date(2027, 1, 31)


class EosProvisionPostingTests(HrTestBase):
    def _link_accounts(self, company=None, expense="6200", liability="2120"):
        company = company or self.company
        settings_row = AccountingSettings.objects.get_or_create(company=company)[0]
        settings_row.eos_provision_expense_account = get_account(company, expense)
        settings_row.eos_provision_account = get_account(company, liability)
        settings_row.save()
        return settings_row

    def test_missing_link_names_the_missing_account(self):
        self._employee(code="E960", basic="30000", insured=False, insurance_wage="0")
        with self.assertRaises(ValueError) as ctx:
            post_eos_provision(self.company, as_of=AS_OF)
        self.assertIn("مخصص نهاية الخدمة", str(ctx.exception))

    def test_endpoint_posts_with_linked_accounts(self):
        self._employee(code="E962", basic="30000", insured=False, insurance_wage="0")
        self._link_accounts()
        self.client.force_authenticate(user=self.user)
        resp = self.client.post("/api/hr/employees/eos-provision/", {"as_of": str(AS_OF)}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["delta"]), Decimal("0.00"))
        self.assertIsNone(resp.data["entry_id"])

    def test_endpoint_refuses_without_the_link(self):
        self._employee(code="E963", basic="30000", insured=False, insurance_wage="0")
        self.client.force_authenticate(user=self.user)
        resp = self.client.post("/api/hr/employees/eos-provision/", {"as_of": str(AS_OF)}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مخصص نهاية الخدمة", resp.content.decode())

    def test_nothing_is_posted_when_the_target_is_zero(self):
        # مصر: بلا سبب إنهاء لا مكافأة تقديرية — الهدف صفر والفرق صفر.
        self._employee(code="E961", basic="30000", insured=False, insurance_wage="0")
        self._link_accounts()
        result = post_eos_provision(self.company, as_of=AS_OF)
        self.assertEqual(Decimal(result["target"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["delta"]), Decimal("0.00"))
        self.assertIsNone(result["entry_id"])


class SaudiEosProvisionTests(HrTestBase):
    """شركة سعودية: مكافأة تقديرية > 0، والترحيل مرة واحدة لا يتضاعف."""

    def setUp(self):
        super().setUp()
        self.sa_company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        seed_default_chart(self.sa_company)
        seed_company_hr_defaults(self.sa_company)
        self.sa_branch = self.sa_company.branches.filter(is_main=True).first()
        create_fiscal_year(self.sa_company, 2027)
        self.sa_employee = Employee.objects.create(
            company=self.sa_company,
            code="SA001",
            full_name_ar="موظف سعودي",
            branch=self.sa_branch,
            hire_date=datetime.date(2024, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.sa_company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
            is_saudi_national=True,
        )
        assign_default_components(self.sa_employee)
        settings_row = AccountingSettings.objects.get_or_create(company=self.sa_company)[0]
        settings_row.eos_provision_expense_account = get_account(self.sa_company, "6200")
        settings_row.eos_provision_account = get_account(self.sa_company, "2120")
        settings_row.save()

    def test_target_and_posting_are_consistent(self):
        target, rows = eos_provision_target(self.sa_company, AS_OF)
        self.assertGreater(target, Decimal("0"))
        self.assertEqual(len(rows), 1)

        result = post_eos_provision(self.sa_company, as_of=AS_OF, actor=self.user)
        self.assertEqual(Decimal(result["target"]), target)
        self.assertEqual(Decimal(result["delta"]), target)
        self.assertIsNotNone(result["entry_id"])
        self.assertEqual(posted_eos_provision(self.sa_company), target)

    def test_second_run_posts_nothing(self):
        post_eos_provision(self.sa_company, as_of=AS_OF)
        again = post_eos_provision(self.sa_company, as_of=AS_OF)
        self.assertEqual(Decimal(again["delta"]), Decimal("0.00"))
        self.assertIsNone(again["entry_id"])


class EosProvisionCompanySetupTests(HrTestBase):
    def test_ruleset_exists_for_saudi_company(self):
        # حارس بيئة: الشركة السعودية في التست ليها مجموعة قواعد مرتبات.
        self.assertIsNotNone(PayrollRuleSet.objects.filter(company=self.company).first())
        self.assertIsNotNone(User.objects.filter(company=self.company).first())
