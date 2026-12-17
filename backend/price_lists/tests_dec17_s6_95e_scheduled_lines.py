"""مراجعة 16 ديسمبر — البند ٩٥هـ: فحص تكرار بند قائمة الأسعار يجب أن يمشي
بنفس مفتاح قيد الموديل (منتج، حد أدنى، تاريخ سريان).

بند مجدول ثانٍ لنفس المنتج والحد الأدنى **بتاريخ سريان مختلف** مسموح في
الموديل (سعر لاحق)، وكان الـview يرفضه لأنه يفحص (منتج، حد أدنى) فقط.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from price_lists.models import PriceList
from retail.models import Product
from retail.tests import make_company


class ScheduledPriceLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="S1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.plist = PriceList.objects.create(company=cls.company, name="بيع", kind=PriceList.Kind.SALE)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _add(self, price, valid_from, min_quantity="1"):
        return self.client.post(
            f"/api/price_lists/price-lists/{self.plist.pk}/lines/",
            {
                "product": self.product.pk,
                "price": price,
                "min_quantity": min_quantity,
                "valid_from": valid_from,
            },
            format="json",
        )

    def test_two_scheduled_lines_with_different_dates_are_allowed(self):
        first = self._add("30", "2027-01-01")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._add("35", "2027-06-01")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(self.plist.lines.count(), 2)

    def test_same_product_min_quantity_and_date_is_refused(self):
        self.assertEqual(self._add("30", "2027-01-01").status_code, 201)
        duplicate = self._add("31", "2027-01-01")
        self.assertEqual(duplicate.status_code, 400, duplicate.content)
        self.assertEqual(self.plist.lines.count(), 1)
