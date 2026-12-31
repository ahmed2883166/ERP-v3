"""فروق العملة المحققة (4710/5710): من الربط لا من كود محفور.

الحقلان موجودان في إعدادات المحاسبة منذ ورقة القرار ٣، وtreasury كان
يستخدمهما؛ مسارات المشتريات والعملة والطب وcheques والمقبوضات كانت
تستدعي الكود مباشرة أو تُنشئه في دليل الشركة. الشركة هنا بدليل مختلف
(4710 ← 9471، 5710 ← 9571) والربط على الحسابين الجديدين.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, linked_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class RealizedFxLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="4710").update(code="9471")
        ChartOfAccount.objects.filter(company=company, code="5710").update(code="9571")
        row = accounting_settings(company)
        row.realized_fx_gain_account = ChartOfAccount.objects.get(company=company, code="9471")
        row.realized_fx_loss_account = ChartOfAccount.objects.get(company=company, code="9571")
        row.save(update_fields=["realized_fx_gain_account", "realized_fx_loss_account"])
        return company

    def test_linked_accounts_win_over_default_codes(self):
        company = self._company()
        self.assertEqual(linked_account(company, "realized_fx_gain_account").code, "9471")
        self.assertEqual(linked_account(company, "realized_fx_loss_account").code, "9571")

    def test_no_standard_fx_accounts_exist_in_the_chart(self):
        company = self._company()
        codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertNotIn("4710", codes)
        self.assertNotIn("5710", codes)

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="4710").update(code="9471")
        accounting_settings(company).__class__.objects.filter(company=company).update(realized_fx_gain_account=None)
        with self.assertRaises(ValueError):
            linked_account(company, "realized_fx_gain_account")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="4710").exists())
