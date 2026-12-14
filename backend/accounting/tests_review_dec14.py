"""مراجعة 14/12/2026 — ميزان مراجعة شهر بلا حركة.

الثغرة: ميزان المراجعة يقرأ الأرصدة الشهرية المخزّنة، وكان يتخطى شهرًا
بلا صفوف مخزّنة على أنه «شهر بلا حركة». شهر لم يُحسب له رصيد (لا قيود
فيه) كان يُتخطى مع كل شيء، فيرجع الميزان صفريًا ويخفي الأرصدة المرحّلة
من الشهور السابقة. الآن: يقع على الحساب الحي فيظهر الافتتاح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, trial_balance
from accounting.tests import make_company


def _month_after(day):
    first = day.replace(day=1)
    if first.month == 12:
        return datetime.date(first.year + 1, 1, 1)
    return datetime.date(first.year, first.month + 1, 1)


class IdleMonthTrialBalanceTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")

    def test_idle_month_shows_carried_balance(self):
        today = datetime.date.today()
        post_journal(
            company=self.company,
            entry_date=today,
            description="تحصيل نقدي",
            lines=[
                {"account": self.cash, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        start = _month_after(today)
        end = _month_after(start) - datetime.timedelta(days=1)
        result = trial_balance(self.company, start, end)
        row = next((r for r in result["rows"] if r["code"] == "1000"), None)
        self.assertIsNotNone(row, "ميزان شهر بلا حركة يعرض الحساب برصيده المرحّل")
        self.assertEqual(Decimal(row["opening_balance"]), Decimal("500"))
        self.assertEqual(Decimal(row["debit"]), Decimal("0"))
        self.assertEqual(Decimal(row["closing_balance"]), Decimal("500"))
