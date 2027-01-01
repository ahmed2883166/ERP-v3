"""فروق الجرد (5790 نقدية / 5200 مخزون): من الربط لا من كود محفور.

إقفال الخزينة والعهدة وفروق جرد المخزون وإهلاك الأصول كانت تستدعي الكودين
مباشرة أو تُنشئهما في دليل الشركة. الشركة هنا بدليل مختلف (5790←9579،
5200←9520) والربط على الحسابين الجديدين.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    cash_count_variance_account,
    seed_default_chart,
    stock_count_variance_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"5790": "9579", "5200": "9520"}
FIELDS = {"cash_count_variance_account": "9579", "stock_count_variance_account": "9520"}


class CountVarianceLinkTests(TestCase):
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
        self.assertEqual(cash_count_variance_account(company).code, "9579")
        self.assertEqual(stock_count_variance_account(company).code, "9520")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            cash_count_variance_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="5790").exists())

    def test_chart_seed_links_both_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(cash_count_variance_account(company).code, "5790")
        self.assertEqual(stock_count_variance_account(company).code, "5200")
