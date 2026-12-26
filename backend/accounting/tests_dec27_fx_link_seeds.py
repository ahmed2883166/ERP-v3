"""بند متوسط ٦ — بذر روابط فروق العملة المحققة والإيرادات/الفروق البنكية.

شركة جديدة بدليلها الكامل (4710/5710/4200 موجودة) كانت ترفض أول تحويل
عملة لعملة: «حساب أرباح فروق عملة محققة غير مربوط»، وأول فائدة كشف بنك:
«حساب إيرادات/فروق بنكية غير مربوط» — رغم أن الحسابات موجودة، لأن
`seed_default_chart` ما كانش يبذر هذين الربطين (بعكس ضريبة المدخلات
والخصم من المنبع).

الحالات الثلاث المطلوبة: البذر يضبطها · لا يدوس على ربط اختاره المستخدم ·
شركة دليلها بلا هذه الحسابات تتخطى بلا فشل.
"""

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import get_account, seed_default_chart
from core.models import Company

from assets.tests_methods import make_company


class FxAndBankIncomeLinkSeedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.settings_row = AccountingSettings.objects.get(company=self.company)

    def test_seed_links_fx_and_bank_income_accounts(self):
        self.assertIsNotNone(self.settings_row.realized_fx_gain_account_id)
        self.assertIsNotNone(self.settings_row.realized_fx_loss_account_id)
        self.assertIsNotNone(self.settings_row.bank_income_account_id)
        self.assertEqual(self.settings_row.realized_fx_gain_account.code, "4710")
        self.assertEqual(self.settings_row.realized_fx_loss_account.code, "5710")
        self.assertEqual(self.settings_row.bank_income_account.code, "4200")

    def test_reseed_keeps_a_manually_chosen_link(self):
        custom = get_account(self.company, "4720")
        self.settings_row.bank_income_account = custom
        self.settings_row.save(update_fields=["bank_income_account"])

        seed_default_chart(self.company)

        self.settings_row.refresh_from_db()
        self.assertEqual(self.settings_row.bank_income_account_id, custom.pk)

    def test_company_chart_without_those_accounts_is_skipped_without_failing(self):
        """دليل بلا 4710/5710/4200 ولا 2125: البذر يتخطى ولا يرمي استثناءً.

        بلوك «مخصصات الإجازة وهامش الاعتماد» كان يقرأ `accounts[code]`
        مباشرة فيرمي KeyError على أي كود غائب.
        """
        from unittest import mock

        from accounting.models import ChartOfAccount

        bare = Company.objects.create(name="شركة بدليل ناقص", currency=self.company.currency)
        minimal = [
            ("1000", "النقدية بالصندوق", ChartOfAccount.Kind.ASSET),
            ("1260", "هامش الاعتماد", ChartOfAccount.Kind.ASSET),
            ("3000", "رأس المال", ChartOfAccount.Kind.EQUITY),
            ("6215", "مصروف إجازات", ChartOfAccount.Kind.EXPENSE),
        ]
        with mock.patch("countries.services.chart_for_seed", return_value=minimal):
            seed_default_chart(bare)

        row = AccountingSettings.objects.get(company=bare)
        self.assertIsNone(row.realized_fx_gain_account_id)
        self.assertIsNone(row.realized_fx_loss_account_id)
        self.assertIsNone(row.bank_income_account_id)
