"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 8:
بنود بقيم سالبة في عرض/أمر بيع وشراء وRFQ (كانت تنهار 500 أو تُعتمد بإجمالي سالب).
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.tests import make_company
from retail.models import Product


class NegativePurchaseLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="NEG-1",
            purchase_price=50,
            sale_price=100,
            tax_rate=0,
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_negative_purchase_order_quantity_rejected(self):
        response = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "-5", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_negative_rfq_quantity_rejected(self):
        response = self.client.post(
            "/api/purchasing/rfqs/",
            {
                "branch": self.branch.pk,
                "rfq_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "-1"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
