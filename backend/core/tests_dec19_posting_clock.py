"""حارس تواريخ المستندات المالية يحترم «النهاردة» المثبتة في الاختبارات.

`TEST_TODAY` هو مصدر تثبيت «النهاردة» في المشروع (core/clock.py). الحارس
كان يقرأ `timezone.localdate()` مباشرة، فتسقط كل تستات السيناريوهات
المؤرخة في المستقبل (اعتمادات، عهد، ...) رغم تثبيتها للتاريخ.

والعكس أخطر: تثبيت `TEST_TODAY` في إعدادات سيرفر كان يُسقط الحارس نفسه —
فيقبل مستندًا ماليًا بتاريخ لم يأت. لذلك التثبيت يعمل في وضع اختبار حقيقي
وحده (انظر `_testing_mode` في core/clock.py).
"""

import datetime
import sys
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.clock import today as clock_today
from core.posting_dates import assert_not_future


class AssertNotFutureClockTests(SimpleTestCase):
    @override_settings(TEST_TODAY=datetime.date(2031, 5, 20))
    def test_pinned_today_is_the_reference_not_the_real_clock(self):
        pinned = clock_today()
        self.assertEqual(pinned, datetime.date(2031, 5, 20))
        # تاريخ في مستقبل اليوم الحقيقي، لكنه ماضٍ بالنسبة للتاريخ المثبت.
        self.assertEqual(assert_not_future("2031-05-19", label="حركة"), datetime.date(2031, 5, 19))
        self.assertEqual(assert_not_future(pinned, label="حركة"), pinned)
        with self.assertRaises(ValueError):
            assert_not_future("2031-05-21", label="حركة")

    def test_without_pinning_the_real_today_still_rejects_tomorrow(self):
        with self.assertRaises(ValueError):
            assert_not_future(clock_today() + datetime.timedelta(days=1), label="حركة")
        self.assertEqual(assert_not_future(clock_today(), label="حركة"), clock_today())


class PinnedTodayOutsideATestRunTests(SimpleTestCase):
    """تثبيت `TEST_TODAY` على سيرفر لا يُسقط حارس المستقبل."""

    def test_pinned_today_is_ignored_when_not_running_tests(self):
        with (
            mock.patch.object(sys, "argv", ["manage.py", "runserver"]),
            override_settings(TEST_TODAY=datetime.date(2031, 5, 20), TESTING=False),
        ):
            self.assertEqual(clock_today(), timezone.localdate())
            # التاريخ المثبت صار بلا أثر: الغد مرفوض كأن شيئًا لم يُثبَّت.
            with self.assertRaises(ValueError):
                assert_not_future(timezone.localdate() + datetime.timedelta(days=1), label="حركة")
            self.assertEqual(
                assert_not_future(timezone.localdate(), label="حركة"),
                timezone.localdate(),
            )

    def test_pinned_today_applies_in_a_real_test_run(self):
        with override_settings(TEST_TODAY=datetime.date(2031, 5, 20), TESTING=True):
            self.assertEqual(clock_today(), datetime.date(2031, 5, 20))
            self.assertEqual(assert_not_future("2031-05-19", label="حركة"), datetime.date(2031, 5, 19))

    def test_settings_testing_flag_alone_is_enough_without_argv(self):
        # من يشغّل الاختبارات بلا `test` في argv (مثل pytest) يعتمد على TESTING.
        with (
            mock.patch.object(sys, "argv", ["pytest", "-q"]),
            override_settings(TEST_TODAY=datetime.date(2031, 5, 20), TESTING=True),
        ):
            self.assertEqual(clock_today(), datetime.date(2031, 5, 20))
