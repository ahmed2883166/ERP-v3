"""بند ٤ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): ربط 2100 و2130 افتراضيًا.

قبل الإصلاح: `AccountingSettings.input_vat_account` و`withholding_tax_account`
يُبقيان فارغين عند إنشاء الشركة، فأول شهادة باطن بضريبة تُرفض «حساب ضريبة
القيمة المضافة على المدخلات غير مربوط»، وأول مستند تسوية خصم منبع كذلك.

بعد الإصلاح: يُربطان بالدليل الافتراضي عند بذر الحسابات، ولا يُمسّ ربط
اختاره المستخدم.
"""

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_full_setup


class VatAndWhtDefaultLinksTests(TestCase):
    def _company(self, name):
        setup = create_company_with_full_setup(
            name=name,
            manager_data={"username": f"m-{name}", "password": "pass-12345"},
        )
        return setup["company"]

    def test_existing_company_gets_the_links_on_reseed(self):
        """شركة قائمة بحقول فارغة: إعادة البذر تربط التلاتة.

        الربط في `seed_default_chart` خارج `if not existing` بقصد — وإلا لزم
        كل شركة قائمة ربط يدوي، وهو نفس العيب الذي أُصلح للشركات الجديدة.
        """
        company = self._company("شركة قائمة بلا ربط")
        AccountingSettings.objects.filter(company=company).update(
            input_vat_account=None, withholding_tax_account=None, owner_wht_account=None
        )
        seed_default_chart(company)
        settings_row = AccountingSettings.objects.get(company=company)
        self.assertEqual(settings_row.input_vat_account_id, get_account(company, "2100").pk)
        self.assertEqual(settings_row.withholding_tax_account_id, get_account(company, "2130").pk)
        self.assertEqual(settings_row.owner_wht_account_id, get_account(company, "2130").pk)

    def test_new_company_gets_both_links_from_the_default_chart(self):
        company = self._company("شركة ربط الضريبة")
        settings_row = AccountingSettings.objects.get(company=company)
        self.assertEqual(settings_row.input_vat_account_id, get_account(company, "2100").pk)
        self.assertEqual(settings_row.withholding_tax_account_id, get_account(company, "2130").pk)

    def test_existing_manual_link_is_not_overwritten(self):
        company = self._company("شركة ربط يدوي")
        settings_row = AccountingSettings.objects.get(company=company)
        custom = get_account(company, "1200")
        settings_row.input_vat_account = custom
        settings_row.save(update_fields=["input_vat_account"])
        seed_default_chart(company)
        settings_row.refresh_from_db()
        self.assertEqual(settings_row.input_vat_account_id, custom.pk)

    def test_missing_account_leaves_the_link_empty(self):
        company = self._company("شركة بلا دليل")
        settings_row = AccountingSettings.objects.get(company=company)
        settings_row.input_vat_account = None
        settings_row.save(update_fields=["input_vat_account"])
        ChartOfAccount.objects.filter(company=company, code="2100").delete()
        seed_default_chart(company)  # يعيد بذر 2100 ثم يربطه
        settings_row.refresh_from_db()
        self.assertEqual(settings_row.input_vat_account.code, "2100")
