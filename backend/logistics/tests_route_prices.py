"""أسعار خطوط السير: الفرع يحكم الاختيار، والبوالص تحتفظ بسعرها.

القواعد المفحوصة:
- سعر الفرع نفسه يسبق سعر فرع آخر أحدث؛ ولا يُستخدم سعر فرع آخر إطلاقًا.
- إن لم يوجد سعر للفرع، يُستخدم السعر العام (بلا فرع) كبديل وحيد.
- نوع العربية المطابق يسبق السعر العام داخل نطاق الفرع نفسه.
- البوليصة تحتفظ بسعرها عند الإنشاء؛ تعديل سعر الخط بعدها لا يغيّره.
"""

import datetime
from decimal import Decimal

from core.models import Branch

from .models import RoutePrice, Waybill
from .services import lookup_route_price
from .tests import LogisticsBase


class RoutePriceLookupTests(LogisticsBase):
    def _price(self, *, branch, price, effective_from, vehicle_type="", shipper=None):
        return RoutePrice.objects.create(
            company=self.company,
            branch=branch,
            shipper=shipper or self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type=vehicle_type,
            price=Decimal(price),
            effective_from=effective_from,
        )

    def test_own_branch_price_beats_newer_other_branch_price(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        mine = self._price(branch=self.branch, price="10000", effective_from=datetime.date(2026, 1, 1))
        self._price(branch=other, price="12000", effective_from=datetime.date(2026, 6, 1))
        got = lookup_route_price(
            company=self.company,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            on_date=datetime.date(2026, 7, 1),
            branch=self.branch,
        )
        self.assertEqual(got.pk, mine.pk)
        self.assertEqual(got.price, Decimal("10000.00"))

    def test_falls_back_to_generic_price_only(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        self._price(branch=other, price="12000", effective_from=datetime.date(2026, 6, 1))
        generic = self._price(branch=None, price="9000", effective_from=datetime.date(2026, 1, 1))
        got = lookup_route_price(
            company=self.company,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            on_date=datetime.date(2026, 7, 1),
            branch=self.branch,
        )
        self.assertEqual(got.pk, generic.pk)

    def test_no_price_when_only_other_branch_has_one(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        self._price(branch=other, price="12000", effective_from=datetime.date(2026, 6, 1))
        got = lookup_route_price(
            company=self.company,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            on_date=datetime.date(2026, 7, 1),
            branch=self.branch,
        )
        self.assertIsNone(got)

    def test_vehicle_type_wins_inside_the_branch(self):
        generic = self._price(
            branch=self.branch, price="9000", effective_from=datetime.date(2026, 6, 1), vehicle_type=""
        )
        typed = self._price(
            branch=self.branch, price="11000", effective_from=datetime.date(2026, 1, 1), vehicle_type="تريلا"
        )
        got = lookup_route_price(
            company=self.company,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            on_date=datetime.date(2026, 7, 1),
            branch=self.branch,
        )
        self.assertEqual(got.pk, typed.pk)
        self.assertNotEqual(got.pk, generic.pk)


class WaybillRoutePriceTests(LogisticsBase):
    def test_waybill_takes_the_price_of_its_own_branch(self):
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        RoutePrice.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=Decimal("10000"),
            effective_from=self.today - datetime.timedelta(days=30),
        )
        RoutePrice.objects.create(
            company=self.company,
            branch=other,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=Decimal("12000"),
            effective_from=self.today - datetime.timedelta(days=1),
        )
        waybill = self.waybill()
        self.assertEqual(Decimal(waybill["client_price"]), Decimal("10000.00"))

    def test_editing_a_route_price_does_not_repricing_an_existing_waybill(self):
        price = RoutePrice.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            price=Decimal("10000"),
            effective_from=self.today - datetime.timedelta(days=30),
        )
        waybill = self.waybill()
        self.assertEqual(Decimal(waybill["client_price"]), Decimal("10000.00"))
        price.price = Decimal("15000")
        price.save(update_fields=["price"])
        stored = Waybill.objects.get(pk=waybill["id"])
        self.assertEqual(stored.client_price, Decimal("10000.00"))
        self.assertEqual(stored.route_price_id, price.pk)
