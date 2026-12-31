"""فروق العملة غير المحققة (4720/5720): من الربط لا من كود محفور.

إعادة تقييم أرصدة العملات في المشتريات والعملة والمرتجع كانت تستدعي
4720/5720 مباشرة أو تُنشئهما في دليل الشركة. الشركة هنا بدليل مختلف
(4720 ← 9472، 5720 ← 9572) والربط على الحسابين الجديدين.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    seed_default_chart,
    unrealized_fx_gain_account,
    unrealized_fx_loss_account,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name


class UnrealizedFxLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="4720").update(code="9472")
        ChartOfAccount.objects.filter(company=company, code="5720").update(code="9572")
        row = accounting_settings(company)
        if not link:
            accounting_settings(company).__class__.objects.filter(company=company).update(
                unrealized_fx_gain_account=None, unrealized_fx_loss_account=None
            )
        if link:
            row.unrealized_fx_gain_account = ChartOfAccount.objects.get(company=company, code="9472")
            row.unrealized_fx_loss_account = ChartOfAccount.objects.get(company=company, code="9572")
            row.save(update_fields=["unrealized_fx_gain_account", "unrealized_fx_loss_account"])
        return company

    def test_linked_accounts_win_over_default_codes(self):
        company = self._company()
        self.assertEqual(unrealized_fx_gain_account(company).code, "9472")
        self.assertEqual(unrealized_fx_loss_account(company).code, "9572")

    def test_no_standard_unrealized_accounts_in_the_chart(self):
        company = self._company()
        codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertNotIn("4720", codes)
        self.assertNotIn("5720", codes)

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            unrealized_fx_gain_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="4720").exists())

    def test_chart_seed_links_the_two_accounts_by_default(self):
        """شركة جديدة: البذر يربط 4720/5720 تلقائيًا فلا تُرفض أول إعادة تقييم."""
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(unrealized_fx_gain_account(company).code, "4720")
        self.assertEqual(unrealized_fx_loss_account(company).code, "5720")
