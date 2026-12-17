"""اختبارات الحزمة (ب): قوائم الأسعار — حلّ السعر + الافتراضية + الحد الأدنى."""

import datetime
from decimal import Decimal

from django.test import TestCase

from modules.services import activate_module, deactivate_module
from price_lists.models import PriceList, PriceListLine
from price_lists.services import price_from_list, resolve_price
from retail.models import Product
from retail.tests import make_company


class PriceListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.sale_default = PriceList.objects.create(
            company=cls.company,
            name="بيع افتراضية",
            kind=PriceList.Kind.SALE,
            is_default=True,
        )
        PriceListLine.objects.create(
            price_list=cls.sale_default,
            product=cls.product,
            price=Decimal("90"),
        )

    def test_default_list_resolves(self):
        price = resolve_price(company=self.company, kind="SALE", product=self.product)
        self.assertEqual(price, Decimal("90"))

    def test_explicit_list_beats_default(self):
        special = PriceList.objects.create(
            company=self.company,
            name="عرض خاص",
            kind=PriceList.Kind.SALE,
        )
        PriceListLine.objects.create(price_list=special, product=self.product, price=Decimal("80"))
        price = resolve_price(company=self.company, kind="SALE", product=self.product, price_list=special)
        self.assertEqual(price, Decimal("80"))

    def test_partner_list_beats_default(self):
        from partners.services import create_customer_with_opening

        partner_list = PriceList.objects.create(
            company=self.company,
            name="أسعار العميل",
            kind=PriceList.Kind.SALE,
        )
        PriceListLine.objects.create(price_list=partner_list, product=self.product, price=Decimal("85"))
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        customer.price_list = partner_list
        customer.save()
        price = resolve_price(company=self.company, kind="SALE", product=self.product, partner=customer)
        self.assertEqual(price, Decimal("85"))

    def test_min_quantity_tier(self):
        PriceListLine.objects.create(
            price_list=self.sale_default,
            product=self.product,
            price=Decimal("70"),
            min_quantity=Decimal("10"),
        )
        self.assertEqual(price_from_list(self.sale_default, self.product, quantity=Decimal("5")), Decimal("90"))
        self.assertEqual(price_from_list(self.sale_default, self.product, quantity=Decimal("10")), Decimal("70"))

    def test_expired_line_ignored(self):
        old = PriceList.objects.create(
            company=self.company,
            name="قديمة",
            kind=PriceList.Kind.SALE,
        )
        PriceListLine.objects.create(
            price_list=old,
            product=self.product,
            price=Decimal("10"),
            valid_from=datetime.date(2020, 1, 1),
            valid_to=datetime.date(2020, 12, 31),
        )
        self.assertIsNone(price_from_list(old, self.product, on_date=datetime.date.today()))
        # والقائمة المنتهية لا تحجب الافتراضية
        self.assertEqual(
            resolve_price(company=self.company, kind="SALE", product=self.product, price_list=old), Decimal("90")
        )

    def test_no_list_returns_none(self):
        other = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        self.assertIsNone(resolve_price(company=self.company, kind="SALE", product=other))

    def test_one_default_per_company_kind(self):
        """قيد فريد مشروط: افتراضية واحدة فقط لكل شركة ونوع."""
        from django.db import IntegrityError

        with self.assertRaises(IntegrityError):
            PriceList.objects.create(
                company=self.company,
                name="ثانية",
                kind=PriceList.Kind.SALE,
                is_default=True,
            )


class PriceListApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):

        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.plist = PriceList.objects.create(
            company=cls.company,
            name="بيع",
            kind=PriceList.Kind.SALE,
            is_default=True,
        )

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_add_and_delete_line_via_api(self):
        resp = self.client.post(
            f"/api/price_lists/price-lists/{self.plist.pk}/lines/",
            {"product": self.product.pk, "price": "88", "min_quantity": "1"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        line_id = resp.data["id"]
        resp = self.client.get(f"/api/price_lists/price-lists/{self.plist.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)
        resp = self.client.delete(f"/api/price_lists/price-lists/{self.plist.pk}/lines/{line_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        resp = self.client.get(f"/api/price_lists/price-lists/{self.plist.pk}/")
        self.assertEqual(resp.data["lines"], [])

    def _foreign_product(self):
        from core.services import create_company_with_setup

        other_company = create_company_with_setup(name="شركة أخرى")
        return Product.objects.create(
            company=other_company,
            name="صنف أجنبي",
            sku="F1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )

    def test_create_with_foreign_product_line_refused(self):
        foreign = self._foreign_product()
        resp = self.client.post(
            "/api/price_lists/price-lists/",
            {
                "name": "قائمة ملوثة",
                "kind": "SALE",
                "lines": [{"product": foreign.pk, "price": "15", "min_quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PriceList.objects.filter(name="قائمة ملوثة").exists())
        self.assertEqual(PriceListLine.objects.filter(product=foreign).count(), 0)

    def test_update_with_foreign_product_line_refused(self):
        foreign = self._foreign_product()
        PriceListLine.objects.create(price_list=self.plist, product=self.product, price=Decimal("90"))
        resp = self.client.patch(
            f"/api/price_lists/price-lists/{self.plist.pk}/",
            {"lines": [{"product": foreign.pk, "price": "15", "min_quantity": "1"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        lines = list(self.plist.lines.all())
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].product_id, self.product.pk)
        self.assertEqual(lines[0].price, Decimal("90"))

    def test_disabling_module_stops_default_explicit_and_partner_pricing(self):
        from partners.models import Customer

        PriceListLine.objects.create(price_list=self.plist, product=self.product, price=Decimal("33"))
        customer = Customer.objects.create(company=self.company, name="عميل بقائمة", price_list=self.plist)
        pricing = {"company": self.company, "kind": "SALE", "product": self.product}
        self.assertEqual(resolve_price(**pricing), Decimal("33"))

        deactivate_module(self.company, "price_lists")
        self.assertEqual(self.client.get("/api/price_lists/price-lists/").status_code, 403)
        for source in ({}, {"price_list": self.plist}, {"partner": customer}):
            with self.subTest(source=source):
                self.assertIsNone(resolve_price(**pricing, **source))

        activate_module(self.company, "price_lists")
        self.assertEqual(resolve_price(**pricing), Decimal("33"))

    def test_resolve_endpoint(self):
        PriceListLine.objects.create(price_list=self.plist, product=self.product, price=Decimal("77"))
        resp = self.client.get(f"/api/price_lists/price-lists/resolve/?kind=SALE&product={self.product.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        # الأسعار تُرجع كسلاسل عشرية بخانتين (اتفاق واجهات المال في البرنامج)
        self.assertEqual(resp.data["price"], "77.00")
        # منتج بلا بند في أي قائمة → price null + سعر المنتج كاحتياطي
        other = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        resp = self.client.get(f"/api/price_lists/price-lists/resolve/?kind=SALE&product={other.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["price"])
        self.assertEqual(resp.data["fallback_price"], "20.00")


class ResolvePriceForInvoiceScreenTests(TestCase):
    """INV-01: شاشة الفاتورة تسأل الخادم عن السعر بلا قائمة صريحة.

    الشاشة كانت تعرض سعر المنتج وحده متى لم تُختر قائمة أسعار، بينما
    الخادم يحلّ من قائمة العميل ثم الافتراضية — فيختلف المعروض عن
    السعر المتفق عليه. الحلّ: الواجهة تستدعي هذا المسار بلا price_list
    وبمعرّف العميل، فيرجع نفس السعر الذي يحسبه الترحيل.
    """

    @classmethod
    def setUpTestData(cls):
        from partners.models import Customer

        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف خاص",
            sku="SP1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.default_list = PriceList.objects.create(
            company=cls.company,
            name="بيع افتراضية",
            kind=PriceList.Kind.SALE,
            is_default=True,
        )
        PriceListLine.objects.create(price_list=cls.default_list, product=cls.product, price=Decimal("90"))
        cls.customer_list = PriceList.objects.create(
            company=cls.company,
            name="قائمة العميل",
            kind=PriceList.Kind.SALE,
        )
        PriceListLine.objects.create(price_list=cls.customer_list, product=cls.product, price=Decimal("75"))
        cls.customer = Customer.objects.create(
            company=cls.company,
            name="عميل بسعر خاص",
            price_list=cls.customer_list,
        )

    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _resolve(self, query):
        return self.client.get(f"/api/price_lists/price-lists/resolve/?kind=SALE&product={self.product.pk}&{query}")

    def test_resolve_without_price_list_uses_the_customer_list(self):
        resp = self._resolve(f"partner={self.customer.pk}&partner_kind=customer")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["price"], "75.00")

    def test_resolve_without_price_list_or_partner_uses_the_default_list(self):
        resp = self._resolve("")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["price"], "90.00")

    def test_explicit_price_list_still_wins_over_the_customer_list(self):
        resp = self._resolve(f"price_list={self.default_list.pk}&partner={self.customer.pk}&partner_kind=customer")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["price"], "90.00")
