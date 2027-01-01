"""عهد الموظفين (1160) وعهد السائقين (1170) ودفعات أصحاب العربيات (1180).

مسارات مصروف الرحلة في الموارد البشرية ورد العهدة/الدفعة في اللوجستيك كانت
تستدعي الأكواد مباشرة أو تُنشئها في دليل الشركة. الشركة هنا بدليل مختلف
(1160←9160، 1170←9170، 1180←9180) والربط على الأكواد الجديدة.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    driver_custody_account,
    employee_custody_account,
    owner_advance_account,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"1160": "9160", "1170": "9170", "1180": "9180"}
FIELDS = {
    "employee_custody_account": "9160",
    "driver_custody_account": "9170",
    "owner_advance_account": "9180",
}


class CustodyAccountsLinkTests(TestCase):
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
        self.assertEqual(employee_custody_account(company).code, "9160")
        self.assertEqual(driver_custody_account(company).code, "9170")
        self.assertEqual(owner_advance_account(company).code, "9180")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            driver_custody_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1170").exists())

    def test_chart_seed_links_the_three_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(employee_custody_account(company).code, "1160")
        self.assertEqual(driver_custody_account(company).code, "1170")
        self.assertEqual(owner_advance_account(company).code, "1180")
