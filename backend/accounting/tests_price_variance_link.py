"""فروق سعر/تكلفة الشراء (5100): من الربط لا من كود محفور.

فرق سعر الفاتورة عن تكلفة الاستلام، والفرق المعياري في طريقة STD، والفرق
في التوريد والتصدير وتكلفة البيع كانت تستدعي 5100 مباشرة أو تُنشئه في دليل
الشركة. الشركة هنا بدليل مختلف (5100 ← 9510) والربط على الحساب الجديد.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, price_variance_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class PriceVarianceAccountLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="5100").update(code="9510")
        row = accounting_settings(company)
        if link:
            row.price_variance_account = ChartOfAccount.objects.get(company=company, code="9510")
            row.save(update_fields=["price_variance_account"])
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(price_variance_account=None)
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(price_variance_account(company).code, "9510")

    def test_no_standard_code_in_the_chart(self):
        company = self._company()
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="5100").exists())

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            price_variance_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="5100").exists())

    def test_chart_seed_links_the_account_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(price_variance_account(company).code, "5100")
