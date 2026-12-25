"""حارس سبب خصم بند المطعم: النص غير الفاضي وحده كان يمرر «a» و«abc» كسبب.

العيب: ``assert_line_price_allowed`` كان يرفض السبب الفارغ فقط
(``not reason.strip()``)، فأي حرف واحد يُعدّ «سببًا مكتوبًا» ويُحفظ مع البند،
والغرض التدقيقي (ليه البند اتباع بأقل من سعر القائمة) لا يتحقق. الحارس في
نقطة البيع (``retail.services.validate_override_reason``) كان اتشدّد قبل كده،
والمطعم فضل على الفحص القديم.

الاختبارات هنا من **سيناريو الهجوم** (سبب حشو لازم يُرفض) لا من المسار
السعيد وحده، ومعها أن الأسباب الحقيقية ما زالت تمر وأن سعر البند فوق
القائمة والصنف غير المتاح ما زالا يُرفضان.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from restaurant.services import RestaurantLinePriceError, assert_line_price_allowed


class _MenuItem:
    """صنف قائمة مصغّر: الحارس لا يقرأ غير السعر والتوفر والاسم."""

    def __init__(self, price="100", available=True, name="صنف تجريبي"):
        self.price = Decimal(price)
        self.is_available = available
        self.name = name


class RestaurantOverrideReasonGuardTests(SimpleTestCase):
    def test_filler_reasons_are_rejected(self):
        item = _MenuItem()
        for reason in (
            "a",
            "ab",
            "abc",
            "خ خ خ",
            "ااااااا",
            "test",
            "test test",
            "aaa",
            "خصم",
            "لا",
            "ت ت ت",
            "   ",
            "",
            None,
        ):
            with self.subTest(reason=reason):
                with self.assertRaises(RestaurantLinePriceError):
                    assert_line_price_allowed(item, Decimal("80"), reason)

    def test_real_reasons_still_pass(self):
        item = _MenuItem()
        for reason in ("عرض خاص", "خصم موظف", "خصم عميل دائم", "عرض افتتاح الفرع", "manager approval"):
            with self.subTest(reason=reason):
                assert_line_price_allowed(item, Decimal("80"), reason)

    def test_padding_around_a_real_reason_is_not_trusted(self):
        item = _MenuItem()
        # المسافات حول السبب لا تحوّل حشوًا إلى سبب، والسبب الحقيقي يمر كما هو.
        with self.assertRaises(RestaurantLinePriceError):
            assert_line_price_allowed(item, Decimal("80"), "   a   ")
        assert_line_price_allowed(item, Decimal("80"), "  عرض خاص  ")

    def test_full_price_needs_no_reason(self):
        item = _MenuItem()
        assert_line_price_allowed(item, Decimal("100"), "")

    def test_price_above_list_and_unavailable_item_stay_rejected(self):
        with self.assertRaisesMessage(RestaurantLinePriceError, "أعلى من سعر القائمة"):
            assert_line_price_allowed(_MenuItem(), Decimal("120"), "عرض خاص")
        with self.assertRaisesMessage(RestaurantLinePriceError, "غير متاح"):
            assert_line_price_allowed(_MenuItem(available=False), Decimal("100"), "")

    def test_message_names_the_missing_condition(self):
        with self.assertRaisesMessage(RestaurantLinePriceError, "سبب"):
            assert_line_price_allowed(_MenuItem(), Decimal("80"), "خ خ خ")
