"""مقارنة الفترة السابقة (`compare=previous`): نفس الطول مباشرة قبل الفترة.

المقصود: مقارنة الاتجاه القريب (فبراير مقابل يناير)، لا المقارنة الموسمية
بسنة كاملة. الميزانية لقطة فتُقارن بنهاية الشهر السابق. و`compare` لا
يُجمع مع `compare_year` — الطلبان المتضادان يُرفضان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_or_create_account, post_journal
from core.services import create_fiscal_year
from reports.services import (
    balance_sheet_comparison,
    cash_flow_comparison,
    income_statement_comparison,
)
from reports.tests import make_company


class PreviousPeriodComparisonTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _revenue(self, day, amount, description):
        post_journal(
            company=self.company,
            entry_date=day,
            description=description,
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal(amount), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal(amount)},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_income_statement_compares_with_the_immediately_previous_period(self):
        self._revenue(datetime.date(2026, 1, 10), "1000", "مبيعات يناير")
        self._revenue(datetime.date(2026, 2, 10), "1500", "مبيعات فبراير")

        payload = income_statement_comparison(
            self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28), compare="previous"
        )

        self.assertEqual(payload["compare_mode"], "previous")
        # شهر تقويمي كامل ← الشهر التقويمي السابق كامل: فبراير ← ١–٣١ يناير.
        self.assertEqual(payload["prior_date_from"], "2026-01-01")
        self.assertEqual(payload["prior_date_to"], "2026-01-31")
        row = payload["comparison"]["revenue"]
        self.assertEqual(Decimal(row["current"]), Decimal("1500.00"))
        self.assertEqual(Decimal(row["prior"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["variance"]), Decimal("500.00"))
        self.assertEqual(Decimal(row["change_pct"]), Decimal("50.00"))

    def test_balance_sheet_compares_with_the_previous_month_end(self):
        self._revenue(datetime.date(2026, 2, 10), "800", "مبيعات فبراير")

        payload = balance_sheet_comparison(self.company, datetime.date(2026, 3, 31), compare="previous")

        self.assertEqual(payload["compare_mode"], "previous")
        self.assertEqual(payload["prior_as_of"], "2026-02-28")
        self.assertEqual(payload["prior"]["as_of"], "2026-02-28")
        self.assertIn("assets", payload["comparison"])

    def test_cash_flow_comparison_uses_the_same_window_length(self):
        self._revenue(datetime.date(2026, 1, 5), "300", "تحصيل يناير")
        self._revenue(datetime.date(2026, 2, 5), "700", "تحصيل فبراير")

        payload = cash_flow_comparison(
            self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28), compare="previous"
        )

        self.assertEqual(payload["compare_mode"], "previous")
        self.assertEqual(payload["prior_date_from"], "2026-01-01")
        self.assertEqual(payload["prior_date_to"], "2026-01-31")
        self.assertIn("net_cash_flow", payload["comparison"])

    def test_non_calendar_period_uses_the_same_number_of_days(self):
        """فترة مش شهر تقويمي (٤–٢٨ فبراير = ٢٥ يومًا) ← نفس عدد الأيام قبلها."""
        payload = income_statement_comparison(
            self.company, datetime.date(2026, 2, 4), datetime.date(2026, 2, 28), compare="previous"
        )

        self.assertEqual(payload["prior_date_to"], "2026-02-03")
        self.assertEqual(payload["prior_date_from"], "2026-01-10")  # ٢٥ يومًا: ١٠ يناير ← ٣ فبراير

    def test_month_end_boundary_is_not_treated_as_a_whole_month(self):
        """١–٢٧ فبراير ليس شهرًا كاملًا ← نفس عدد الأيام، لا الشهر السابق كله."""
        payload = income_statement_comparison(
            self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 27), compare="previous"
        )

        self.assertEqual(payload["prior_date_to"], "2026-01-31")
        self.assertEqual(payload["prior_date_from"], "2026-01-05")  # ٢٧ يومًا

    def test_api_accepts_previous_and_rejects_conflicting_parameters(self):
        ok = self.client.get(
            "/api/reports/income-statement/",
            {"date_from": "2026-02-01", "date_to": "2026-02-28", "compare": "previous"},
        )
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.data["compare_mode"], "previous")

        unknown = self.client.get(
            "/api/reports/income-statement/",
            {"date_from": "2026-02-01", "date_to": "2026-02-28", "compare": "last-quarter"},
        )
        self.assertEqual(unknown.status_code, 400)

        both = self.client.get(
            "/api/reports/income-statement/",
            {"date_from": "2026-02-01", "date_to": "2026-02-28", "compare": "previous", "compare_year": "2025"},
        )
        self.assertEqual(both.status_code, 400)

    def test_year_mode_is_unchanged_without_the_new_parameter(self):
        create_fiscal_year(self.company, 2025)
        self._revenue(datetime.date(2025, 2, 10), "400", "مبيعات 2025")
        self._revenue(datetime.date(2026, 2, 10), "900", "مبيعات 2026")

        payload = income_statement_comparison(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))

        self.assertEqual(payload["compare_mode"], "year")
        self.assertEqual(payload["prior_date_from"], "2025-02-01")
        self.assertEqual(payload["prior_date_to"], "2025-02-28")
