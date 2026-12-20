"""فترة معكوسة في تقارير الفترة والموازنة — رفض 400 (بند ١٧، ٢٠ ديسمبر ٢٠٢٦).

العيب: `reports/views.py` كان يتحقق من صيغة التاريخين فقط، لا ترتيبهما.
طلب من ٣١ ديسمبر إلى ١ يناير يمرّ فيُحسب بعدد أيام ‎−٣٦٣‎، فتخرج نسب
وأرقام بلا معنى بلا أي تنبيه.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_fiscal_year
from purchasing.tests import make_company


class ReversedPeriodTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.year = datetime.date.today().year
        create_fiscal_year(self.company, self.year)
        self.date_from = datetime.date(self.year, 12, 31)
        self.date_to = datetime.date(self.year, 1, 1)

    def _reversed(self):
        return {
            "company": self.company.pk,
            "date_from": str(self.date_from),
            "date_to": str(self.date_to),
        }

    def test_period_reports_reject_a_reversed_period(self):
        for path in (
            "/api/reports/income-statement/",
            "/api/reports/cash-flow/",
            "/api/reports/cash-flow-indirect/",
            "/api/reports/ratios/",
            "/api/reports/equity-statement/",
            "/api/reports/sales-by-product/",
        ):
            with self.subTest(path=path):
                resp = self.client.get(path, self._reversed())
                self.assertEqual(resp.status_code, 400, (path, resp.content))
                self.assertIn("الفترة معكوسة", resp.data["detail"])
                self.assertIn(str(self.date_from), resp.data["detail"])
                self.assertIn(str(self.date_to), resp.data["detail"])

    def test_trial_balance_comparison_rejects_a_reversed_period(self):
        resp = self.client.get("/api/reports/trial-balance/", self._reversed())
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الفترة معكوسة", resp.data["detail"])

    def test_same_day_period_is_accepted(self):
        """يوم واحد (من = إلى) فترة صحيحة، لا تُرفض مع المعكوسة."""
        day = datetime.date(self.year, 6, 15)
        resp = self.client.get(
            "/api/reports/income-statement/",
            {"company": self.company.pk, "date_from": str(day), "date_to": str(day)},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(
            "/api/reports/trial-balance/",
            {"company": self.company.pk, "date_from": str(day), "date_to": str(day)},
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_ordered_period_still_works(self):
        resp = self.client.get(
            "/api/reports/cash-flow/",
            {
                "company": self.company.pk,
                "date_from": str(datetime.date(self.year, 1, 1)),
                "date_to": str(datetime.date(self.year, 12, 31)),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_bad_date_format_still_rejected_with_its_own_message(self):
        resp = self.client.get(
            "/api/reports/income-statement/",
            {"company": self.company.pk, "date_from": "31-12-2026", "date_to": "2026-01-01"},
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("صيغة التاريخ", resp.data["detail"])
