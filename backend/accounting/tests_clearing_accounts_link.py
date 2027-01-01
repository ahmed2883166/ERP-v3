"""القبض غير المصنّف (2190) والجارٍ بين الفروع (1900) من الربط.

الخزينة كانت تُنشئ 2190 في دليل الشركة للقبض غير المصنّف، والتحويل المخزني
وبين الأصول كانا يُنشئان 1900. الشركة هنا بدليل مختلف (2190←9219، 1900←9190).
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    inter_branch_clearing_account,
    seed_default_chart,
    unclassified_receipt_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name

RENAME = {"2190": "9219", "1900": "9190"}
FIELDS = {"unclassified_receipt_account": "9219", "inter_branch_clearing_account": "9190"}


class ClearingAccountsLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        for old, new in RENAME.items():
            # 1900 ليس في دليل البلد — يُنشأ عند أول تحويل بين فرعين.
            ChartOfAccount.objects.get_or_create(
                company=company,
                code=old,
                defaults={"name_ar": f"حساب {old}", "kind": ChartOfAccount.Kind.ASSET},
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
        self.assertEqual(unclassified_receipt_account(company).code, "9219")
        self.assertEqual(inter_branch_clearing_account(company).code, "9190")

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            unclassified_receipt_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2190").exists())

    def test_chart_seed_links_both_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(unclassified_receipt_account(company).code, "2190")
        self.assertEqual(inter_branch_clearing_account(company).code, "1900")
