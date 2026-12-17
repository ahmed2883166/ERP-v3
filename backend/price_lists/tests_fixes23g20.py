"""fixes23 G20: صلاحية قائمة الأسعار الأم (valid_from/valid_to).

قائمة انتهت في 30 نوفمبر لا تُسعّر فاتورة 8 ديسمبر ولو كان بند
المنتج بلا تاريخ انتهاء — كان الفحص على البند فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from price_lists.models import PriceList, PriceListLine
from price_lists.services import price_from_list, resolve_price
from retail.models import Product
from retail.tests import make_company


class ParentListValidityTests(TestCase):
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

    def _list(self, name, price, **kwargs):
        plist = PriceList.objects.create(
            company=self.company,
            name=name,
            kind=PriceList.Kind.SALE,
            **kwargs,
        )
        # البند بلا أي تاريخ صلاحية — العزل على القائمة الأم وحدها.
        PriceListLine.objects.create(price_list=plist, product=self.product, price=price)
        return plist

    def test_expired_parent_list_does_not_price_later_invoice(self):
        expired = self._list(
            "منتهية",
            Decimal("10"),
            valid_from=datetime.date(2025, 1, 1),
            valid_to=datetime.date(2025, 11, 30),
        )
        invoice_date = datetime.date(2025, 12, 8)
        self.assertIsNone(price_from_list(expired, self.product, on_date=invoice_date))
        # ولا تحجب الافتراضية الصالحة عند الحلّ.
        self.assertEqual(
            resolve_price(
                company=self.company,
                kind="SALE",
                product=self.product,
                price_list=expired,
                on_date=invoice_date,
            ),
            Decimal("90"),
        )

    def test_not_yet_valid_parent_list_ignored(self):
        future = self._list(
            "قادمة",
            Decimal("10"),
            valid_from=datetime.date(2026, 1, 1),
        )
        self.assertIsNone(price_from_list(future, self.product, on_date=datetime.date(2025, 12, 8)))
        self.assertEqual(
            resolve_price(
                company=self.company,
                kind="SALE",
                product=self.product,
                price_list=future,
                on_date=datetime.date(2025, 12, 8),
            ),
            Decimal("90"),
        )

    def test_parent_validity_boundaries_inclusive(self):
        plist = self._list(
            "محددة",
            Decimal("80"),
            valid_from=datetime.date(2025, 11, 1),
            valid_to=datetime.date(2025, 11, 30),
        )
        self.assertEqual(
            price_from_list(plist, self.product, on_date=datetime.date(2025, 11, 1)),
            Decimal("80"),
        )
        self.assertEqual(
            price_from_list(plist, self.product, on_date=datetime.date(2025, 11, 30)),
            Decimal("80"),
        )

    def test_expired_default_list_returns_none(self):
        self.sale_default.valid_to = datetime.date(2025, 11, 30)
        self.sale_default.save(update_fields=["valid_to"])
        self.assertIsNone(
            resolve_price(
                company=self.company,
                kind="SALE",
                product=self.product,
                on_date=datetime.date(2025, 12, 8),
            )
        )
