"""مراجعة 14/12 — الدفعة 5: سعر مجدول لاحق لنفس المنتج والحد الأدنى."""

from decimal import Decimal

from django.test import TestCase

from price_lists.models import PriceList, PriceListLine
from retail.models import Product
from modules.tests import make_company


class ScheduledPriceLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.list = PriceList.objects.create(company=cls.company, name="قائمة البيع")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="PL-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
        )

    def test_scheduled_price_can_be_added_later(self):
        PriceListLine.objects.create(
            price_list=self.list, product=self.product, price=Decimal("20"), min_quantity=Decimal("1")
        )
        scheduled = PriceListLine.objects.create(
            price_list=self.list,
            product=self.product,
            price=Decimal("18"),
            min_quantity=Decimal("1"),
            valid_from="2026-06-01",
        )
        self.assertIsNotNone(scheduled.pk)
        self.assertEqual(
            PriceListLine.objects.filter(price_list=self.list, product=self.product, min_quantity=Decimal("1")).count(),
            2,
        )
