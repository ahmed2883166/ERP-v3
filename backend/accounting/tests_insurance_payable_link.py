"""اشتراكات التأمينات المستحقة: من ربط إعدادات المحاسبة لا من كود 2210.

شجرة الشركة هنا بأكواد مختلفة (2210 ← 9410). الترحيل والتسوية والتقرير
يجب أن يقرأوا الحساب المربوط، وألا يُنشأ 2210 في دليل الشركة إن غاب.
"""

import datetime

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import accounting_settings, insurance_payable_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class InsurancePayableAccountLinkTests(TestCase):
    def _company(self, rename=True, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        if rename:
            ChartOfAccount.objects.filter(company=company, code="2210").update(code="9410")
        row = accounting_settings(company)
        if link:
            row.insurance_payable_account = ChartOfAccount.objects.get(company=company, code="9410")
            row.save(update_fields=["insurance_payable_account"])
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(insurance_payable_account(company).code, "9410")

    def test_missing_link_and_missing_code_refuses_without_creating(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            insurance_payable_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2210").exists())

    def test_payroll_accounts_use_linked_account_and_create_nothing(self):
        from hr.services import _payroll_accounts

        company = self._company()
        self.assertEqual(_payroll_accounts(company)["insurance_payable"].code, "9410")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2210").exists())

    def test_insurance_balance_reads_the_linked_account(self):
        from hr.insurance_settlement import insurance_account_balance

        company = self._company()
        linked = ChartOfAccount.objects.get(company=company, code="9410")
        entry = JournalEntry.objects.create(
            company=company,
            branch=company.branches.filter(is_main=True).first(),
            entry_date=datetime.date.today(),
            description="ترحيل مرتب",
        )
        JournalLine.objects.create(entry=entry, account=linked, debit=0, credit=750)
        self.assertEqual(str(insurance_account_balance(company)), "750.00")

    def test_entity_dues_read_the_linked_account(self):
        from hr.services import payroll_entity_dues

        company = self._company()
        linked = ChartOfAccount.objects.get(company=company, code="9410")
        entry = JournalEntry.objects.create(
            company=company,
            branch=company.branches.filter(is_main=True).first(),
            entry_date=datetime.date.today(),
            description="ترحيل مرتب",
        )
        JournalLine.objects.create(entry=entry, account=linked, debit=0, credit=300)
        dues = payroll_entity_dues(company)
        self.assertEqual(dues["insurance"]["account_code"], "9410")
        self.assertEqual(dues["insurance"]["due"], "300.00")
