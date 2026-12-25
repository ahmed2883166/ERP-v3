"""تداخل أسعار المسارات محروس على الموديل لا السيريالايزر وحده (M-070 — الجزء الباقي).

العيب: `_reject_overlap` في `RoutePriceSerializer` وحده. أدمن Django يحفظ عبر
ModelForm فيتجاوز السيريالايزر، فيقبل صفَّين متداخلين لنفس (الشركة، الفرع،
الشركة المشحون لها، الخط، نوع العربية) — و`lookup_route_price` يختار أحدهما
بـ`-effective_from, -id`، فتُسعَّر البوليصة بسعر غير الذي يراه مُدخل السعر.

الإصلاح: نفس الحارس في `RoutePrice.clean()` (يستدعيه ModelForm في الأدمن)،
مع عدم إعادة فحص صف قديم لم يتغيّر مفتاح سعره أو فترته — البيانات القديمة
ما تتحبسش.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import RoutePrice
from .services import lookup_route_price
from .tests import LogisticsBase


class RoutePriceModelOverlapTests(LogisticsBase):
    def _price(self, **overrides):
        data = {
            "company": self.company,
            "branch": self.branch,
            "shipper": self.shipper,
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "vehicle_type": "تريلا",
            "price": Decimal("10000"),
            "effective_from": self.today - datetime.timedelta(days=10),
        }
        data.update(overrides)
        return RoutePrice(**data)

    def _saved(self, **overrides):
        row = self._price(**overrides)
        row.full_clean()
        row.save()
        return row

    def test_model_refuses_a_second_overlapping_price(self):
        self._saved()
        second = self._price(price=Decimal("11000"))
        with self.assertRaises(ValidationError):
            second.full_clean()

    def test_lookup_stays_unambiguous(self):
        """سعر واحد سارٍ لكل خط: البوليصة تُسعَّر بالرقم الذي أدخله المستخدم."""
        self._saved()
        with self.assertRaises(ValidationError):
            self._price(price=Decimal("11000")).full_clean()
        found = lookup_route_price(
            company=self.company,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            vehicle_type="تريلا",
            on_date=self.today,
            branch=self.branch,
        )
        self.assertEqual(found.price, Decimal("10000.00"))

    def test_sequential_periods_are_allowed(self):
        """فترة تنتهي ثم فترة تبدأ بعدها ليست تداخلًا — تسعير بتاريخ سريان جديد يبقى ممكنًا."""
        first = self._saved()
        first.effective_to = self.today - datetime.timedelta(days=5)
        first.full_clean()
        first.save()
        second = self._price(
            price=Decimal("12000"),
            effective_from=self.today - datetime.timedelta(days=4),
        )
        second.full_clean()
        second.save()
        self.assertEqual(RoutePrice.objects.filter(shipper=self.shipper, is_active=True).count(), 2)

    def test_other_branch_and_other_vehicle_type_are_not_overlaps(self):
        self._saved()
        other_branch = self._saved(
            branch=None,
            price=Decimal("9000"),
        )
        self.assertIsNotNone(other_branch.pk)
        other_type = self._price(vehicle_type="دينا", price=Decimal("5000"))
        other_type.full_clean()
        other_type.save()
        self.assertEqual(RoutePrice.objects.filter(shipper=self.shipper, is_active=True).count(), 3)

    def test_editing_notes_on_a_legacy_overlapping_row_is_allowed(self):
        """صف قديم متداخل (سبق الحارس) يبقى قابلًا لتعديل الملاحظات أو التعطيل."""
        legacy = self._price()
        legacy.save()  # حفظ بلا full_clean — كما كان يحدث من الأدمن قبل الحارس
        twin = self._price(price=Decimal("11000"))
        twin.save()
        legacy.notes = "ملاحظة تشغيلية"
        legacy.full_clean()
        legacy.save(update_fields=["notes"])
        legacy.refresh_from_db()
        self.assertEqual(legacy.notes, "ملاحظة تشغيلية")
        legacy.is_active = False
        legacy.full_clean()
        legacy.save(update_fields=["is_active"])
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_active)
