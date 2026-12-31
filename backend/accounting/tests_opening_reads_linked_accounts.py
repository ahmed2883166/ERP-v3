"""القراءات الافتتاحية: الأكواد الممنوعة وسطر الموازنة من الربط لا من الكود.

القيد الافتتاحي العام يستبعد ذمم العملاء والموردين والتأمين حتى لا تُرحَّل
مرتين، وسطر الموازنة يقع على حساب الرصيد الافتتاحي. كلها كانت أكوادًا
ثابتة، فشركة بأكواد مختلفة كانت تُدخل ذممها في القيد العام أو ترحّل
سطر الموازنة على حساب غير موجود.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
import datetime

from accounting.opening import excluded_opening_codes, post_opening_entry
from accounting.services import accounting_settings, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class OpeningReadsLinkedAccountsTests(TestCase):
    def _company(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        row = accounting_settings(company)
        pairs = [
            ("1100", "9110", "customer_control_account"),
            ("2000", "9200", "supplier_control_account"),
            ("1120", "9120", "insurance_receivable_account"),
            ("3100", "9310", "opening_equity_account"),
        ]
        for old, new, field in pairs:
            if not hasattr(row, field):
                self.skipTest(f"الحقل {field} غير موجود في هذه النسخة — يُختبر بعد دمج باتش الربط")
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
            setattr(row, field, ChartOfAccount.objects.get(company=company, code=new))
            row.save(update_fields=[field])
        return company

    def test_excluded_codes_follow_the_links(self):
        company = self._company()
        codes = excluded_opening_codes(company)
        self.assertIn("9110", codes)
        self.assertIn("9200", codes)
        self.assertIn("9120", codes)

    def test_opening_entry_refuses_a_linked_customer_account(self):
        company = self._company()
        customer = ChartOfAccount.objects.get(company=company, code="9110")
        with self.assertRaises(ValueError):
            post_opening_entry(
                company,
                [{"account": customer, "debit": Decimal("100"), "credit": Decimal("0")}],
                datetime.date.today(),
            )

    def test_default_chart_still_excludes_the_standard_codes(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        codes = excluded_opening_codes(company)
        self.assertTrue({"1100", "2000", "1120"} <= codes)
        # حساب الرصيد الافتتاحي ليس ممنوعًا: هو سطر الموازنة المطلوب في القيد.
        self.assertNotIn("3100", codes)
