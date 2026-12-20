"""AST-8 (منخفض): العمر المتبقي عند حدث في أول الشهر كان ناقص يومًا.

حدث في 1 يناير كان يُحسب كأن شهرًا كاملًا انقضى (زائد جزء من اليوم)،
فيصغر العمر المتبقي ويرتفع قسط السنة التالية ثم تُعوّض الفروق في
تسوية الشهر الأخير.
"""

import datetime
from decimal import Decimal

from django.test import SimpleTestCase

from assets.services import _remaining_life_months


class RemainingLifeTests(SimpleTestCase):
    def test_event_on_first_day_is_a_whole_month(self):
        """1 يناير 2023 على أصل بدأ 1 يناير 2021 = 24 شهرًا منقضية بالضبط."""
        remaining = _remaining_life_months(datetime.date(2021, 1, 1), 60, datetime.date(2023, 1, 1))
        self.assertEqual(remaining, Decimal("36"))

    def test_event_mid_month_counts_days(self):
        """حدث في 16 يناير = 24 شهرًا ونصف الشهر تقريبًا (15/31)."""
        remaining = _remaining_life_months(datetime.date(2021, 1, 1), 60, datetime.date(2023, 1, 16))
        self.assertEqual(remaining, Decimal("36") - Decimal(15) / Decimal(31))

    def test_event_on_start_date_consumes_nothing(self):
        self.assertEqual(
            _remaining_life_months(datetime.date(2021, 1, 1), 60, datetime.date(2021, 1, 1)), Decimal("60")
        )
