"""MED-M4: ميزان مراجعة الشهر/السنة الجديدة قبل أول قيد فيها.

الشكوى: ميزان السنة التالية يظهر فارغًا قبل أول قيد فيها فتبدو الأرصدة
المرحّلة ضائعة. الإصلاح الموجود على main: `_stored_totals` يعيد None
لنطاق بلا أي صفوف أرصدة مخزّنة، فيرجع `trial_balance` للحساب الحي ويأخذ
الافتتاح من القيود السابقة — لا قاموس فارغ يعطي ميزانًا صفريًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, recompute_period_balances, trial_balance
from currency.tests import make_company


class NewPeriodOpeningTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _post(self, day, lines):
        post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار افتتاح الفترة",
            lines=[{"account": code, "debit": debit, "credit": credit} for code, debit, credit in lines],
            created_by=self.user,
            branch=self.branch,
        )

    def test_next_month_without_activity_shows_carried_opening(self):
        self._post(
            datetime.date(2026, 11, 10),
            [("1000", Decimal("5000"), Decimal("0")), ("3200", Decimal("0"), Decimal("5000"))],
        )
        recompute_period_balances(self.company, 2026, 11)
        tb = trial_balance(self.company, datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))
        rows = {row["code"]: row for row in tb["rows"]}
        self.assertIn("1000", rows, "ميزان الشهر التالي بلا حركة رجع فارغًا")
        self.assertEqual(rows["1000"]["opening_balance"], Decimal("5000.00"))

    def test_next_year_without_any_entry_shows_opening(self):
        self._post(
            datetime.date(2026, 12, 5),
            [("1000", Decimal("7000"), Decimal("0")), ("3200", Decimal("0"), Decimal("7000"))],
        )
        recompute_period_balances(self.company, 2026, 12)
        tb = trial_balance(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        rows = {row["code"]: row for row in tb["rows"]}
        self.assertIn("1000", rows, "ميزان السنة التالية قبل أول قيد فيها رجع فارغًا")
        self.assertEqual(rows["1000"]["opening_balance"], Decimal("7000.00"))
        self.assertEqual(rows["1000"]["debit"], Decimal("0.00"))
