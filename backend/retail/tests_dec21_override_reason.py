"""حارس سبب الخصم في نقطة البيع: الطول وحده كان يمرر حشوًا كسبب.

العيب: `len(reason) < 3` — فـ«abc» و«خ خ خ» و«test» تعدّي كسبب مكتوب،
والغرض التدقيقي (ليه الخصم ده) لا يتحقق. الاختبارات هنا من **سيناريو
الهجوم** (سبب حشو لازم يُرفض)، لا من المسار السعيد وحده.
"""

from django.test import SimpleTestCase

from retail.services import validate_override_reason


class OverrideReasonGuardTests(SimpleTestCase):
    def test_filler_reasons_are_rejected(self):
        for reason in (
            "abc",
            "خ خ خ",
            "ااااااا",
            "test",
            "test test",
            "aaa",
            "خصم",
            "لا",
            "   ",
            "",
            None,
            "ت ت ت",
        ):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    validate_override_reason(reason)

    def test_padding_around_a_real_reason_is_stripped_not_trusted(self):
        self.assertEqual(validate_override_reason("  عميل دائم  "), "عميل دائم")

    def test_real_reasons_pass(self):
        for reason in ("عميل دائم", "بضاعة تالفة", "خصم عرض افتتاح", "manager approval"):
            with self.subTest(reason=reason):
                self.assertEqual(validate_override_reason(reason), reason.strip())

    def test_message_names_the_missing_condition(self):
        with self.assertRaisesMessage(ValueError, "سبب"):
            validate_override_reason("خ خ خ")
