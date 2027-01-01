"""أدوار متفرقة: 1140، 3200، 4100، 5300، 2220، 5990 من الربط.

خصم المنبع المدين، الأرباح المرحلة، إيراد الخدمات، الخدمات المشتراة، الزكاة
المستحقة، وفروق التسوية الضريبية — كلها كانت أكوادًا محفورة أو تُنشأ في
دليل الشركة. الشركة هنا بدليل مختلف لكل كود والربط عليه.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    purchased_services_account,
    retained_earnings_account,
    seed_default_chart,
    services_revenue_account,
    tax_settlement_difference_account,
    wht_receivable_account,
    zakat_payable_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"1140": "9140", "3200": "9320", "4100": "9410", "5300": "9530", "2220": "9222", "5990": "9599"}
FIELDS = {
    "wht_receivable_account": "9140",
    "retained_earnings_account": "9320",
    "services_revenue_account": "9410",
    "purchased_services_account": "9530",
    "zakat_payable_account": "9222",
    "tax_settlement_difference_account": "9599",
}


class ScatteredAccountsLinkTests(TestCase):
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
        self.assertEqual(wht_receivable_account(company).code, "9140")
        self.assertEqual(retained_earnings_account(company).code, "9320")
        self.assertEqual(services_revenue_account(company).code, "9410")
        self.assertEqual(purchased_services_account(company).code, "9530")
        self.assertEqual(zakat_payable_account(company).code, "9222")
        self.assertEqual(tax_settlement_difference_account(company).code, "9599")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            wht_receivable_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1140").exists())

    def test_chart_seed_links_what_exists_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(wht_receivable_account(company).code, "1140")
        self.assertEqual(retained_earnings_account(company).code, "3200")
