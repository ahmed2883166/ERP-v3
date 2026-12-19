"""حارس تواريخ المستندات المالية يحترم «النهاردة» المثبتة في الاختبارات.

`TEST_TODAY` هو مصدر تثبيت «النهاردة» في المشروع (core/clock.py). الحارس
كان يقرأ `timezone.localdate()` مباشرة، فتسقط كل تستات السيناريوهات
المؤرخة في المستقبل (اعتمادات، عهد، ...) رغم تثبيتها للتاريخ.
"""

import datetime

from django.test import SimpleTestCase, override_settings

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
