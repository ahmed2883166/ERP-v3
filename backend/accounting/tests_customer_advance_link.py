"""حساب الدفعات المقدمة من العملاء: من الربط لا من كود 2140 المحفور.

شجرة الشركة هنا بأكواد مختلفة (2140 ← 9400). الربط يشير إلى 9400، فكل
مسار يقبض رصيد العميل الدائن (سلفة مقاولات، شيك مؤجل، مرتجع مبيعات) يجب
أن يقيّد على 9400، وألا يُنشئ 2140 في دليل الشركة إن غاب.
"""

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, customer_advance_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from django.test import TestCase


class CustomerAdvanceAccountLinkTests(TestCase):
    def _company(self, rename=True, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        if rename:
            ChartOfAccount.objects.filter(company=company, code="2140").update(code="9400")
        row = accounting_settings(company)
        if link:
            row.customer_advance_account = ChartOfAccount.objects.get(company=company, code="9400")
            row.save(update_fields=["customer_advance_account"])
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(customer_advance_account(company).code, "9400")

    def test_missing_link_and_missing_code_refuses_without_creating(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            customer_advance_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2140").exists())

    def test_contracting_advance_uses_linked_account_and_creates_nothing(self):
        from contracting.services import _accounts

        company = self._company()
        self.assertEqual(_accounts(company)["advance"].code, "9400")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2140").exists())

    def test_cheques_advance_ledger_uses_linked_account_and_creates_nothing(self):
        from cheques.post_dated import _advance_ledger_account

        company = self._company()
        self.assertEqual(_advance_ledger_account(company).code, "9400")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2140").exists())

    def test_unlinked_contracting_advance_refuses_instead_of_creating(self):
        from contracting.services import _accounts

        company = self._company(link=False)
        with self.assertRaises(ValueError):
            _accounts(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="2140").exists())
