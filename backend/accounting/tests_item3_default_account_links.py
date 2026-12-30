"""بند ٣ من ورقة القرار: روابط فروق العملة ودخل البنك تُبذر لشركة جديدة.

كانت تُنشأ فارغة، فأول تسوية عملة محققة أو أول فائدة بنكية تقف برسالة
«الحساب غير مربوط» لحد ربط يدوي. والبذر لا يلمس ربطًا اختاره المستخدم.
"""

from django.test import TestCase

from accounting.services import accounting_settings, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class DefaultAccountLinksTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.settings_row = accounting_settings(self.company)

    def test_realized_fx_and_bank_income_are_linked_on_a_new_company(self):
        self.assertEqual(self.settings_row.realized_fx_gain_account.code, "4710")
        self.assertEqual(self.settings_row.realized_fx_loss_account.code, "5710")
        self.assertEqual(self.settings_row.bank_income_account.code, "4200")

    def test_existing_link_is_not_overwritten(self):
        from accounting.services import get_account

        other = get_account(self.company, "4100")
        self.settings_row.bank_income_account = other
        self.settings_row.save(update_fields=["bank_income_account"])
        seed_default_chart(self.company)
        self.settings_row.refresh_from_db()
        self.assertEqual(self.settings_row.bank_income_account_id, other.pk)
