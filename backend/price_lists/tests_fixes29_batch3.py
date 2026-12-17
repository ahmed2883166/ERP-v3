"""fixes29 batch3: قوائم الأسعار — سعر/حد أدنى صالحان، تواريخ متسقة، كمية صفر، وتحديث بلا فقد معرّفات."""

from decimal import Decimal

from django.test import RequestFactory, TestCase

from price_lists.models import PriceList, PriceListLine
from price_lists.serializers import PriceListLineSerializer, PriceListSerializer
from price_lists.services import price_from_list
from retail.models import Product
from retail.tests import make_company


class PriceListValidationTests(TestCase):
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
        cls.list = PriceList.objects.create(company=cls.company, name="قائمة", kind=PriceList.Kind.SALE)

    def _request(self):
        request = RequestFactory().post("/api/price_lists/lists/")
        request.user = self.user
        return request

    def _line_serializer(self, **overrides):
        data = {"product": self.product.pk, "price": "100", "min_quantity": "1"}
        data.update(overrides)
        return PriceListLineSerializer(data=data, context={"request": self._request()})

    def test_negative_price_refused(self):
        serializer = self._line_serializer(price="-5")
        self.assertFalse(serializer.is_valid())
        self.assertIn("price", serializer.errors)

    def test_zero_min_quantity_refused(self):
        serializer = self._line_serializer(min_quantity="0")
        self.assertFalse(serializer.is_valid())
        self.assertIn("min_quantity", serializer.errors)

    def test_valid_line_accepted(self):
        serializer = self._line_serializer(price="0", min_quantity="0.5")
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_line_valid_to_before_valid_from_refused(self):
        serializer = self._line_serializer(valid_from="2026-03-01", valid_to="2026-02-01")
        self.assertFalse(serializer.is_valid())
        self.assertIn("valid_to", serializer.errors)

    def test_list_valid_to_before_valid_from_refused(self):
        serializer = PriceListSerializer(
            data={
                "name": "قائمة",
                "kind": PriceList.Kind.SALE,
                "valid_from": "2026-03-01",
                "valid_to": "2026-02-01",
            },
            context={"request": self._request()},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("valid_to", serializer.errors)

    def test_update_keeps_existing_line_ids(self):
        line = PriceListLine.objects.create(price_list=self.list, product=self.product, price=Decimal("100"))
        serializer = PriceListSerializer(
            instance=self.list,
            data={
                "name": "قائمة محدثة",
                "kind": PriceList.Kind.SALE,
                "lines": [{"product": self.product.pk, "price": "120", "min_quantity": "1"}],
            },
            partial=True,
            context={"request": self._request()},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        line.refresh_from_db()
        self.assertEqual(line.price, Decimal("120"))
        self.assertEqual(PriceListLine.objects.filter(price_list=self.list).count(), 1)


class PriceResolutionQuantityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="PL-2",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.list = PriceList.objects.create(company=cls.company, name="قائمة", kind=PriceList.Kind.SALE)
        PriceListLine.objects.create(
            price_list=cls.list, product=cls.product, price=Decimal("100"), min_quantity=Decimal("1")
        )
        PriceListLine.objects.create(
            price_list=cls.list, product=cls.product, price=Decimal("90"), min_quantity=Decimal("10")
        )

    def test_quantity_zero_uses_the_zero_band_not_one(self):
        # كمية صفر كانت تُقرأ كأنها 1 فتختار بند الحد الأدنى 1؛ الآن
        # تُقرأ صفرًا فلا ينطبق أي بند (الحد الأدنى لا يكون صفرًا).
        self.assertIsNone(price_from_list(self.list, self.product, quantity=Decimal("0")))
        self.assertEqual(price_from_list(self.list, self.product, quantity=None), Decimal("100"))
        self.assertEqual(price_from_list(self.list, self.product, quantity=Decimal("10")), Decimal("90"))


class SetDefaultLockTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.lists = [
            PriceList.objects.create(company=self.company, name=f"قائمة {i}", kind=PriceList.Kind.SALE)
            for i in range(3)
        ]

    def test_set_default_leaves_one_default(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        for price_list in self.lists:
            resp = client.post(f"/api/price_lists/price-lists/{price_list.pk}/set-default/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertEqual(
                PriceList.objects.filter(company=self.company, kind=PriceList.Kind.SALE, is_default=True).count(), 1
            )
