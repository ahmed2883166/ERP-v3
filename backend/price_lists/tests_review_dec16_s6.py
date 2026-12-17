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
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_module(cls.company, "price_lists")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.branch)
        cls.price_list = PriceList.objects.create(company=cls.company, name="قائمة", kind="SALE")
        cls.product = Product.objects.create(
            company=cls.company, name="منتج", sku="SKU-1", sale_price=Decimal("10"), purchase_price=Decimal("8")
        )
        cls.url = f"/api/price_lists/price-lists/{cls.price_list.pk}/lines/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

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

    @classmethod
    def setUpTestData(cls):
        from partners.models import Customer

        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_module(cls.company, "price_lists")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.branch)
        cls.price_list = PriceList.objects.create(company=cls.company, name="قائمة مربوطة", kind="SALE")
        Customer.objects.create(company=cls.company, name="عميل مربوط", price_list=cls.price_list)

    def setUp(self):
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
