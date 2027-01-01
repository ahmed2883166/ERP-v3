"""إيراد آخر (4200) وتأمين/ادخار أصحاب العربيات (2320/2321) من الربط.

الحقول موجودة في إعدادات المحاسبة، لكن مسارات اللوجستيك والمبيعات كانت
تستدعي الأكواد مباشرة أو تُنشئها في دليل الشركة. الشركة هنا بدليل مختلف
(4200←9420، 2320←9232، 2321←9231) والربط على الأكواد الجديدة.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    bank_income_account,
    owner_insurance_account,
    owner_savings_account,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"4200": "9420", "2320": "9232", "2321": "9231"}
FIELDS = {
    "bank_income_account": "9420",
    "owner_insurance_account": "9232",
    "owner_savings_account": "9231",
}


class OwnerAndBankIncomeLinkTests(TestCase):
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
        self.assertEqual(bank_income_account(company).code, "9420")
        self.assertEqual(owner_insurance_account(company).code, "9232")
        self.assertEqual(owner_savings_account(company).code, "9231")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            owner_savings_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2321").exists())

    def test_chart_seed_links_the_three_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(bank_income_account(company).code, "4200")
        self.assertEqual(owner_insurance_account(company).code, "2320")
        self.assertEqual(owner_savings_account(company).code, "2321")
