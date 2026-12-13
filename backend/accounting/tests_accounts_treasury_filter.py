"""UX-1: قائمة حساب الدليل في شاشة حساب الخزينة = النقدية والبنوك فقط."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import TREASURY_ACCOUNT_CODES
from retail.tests import make_company


class TreasuryAccountsFilterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _codes(self, **params):
        response = self.client.get("/api/accounting/accounts/", {"company": self.company.pk, **params})
        self.assertEqual(response.status_code, 200, response.content)
        return {row["code"] for row in response.json()}

    def test_treasury_filter_returns_cash_and_bank_only(self):
        codes = self._codes(treasury="1")
        self.assertEqual(codes, set(TREASURY_ACCOUNT_CODES))
        self.assertNotIn("1100", codes)  # العملاء — أصل وليس نقدية

    def test_unfiltered_list_still_has_all_accounts(self):
        codes = self._codes()
        self.assertIn("1100", codes)
        self.assertIn("1000", codes)
        self.assertTrue(len(codes) > len(TREASURY_ACCOUNT_CODES))
