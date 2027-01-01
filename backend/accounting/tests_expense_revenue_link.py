"""المصروف العام (6000) والعمولات البنكية (6010) والإيراد الافتراضي (4000).

مسارات الخزينة والبنوك والمطاعم والمبيعات كانت تستدعي الأكواد مباشرة أو
تُنشئها في دليل الشركة. الشركة هنا بدليل مختلف (6000←9600، 6010←9601،
4000←9400) والربط على الأكواد الجديدة.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    bank_fees_account,
    default_revenue_account,
    general_expense_account,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name
from retail.accounts import resolve_product_accounts
from retail.models import Product

RENAME = {"6000": "9600", "6010": "9601", "4000": "9400"}
FIELDS = {
    "general_expense_account": "9600",
    "bank_fees_account": "9601",
    "default_revenue_account": "9400",
}


class ExpenseRevenueLinkTests(TestCase):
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
        self.assertEqual(general_expense_account(company).code, "9600")
        self.assertEqual(bank_fees_account(company).code, "9601")
        self.assertEqual(default_revenue_account(company).code, "9400")

    def test_product_without_revenue_account_uses_the_linked_default(self):
        company = self._company()
        product = Product.objects.create(
            company=company,
            name="صنف بلا إيراد",
            sku="REV1",
            purchase_price=Decimal("1"),
            sale_price=Decimal("2"),
            cost_method="FIFO",
        )
        accounts = resolve_product_accounts(company, product=product)
        self.assertEqual(accounts["revenue_account"].code, "9400")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            bank_fees_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="6010").exists())

    def test_chart_seed_links_all_three_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(general_expense_account(company).code, "6000")
        self.assertEqual(bank_fees_account(company).code, "6010")
        self.assertEqual(default_revenue_account(company).code, "4000")
