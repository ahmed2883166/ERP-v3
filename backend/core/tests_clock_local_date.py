"""حارس التوقيت: التاريخ المحلي لقيمة زمنية محفوظة UTC.

`datetime.date()` على قيمة aware يعطي تاريخ UTC. بين منتصف الليل المحلي
(UTC+2 في القاهرة) وUTC يكون «يوم الأمس»، فتُقارن الحركة بتاريخ خاطئ أو
تسقط من نافذة تقرير. كل موضع يحوّل زمنًا محفوظًا إلى تاريخ يمرّ من
`core.clock.local_date`.
"""

import datetime

from django.test import SimpleTestCase
from django.utils import timezone

from core.clock import local_date


class LocalDateTests(SimpleTestCase):
    def test_utc_evening_is_tomorrow_locally(self):
        # 22:30 UTC يوم 21 ديسمبر = 00:30 يوم 22 ديسمبر بتوقيت القاهرة.
        utc = datetime.datetime(2026, 12, 21, 22, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(local_date(utc), datetime.date(2026, 12, 22))
        self.assertEqual(utc.date(), datetime.date(2026, 12, 21))

    def test_uses_the_configured_timezone(self):
        utc = datetime.datetime(2026, 6, 30, 22, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(local_date(utc), timezone.localtime(utc).date())

    def test_naive_value_keeps_its_date(self):
        naive = datetime.datetime(2026, 12, 21, 10, 0)
        self.assertEqual(local_date(naive), datetime.date(2026, 12, 21))

    def test_none_stays_none(self):
        self.assertIsNone(local_date(None))
