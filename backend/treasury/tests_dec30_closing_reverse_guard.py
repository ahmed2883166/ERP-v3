"""بند ١٤ (مسح الموديولات): لا عكس إقفال يوم فوق إقفال أحدث لنفس الخزينة.

عكس إقفال أقدم بينما يوم أحدث مقفول يفتح يومًا في وسط سلسلة مقفولة، فتُقبل
حركة على يوم مسدود ويختل رصيد الخزينة. العكس بترتيب عكسي: الأحدث أولًا.
"""

from decimal import Decimal

from .daily_closing import close_treasury_day, reverse_treasury_daily_closing
from .tests_dec23_daily_closing import DailyClosingBase


class ClosingReverseOrderGuardTests(DailyClosingBase):
    def test_reversing_an_older_closing_is_refused_while_a_newer_one_is_posted(self):
        older = close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.yesterday,
            counted_balance=Decimal("10000"),
            difference_reason="",
            created_by=self.user,
        )
        close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10000"),
            difference_reason="",
            created_by=self.user,
        )
        with self.assertRaises(ValueError) as ctx:
            reverse_treasury_daily_closing(older, reason="تصحيح", created_by=self.user)
        self.assertIn("أحدث", str(ctx.exception))
