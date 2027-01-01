"""حسابات المرتبات الأساسية: من الربط لا من أكواد محفورة.

مصروف المرتبات (6200)، صافي المستحق (2200)، ضريبة كسب العمل (2110)، سلف
الموظفين (1150). الشركة هنا بدليل مختلف لكل كود (6200←9620، 2200←9220،
2110←9211، 1150←9115) والربط على الأكواد الجديدة.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    employee_loan_receivable_account,
    payroll_expense_account,
    payroll_payable_account,
    payroll_tax_payable_account,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"6200": "9620", "2200": "9220", "2110": "9211", "1150": "9115"}
FIELDS = {
    "payroll_expense_account": "9620",
    "payroll_payable_account": "9220",
    "payroll_tax_payable_account": "9211",
    "employee_loan_receivable_account": "9115",
}


class PayrollCoreAccountsLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        for old, new in RENAME.items():
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
        if link:
            row = accounting_settings(company)
            for field, code in FIELDS.items():
                setattr(row, field, ChartOfAccount.objects.get(company=company, code=code))
            row.save(update_fields=list(FIELDS))
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(
                **{field: None for field in FIELDS}
            )
        return company

    def test_linked_accounts_win_over_default_codes(self):
        company = self._company()
        self.assertEqual(payroll_expense_account(company).code, "9620")
        self.assertEqual(payroll_payable_account(company).code, "9220")
        self.assertEqual(payroll_tax_payable_account(company).code, "9211")
        self.assertEqual(employee_loan_receivable_account(company).code, "9115")

    def test_payroll_accounts_use_the_links_and_create_nothing(self):
        from hr.services import _payroll_accounts

        company = self._company()
        accounts = _payroll_accounts(company)
        self.assertEqual(accounts["expense"].code, "9620")
        self.assertEqual(accounts["payable"].code, "9220")
        self.assertEqual(accounts["tax_payable"].code, "9211")
        self.assertEqual(accounts["loan_receivable"].code, "9115")
        codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertFalse(codes & set(RENAME))

    def test_entity_tax_due_reads_the_linked_account(self):
        from hr.services import payroll_entity_dues

        company = self._company()
        dues = payroll_entity_dues(company)
        self.assertEqual(dues["tax"]["account_code"], "9211")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            payroll_payable_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2200").exists())

    def test_chart_seed_links_the_four_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(payroll_expense_account(company).code, "6200")
        self.assertEqual(payroll_payable_account(company).code, "2200")
        self.assertEqual(payroll_tax_payable_account(company).code, "2110")
        self.assertEqual(employee_loan_receivable_account(company).code, "1150")
