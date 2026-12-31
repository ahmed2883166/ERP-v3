"""آخر أدوار الترحيل: 4300، 6220، 6210، 1156، 5700، 1220 من الربط.

إيراد عقود المقاولات، مصروف الزكاة، حصة صاحب العمل في التأمينات، مديونية
تأمينات الموظف، شطب الأدوية، وتكلفة النقل المؤجلة — كلها كانت أكوادًا
محفورة أو تُنشأ في دليل الشركة.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    contract_revenue_account,
    deferred_transport_cost_account,
    employee_insurance_receivable_account,
    employer_insurance_expense_account,
    medicine_writeoff_account,
    seed_default_chart,
    zakat_expense_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"4300": "9430", "6220": "9622", "6210": "9621", "1156": "9156", "5700": "9570", "1220": "9220"}
FIELDS = {
    "contract_revenue_account": "9430",
    "zakat_expense_account": "9622",
    "employer_insurance_expense_account": "9621",
    "employee_insurance_receivable_account": "9156",
    "medicine_writeoff_account": "9570",
    "deferred_transport_cost_account": "9220",
}


class LastPostingAccountsLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        for old, new in RENAME.items():
            ChartOfAccount.objects.get_or_create(
                company=company, code=old, defaults={"name_ar": f"حساب {old}", "kind": ChartOfAccount.Kind.EXPENSE}
            )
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
        self.assertEqual(contract_revenue_account(company).code, "9430")
        self.assertEqual(zakat_expense_account(company).code, "9622")
        self.assertEqual(employer_insurance_expense_account(company).code, "9621")
        self.assertEqual(employee_insurance_receivable_account(company).code, "9156")
        self.assertEqual(medicine_writeoff_account(company).code, "9570")
        self.assertEqual(deferred_transport_cost_account(company).code, "9220")

    def test_payroll_accounts_use_the_links(self):
        from hr.services import _payroll_accounts

        company = self._company()
        accounts = _payroll_accounts(company)
        self.assertEqual(accounts["employer_insurance_expense"].code, "9621")
        self.assertEqual(accounts["insurance_receivable"].code, "9156")

    def test_unlinked_company_falls_back_to_the_standard_code(self):
        """بلا ربط: الكود القياسي، ويُنشأ إن غاب عن الدليل (هذه الحسابات
        لم تكن في كل الأدلة القياسية، ومواقعها القديمة كانت تُنشئها)."""
        company = self._company(link=False)
        self.assertEqual(medicine_writeoff_account(company).code, "5700")
        self.assertEqual(deferred_transport_cost_account(company).code, "1220")
        self.assertTrue(ChartOfAccount.objects.filter(company=company, code="5700").exists())

    def test_link_to_another_company_is_refused(self):
        company = self._company()
        other = create_company_with_setup(name=unique_company_name())
        seed_default_chart(other)
        row = accounting_settings(company)
        row.medicine_writeoff_account = ChartOfAccount.objects.filter(company=other).first()
        row.save(update_fields=["medicine_writeoff_account"])
        with self.assertRaises(ValueError):
            medicine_writeoff_account(company)
