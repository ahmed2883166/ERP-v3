"""ربط الحسابات المحاسبية يُبذر مع الدليل الافتراضي.

قرار ١٩ ديسمبر ٢٠٢٦: شركة جديدة تبدأ قادرة على تسليم بوليصة وترحيل مصروف
رحلة بلا خطوة إعداد يدوية. الربط يُقرأ بالكود من دليل الشركة نفسه، فلا
يُنشأ حساب ولا تُعدَّل الشجرة، وربط اختاره المحاسب لا يُستبدل.
"""

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import seed_default_account_mappings, seed_default_chart
from core.services import create_company_with_setup
from django.test import TestCase


class DefaultAccountMappingSeedTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة ربط الحسابات")
        seed_default_chart(self.company)

    def settings_row(self):
        return AccountingSettings.objects.get(company=self.company)

    def test_chart_seed_links_the_transport_accounts(self):
        row = self.settings_row()
        self.assertEqual(row.unbilled_revenue_account.code, "4010")
        self.assertEqual(row.unbilled_receivable_account.code, "1230")
        self.assertEqual(row.transport_cost_account.code, "6100")
        self.assertEqual(row.owner_payable_account.code, "2000")
        self.assertEqual(row.accrued_expense_account.code, "2120")
        self.assertEqual(row.trip_expense_account.code, "6100")

    def test_accountant_choice_is_not_overwritten(self):
        custom = ChartOfAccount.objects.create(
            company=self.company,
            code="4999",
            name_ar="إيراد نقل خاص",
            kind=ChartOfAccount.Kind.REVENUE,
        )
        row = self.settings_row()
        row.unbilled_revenue_account = custom
        row.save(update_fields=["unbilled_revenue_account", "updated_at"])

        seed_default_account_mappings(self.company)

        row.refresh_from_db()
        self.assertEqual(row.unbilled_revenue_account_id, custom.pk)

    def test_missing_account_is_left_empty_and_no_account_is_created(self):
        AccountingSettings.objects.filter(company=self.company).update(unbilled_receivable_account=None)
        ChartOfAccount.objects.filter(company=self.company, code="1230").delete()

        changed = seed_default_account_mappings(self.company)

        row = self.settings_row()
        self.assertIsNone(row.unbilled_receivable_account_id)
        self.assertNotIn("unbilled_receivable_account", changed)
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="1230").exists())

    def test_account_with_wrong_kind_is_not_linked(self):
        # كود 2000 في دليل مخصص لطبيعة أخرى: لا يُربط كذمة صاحب عربية.
        ChartOfAccount.objects.filter(company=self.company, code="2000").update(kind=ChartOfAccount.Kind.ASSET)
        AccountingSettings.objects.filter(company=self.company).update(owner_payable_account=None)

        seed_default_account_mappings(self.company)

        self.assertIsNone(self.settings_row().owner_payable_account_id)
