"""لوحة التحكم: رسم آخر ٦ أشهر يُجمَّع باستعلام واحد بدل قائمة دخل لكل شهر."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import get_or_create_account, post_journal
from reports.services import dashboard_summary, income_statement, monthly_income_totals
from reports.tests import make_company


def window_start(today):
    """أول يوم في الشهر قبل خمسة أشهر — يُحسب في الاختبار لا في الخدمة."""
    y, m = today.year, today.month - 5
    while m <= 0:
        m += 12
        y -= 1
    return datetime.date(y, m, 1)


class MonthlyTotalsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()

    def _post(self, entry_date, revenue, expense):
        for debit, credit, amount in (("1000", "4000", revenue), ("6000", "1000", expense)):
            if amount == 0:
                continue
            post_journal(
                company=self.company,
                entry_date=entry_date,
                description="قيد اختبار لوحة",
                lines=[
                    {"account": get_or_create_account(self.company, debit), "debit": amount, "credit": 0},
                    {"account": get_or_create_account(self.company, credit), "debit": 0, "credit": amount},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )

    def test_monthly_totals_match_income_statement_each_month(self):
        first = self.today.replace(day=1)
        months = []
        for back in range(3):
            y, m = first.year, first.month - back
            while m <= 0:
                m += 12
                y -= 1
            start = datetime.date(y, m, 1)
            months.append(start)
            self._post(start, Decimal("1000") + back, Decimal("250") + back)

        monthly = monthly_income_totals(self.company, window_start(self.today), self.today)
        for start in months:
            end = (start.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
            end = min(end, self.today)
            statement = income_statement(self.company, start, end)
            expenses = (
                Decimal(statement["cogs"])
                + Decimal(statement["project_costs"])
                + Decimal(statement["standard_cost_variance"])
                + Decimal(statement["stock_difference"])
                + Decimal(statement["other_expenses"])
            )
            bucket = monthly[start.strftime("%Y-%m")]
            self.assertEqual(bucket["revenue"], Decimal(statement["revenue"]), start)
            self.assertEqual(bucket["expenses"], expenses, start)

    def test_chart_in_dashboard_matches_the_monthly_map(self):
        self._post(self.today, Decimal("700"), Decimal("200"))
        summary = dashboard_summary(self.company)
        current = monthly_income_totals(self.company, window_start(self.today), self.today)
        key = self.today.strftime("%Y-%m")
        self.assertEqual(Decimal(summary["month_revenue"]), current[key]["revenue"])
        self.assertEqual(Decimal(summary["month_expenses"]), current[key]["expenses"])
        self.assertEqual(Decimal(summary["month_net"]), current[key]["revenue"] - current[key]["expenses"])
        self.assertEqual(len(summary["chart"]), 6)
        self.assertEqual(summary["chart"][-1]["key"], key)
