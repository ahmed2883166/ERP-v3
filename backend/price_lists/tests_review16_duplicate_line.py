"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 12:
بند قائمة أسعار مكرر (نفس المنتج والحد الأدنى) كان يرد 500 (IntegrityError).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from price_lists.models import PriceList
from retail.models import Product
from retail.tests import make_company


class DuplicatePriceListLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="PL-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.price_list = PriceList.objects.create(company=cls.company, name="بيع 2026", kind="SALE")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_duplicate_line_is_400_not_500(self):
        body = {"product": self.product.pk, "price": "20", "min_quantity": "1"}
        first = self.client.post(f"/api/price_lists/price-lists/{self.price_list.pk}/lines/", body, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(f"/api/price_lists/price-lists/{self.price_list.pk}/lines/", body, format="json")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(self.price_list.lines.count(), 1)

    def test_different_min_quantity_is_allowed(self):
        self.client.post(
            f"/api/price_lists/price-lists/{self.price_list.pk}/lines/",
            {"product": self.product.pk, "price": "20", "min_quantity": "1"},
            format="json",
        )
        response = self.client.post(
            f"/api/price_lists/price-lists/{self.price_list.pk}/lines/",
            {"product": self.product.pk, "price": "18", "min_quantity": "10"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
