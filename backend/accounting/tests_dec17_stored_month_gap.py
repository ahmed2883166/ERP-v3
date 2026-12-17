"""شهر نشط بلا أرصدة مخزّنة يُرجِع ميزان المراجعة للحساب الحي (بند 1/19).

قبل الإصلاح كان الشهر الغائب يُتخطى بصمت فتُفقد حركته من مجاميع النطاق
ويُؤخذ افتتاح الحساب من أول شهر مخزّن، فيختلف الميزان عن الدفتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, recompute_period_balances, trial_balance
from currency.tests import make_company


class StoredMonthGapTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _post(self, day, lines):
        post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار الشهر الناقص",
            lines=[{"account": code, "debit": debit, "credit": credit} for code, debit, credit in lines],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_active_month_without_stored_rows_falls_back_to_live(self):
        self._post(datetime.date(2026, 1, 5), [("1000", "100000", 0), ("3000", 0, "100000")])
        self._post(datetime.date(2026, 2, 10), [("6100", "5000", 0), ("1000", 0, "5000")])
        self._post(datetime.date(2026, 3, 10), [("6100", "3000", 0), ("1000", 0, "3000")])

        # يناير ومارس مخزّنان، وفبراير (نشط) بلا صفوف مخزّنة.
        recompute_period_balances(self.company, 2026, 1)
        recompute_period_balances(self.company, 2026, 3)

        result = trial_balance(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 3, 31))
        rows = {row["code"]: row for row in result["rows"]}

        # 100,000 − 5,000 − 3,000 = 92,000 نقدًا، ومصروف 8,000 كاملًا.
        self.assertEqual(Decimal(rows["1000"]["closing_balance"]), Decimal("92000.00"))
        self.assertEqual(Decimal(rows["6100"]["closing_balance"]), Decimal("8000.00"))
        self.assertEqual(Decimal(result["totals"]["debit"]), Decimal("108000.00"))
