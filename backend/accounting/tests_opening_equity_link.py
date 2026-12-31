"""الرصيد الافتتاحي (3100): من الربط لا من كود محفور.

الطرف المقابل لأرصدة العملاء والموردين والخزائن الافتتاحية، ولرصيد
الافتتاحي العام. الشركة هنا بدليل مختلف (3100 ← 9310) والربط عليه.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import accounting_settings, opening_equity_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.services import create_customer_with_opening


class OpeningEquityAccountLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        ChartOfAccount.objects.filter(company=company, code="3100").update(code="9310")
        if link:
            row = accounting_settings(company)
            row.opening_equity_account = ChartOfAccount.objects.get(company=company, code="9310")
            row.save(update_fields=["opening_equity_account"])
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(opening_equity_account=None)
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(opening_equity_account(company).code, "9310")

    def test_customer_opening_balance_posts_to_the_linked_account(self):
        company = self._company()
        create_customer_with_opening(company=company, name="عميل افتتاحي", opening_balance=Decimal("500"))
        entry = JournalEntry.objects.filter(company=company).first()
        self.assertIsNotNone(entry)
        codes = {line.account.code for line in entry.lines.all()}
        self.assertIn("9310", codes)
        self.assertNotIn("3100", codes)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="3100").exists())

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            opening_equity_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="3100").exists())

    def test_chart_seed_links_the_account_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        self.assertEqual(opening_equity_account(company).code, "3100")
