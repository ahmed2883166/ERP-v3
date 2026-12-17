"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 8 (جانب البيع)."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product
from retail.tests import make_company


class NegativeSalesLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="NEG-S",
            purchase_price=10,
            sale_price=20,
            tax_rate=0,
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_negative_order_line_quantity_is_400(self):
        response = self.client.post(
            "/api/retail/orders/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "-3", "unit_price": "20", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_negative_quotation_unit_price_is_400(self):
        response = self.client.post(
            "/api/retail/quotations/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "-20", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
