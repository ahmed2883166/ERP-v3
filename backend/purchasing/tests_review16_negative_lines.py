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
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="NEG-1",
            purchase_price=50,
            sale_price=100,
            tax_rate=0,
        )
        self.today = str(datetime.date.today())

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
