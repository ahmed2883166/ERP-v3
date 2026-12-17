"""مراجعة 16 ديسمبر — القسم 6، البند 23هـ (95هـ): `add_line` كان يرفض
بندًا مجدولًا ثانيًا لنفس المنتج والحد الأدنى لأنه يفحص التكرار بلا
`valid_from`، رغم أن قيد الموديل يميّز بالتاريخ (سعر لاحق للمنتج نفسه).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules, activate_module
from permissions.services import assign_role, seed_default_roles
from price_lists.models import PriceList
from retail.models import Product


class ScheduledPriceLineTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_module(self.company, "price_lists")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.price_list = PriceList.objects.create(company=self.company, name="قائمة", kind="SALE")
        self.product = Product.objects.create(
            company=self.company, name="منتج", sku="SKU-1", sale_price=Decimal("10"), purchase_price=Decimal("8")
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.url = f"/api/price_lists/price-lists/{self.price_list.pk}/lines/"

    def _add(self, price, valid_from=None):
        payload = {"product": self.product.pk, "price": price}
        if valid_from is not None:
            payload["valid_from"] = valid_from
        return self.client.post(self.url, payload, format="json")

    def test_second_scheduled_line_for_the_same_product_is_accepted(self):
        first = self._add("10.00", "2027-01-01")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._add("12.00", "2027-06-01")
        self.assertEqual(second.status_code, 201, second.content)

    def test_duplicate_on_the_same_start_date_is_still_rejected(self):
        self.assertEqual(self._add("10.00", "2027-01-01").status_code, 201)
        dup = self._add("11.00", "2027-01-01")
        self.assertEqual(dup.status_code, 400, dup.content)


class PriceListDeleteGuardTests(TestCase):
    """القسم 6، البند 23و (95و): حذف قائمة أسعار مربوطة كان يفكّ الربط
    SET_NULL بصمت (شركاء/فواتير/أوامر) فتتغيّر أسعارها بلا إشعار."""

    def setUp(self):
        from partners.models import Customer

        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_module(self.company, "price_lists")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.price_list = PriceList.objects.create(company=self.company, name="قائمة مربوطة", kind="SALE")
        Customer.objects.create(company=self.company, name="عميل مربوط", price_list=self.price_list)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_deleting_a_linked_price_list_is_refused(self):
        resp = self.client.delete(f"/api/price_lists/price-lists/{self.price_list.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(PriceList.objects.filter(pk=self.price_list.pk).exists())
        self.assertIn("usage", resp.data)

    def test_deleting_an_unused_price_list_still_works(self):
        free = PriceList.objects.create(company=self.company, name="قائمة حرة", kind="SALE")
        resp = self.client.delete(f"/api/price_lists/price-lists/{free.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(PriceList.objects.filter(pk=free.pk).exists())
