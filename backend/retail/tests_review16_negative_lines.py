"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 8 (جانب البيع)."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product
from retail.tests import make_company


class NegativeSalesLineTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="NEG-S",
            purchase_price=10,
            sale_price=20,
            tax_rate=0,
        )
        self.today = str(datetime.date.today())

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
