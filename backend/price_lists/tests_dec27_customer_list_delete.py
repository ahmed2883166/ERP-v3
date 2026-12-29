"""بند متوسط ١٧ — حذف قائمة أسعار مخصّصة لعميل يمرّ بصمت.

القائمة المخصّصة للعميل تُعرَّف باتجاه واحد: `PriceList.customer` (القائمة
تحمل العميل). و`price_list_usage` كان يعدّ الروابط العكسية فقط
(`Customer.price_list` والمستندات)، فلا يرى التخصيص، فيمرّ الحذف بـ204
وتعود فواتير العميل القادمة للتسعير الافتراضي بلا إشعار.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from price_lists.models import PriceList, PriceListLine
from price_lists.services import price_list_usage
from retail.models import Product
from retail.tests import make_company

LISTS_URL = "/api/price_lists/price-lists/"


class CustomerPriceListDeleteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل قائمة", opening_balance=0)

    def _customer_list(self):
        price_list = PriceList.objects.create(
            company=self.company,
            name="قائمة العميل 85",
            kind=PriceList.Kind.SALE,
            customer=self.customer,
        )
        PriceListLine.objects.create(price_list=price_list, product=self.product, price=Decimal("85"))
        return price_list

    def test_deleting_a_customer_list_is_refused_with_the_link(self):
        price_list = self._customer_list()
        self.assertEqual(price_list_usage(price_list), {"تخصيص لعميل": 1})

        resp = self.client.delete(f"{LISTS_URL}{price_list.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخدمة", resp.data["detail"])
        self.assertTrue(PriceList.objects.filter(pk=price_list.pk).exists())

    def test_unused_general_list_can_still_be_deleted(self):
        """حرس ضد التراجع: قائمة عامة بلا روابط تُحذف عاديًا."""
        price_list = PriceList.objects.create(company=self.company, name="قائمة عامة", kind=PriceList.Kind.SALE)
        resp = self.client.delete(f"{LISTS_URL}{price_list.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(PriceList.objects.filter(pk=price_list.pk).exists())
