"""حارس العملة في المقاولات: سعر الصرف 1 بصيغه الرقمية المختلفة."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.tests import make_company


class CurrencyGuardRateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, rate):
        return self.client.post(
            "/api/contracting/projects/",
            {"name": "برج سكني", "budget": "1000", "status": "ACTIVE", "exchange_rate": rate},
            format="json",
        )

    def test_unit_rate_in_every_numeric_form_is_accepted(self):
        for rate in ("1", "1.0", "1.00", "1.000", " 1 ", "01.00", "1.0000", 1, 1.0, Decimal("1")):
            with self.subTest(rate=rate):
                resp = self._post(rate)
                self.assertEqual(resp.status_code, 201, f"{rate!r}: {resp.content}")

    def test_rate_other_than_one_is_still_rejected(self):
        for rate in ("1.5", "2", "0.99", "1.0001"):
            with self.subTest(rate=rate):
                resp = self._post(rate)
                self.assertEqual(resp.status_code, 400, f"{rate!r}: {resp.content}")
                self.assertIn("exchange_rate", resp.data)

    def test_non_numeric_rate_is_rejected_with_field_error(self):
        for rate in ("abc", "1,5"):
            with self.subTest(rate=rate):
                resp = self._post(rate)
                self.assertEqual(resp.status_code, 400, f"{rate!r}: {resp.content}")
                self.assertIn("exchange_rate", resp.data)

    def test_company_currency_key_is_accepted(self):
        resp = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "برج سكني",
                "budget": "1000",
                "status": "ACTIVE",
                "currency": self.company.currency_id,
                "exchange_rate": "1.000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_other_currency_is_rejected(self):
        own_code = str(self.company.currency.code)
        foreign = "USD" if own_code != "USD" else "EUR"
        resp = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج سكني", "budget": "1000", "status": "ACTIVE", "currency": foreign},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("currency", resp.data)
