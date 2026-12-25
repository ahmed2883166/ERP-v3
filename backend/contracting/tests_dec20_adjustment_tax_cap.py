"""بند متوسط — نسبة ضريبة بند الإضافة/الخصم بين 0 و100.

كانت النسبة بلا حد أعلى: 150% أو 500% تُقبل وتنفخ فاتورة العميل، بينما كل
نسب الضريبة الأخرى في البرنامج محدودة بـ100.
"""

from decimal import Decimal as D

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening

from .models import ContractingInvoiceAdjustmentItem
from .tests import make_company


class AdjustmentTaxRateCapTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, rate):
        return self.client.post(
            "/api/contracting/invoice-adjustment-items/",
            {
                "customer": self.customer.pk,
                "name": "نقل",
                "kind": "ADDITION",
                "calc_type": "FIXED",
                "value": "1000",
                "account": self._account(),
                "tax_rate": rate,
            },
            format="json",
        )

    def _account(self):
        from accounting.services import get_account

        # بند الإضافة يُقيَّد على حساب إيرادات (4xxx) لا أصول/مصروفات.
        return get_account(self.company, "4000").pk

    def test_a_rate_above_one_hundred_is_refused_by_the_api(self):
        resp = self._post("150")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_rate", resp.data)

    def test_a_hundred_percent_is_accepted(self):
        resp = self._post("100")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_the_database_refuses_a_rate_above_one_hundred(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ContractingInvoiceAdjustmentItem.objects.create(
                company=self.company,
                customer=self.customer,
                name="بند",
                kind="ADDITION",
                calc_type="FIXED",
                value=D("100"),
                account_id=self._account(),
                tax_rate=D("150"),
            )
