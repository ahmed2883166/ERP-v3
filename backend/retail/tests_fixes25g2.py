"""fixes25 G2: تشغيلة بند الجرد يجب أن تخص المنتج المختار."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, ProductBatch, StockCountLine, StockCountSession
from retail.tests import make_company


class Fixes25G2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product_a = Product.objects.create(
            company=cls.company, name="أ", sku="G2-A", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )
        cls.product_b = Product.objects.create(
            company=cls.company, name="ب", sku="G2-B", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )
        cls.batch_b = ProductBatch.objects.create(
            company=cls.company, branch=cls.branch, product=cls.product_b, batch_number="B-1"
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_nested_line_batch_of_other_product_rejected(self):
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product_a.pk, "batch": self.batch_b.pk}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(StockCountLine.objects.count(), 0)
        self.assertEqual(StockCountSession.objects.count(), 0)

    def test_products_list_batch_of_other_product_rejected(self):
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "products": [{"product": self.product_a.pk, "batch": self.batch_b.pk}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(StockCountLine.objects.count(), 0)

    def test_add_line_batch_of_other_product_rejected_and_matching_passes(self):
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {"branch": self.branch.pk, "count_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/lines/",
            {"product": self.product_a.pk, "batch": self.batch_b.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(StockCountLine.objects.count(), 0)
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/lines/",
            {"product": self.product_b.pk, "batch": self.batch_b.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(StockCountLine.objects.count(), 1)
