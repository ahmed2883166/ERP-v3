"""دفعة 1 — مخصص نهاية الخدمة يُستهلك عند ترحيل التسوية لا يتضاعف.

كان قيد التسوية يحمّل المكافأة كلها على المصروف ولا يمس حساب المخصص،
فالمصروف التراكمي ضعف المكافأة والالتزام باقٍ حتى إعادة ترحيل المخصص.
الآن: مدين المخصص بقدر رصيده المرحَّل، والزيادة وحدها مصروف، وترحيل
المخصص التالي يرى الاستهلاك فلا يعكس الفرق ثانية.
"""

import datetime
from decimal import Decimal

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from hr.services import (
    assign_default_components,
    create_eos_settlement,
    post_eos_provision,
    post_eos_settlement,
    posted_eos_provision,
    reverse_eos_settlement,
    seed_company_hr_defaults,
)
from hr.tests import HrTestBase

END = datetime.date(2027, 1, 31)


class EosProvisionConsumptionTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.sa_company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        seed_default_chart(self.sa_company)
        seed_company_hr_defaults(self.sa_company)
        self.sa_branch = self.sa_company.branches.filter(is_main=True).first()
        create_fiscal_year(self.sa_company, 2026)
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

    def _link_accounts(self):
        settings_row = AccountingSettings.objects.get_or_create(company=self.sa_company)[0]
        settings_row.eos_provision_expense_account = get_account(self.sa_company, "6200")
        settings_row.eos_provision_account = get_account(self.sa_company, "2120")
        settings_row.save()

    def _settle(self):
        settlement = create_eos_settlement(
            self.sa_employee,
            termination_date=END,
            reason="termination",
            unused_leave_days=0,
            actor=self.user,
        )
        return post_eos_settlement(settlement.pk, actor=self.user)

    def _settlement_expense_debit(self, settlement):
        lines = settlement.journal_entry.lines.filter(account__code="6200")
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def test_full_provision_is_consumed_not_expensed_again(self):
        self._link_accounts()
        result = post_eos_provision(self.sa_company, as_of=END)
        provision = Decimal(result["target"])
        self.assertGreater(provision, Decimal("0"))

        settlement = self._settle()
        self.assertEqual(settlement.eos_amount, provision)
        # لا مصروف ثانٍ في قيد التسوية، والمخصص صار صفرًا.
        self.assertEqual(self._settlement_expense_debit(settlement), Decimal("0"))
        self.assertEqual(posted_eos_provision(self.sa_company), Decimal("0"))
        # ترحيل المخصص بعد التسوية لا يعكس شيئًا ثانية.
        again = post_eos_provision(self.sa_company, as_of=datetime.date(2027, 2, 28))
        self.assertEqual(Decimal(again["delta"]), Decimal("0.00"))
        self.assertIsNone(again["entry_id"])

    def test_only_excess_over_provision_is_expensed(self):
        self._link_accounts()
        result = post_eos_provision(self.sa_company, as_of=datetime.date(2026, 12, 31))
        provision = Decimal(result["target"])
        self.assertGreater(provision, Decimal("0"))

        settlement = self._settle()
        self.assertGreater(settlement.eos_amount, provision)
        self.assertEqual(
            self._settlement_expense_debit(settlement),
            settlement.eos_amount - provision,
        )
        self.assertEqual(posted_eos_provision(self.sa_company), Decimal("0"))

    def test_no_provision_no_link_settles_as_before(self):
        settlement = self._settle()
        self.assertGreater(settlement.eos_amount, Decimal("0"))
        self.assertEqual(self._settlement_expense_debit(settlement), settlement.eos_amount)

    def test_reversing_settlement_restores_provision_balance(self):
        self._link_accounts()
        result = post_eos_provision(self.sa_company, as_of=END)
        provision = Decimal(result["target"])
        settlement = self._settle()
        self.assertEqual(posted_eos_provision(self.sa_company), Decimal("0"))

        reverse_eos_settlement(settlement.pk, actor=self.user)
        self.assertEqual(posted_eos_provision(self.sa_company), provision)
        # رصيد حساب المخصص في الدفتر يطابق المرحَّل بعد العكس.
        lines = effective_journal_lines(self.sa_company).filter(account__code="2120")
        gl = sum((line.credit - line.debit for line in lines), Decimal("0"))
        self.assertEqual(gl, provision)
