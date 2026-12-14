"""مراجعة 14/12 — الدفعة 5: تصدير ميزان المراجعة ملفًا حقيقيًا.

كان ?export=xlsx على مسار الميزان يعيد JSON (ميزان المراجعة) بترويسة
JSON، فينزل الملف باسم xlsx وهو JSON.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient
from django.test import TestCase

from accounting.services import get_account, post_journal
from accounting.tests import make_company


class TrialBalanceExportTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 4, 1),
            description="قيد تصدير",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("500")},
                {"account": get_account(self.company, "4000"), "credit": Decimal("500")},
            ],
        )

    def _url(self, fmt):
        return (
            f"/api/accounting/trial-balance/?company={self.company.pk}"
            f"&date_from=2026-04-01&date_to=2026-04-30&export={fmt}"
        )

    def test_xlsx_export_returns_a_spreadsheet(self):
        res = self.client.get(self._url("xlsx"))
        self.assertEqual(res.status_code, 200, res.content[:200])
        self.assertEqual(
            res["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        # ملف xlsx يبدأ بحرفي ZIP.
        self.assertEqual(res.content[:2], b"PK")
        self.assertIn("attachment", res["Content-Disposition"])

    def test_csv_export_returns_csv(self):
        res = self.client.get(self._url("csv"))
        self.assertEqual(res.status_code, 200, res.content[:200])
        self.assertIn("text/csv", res["Content-Type"])

    def test_plain_request_still_returns_json(self):
        res = self.client.get(
            f"/api/accounting/trial-balance/?company={self.company.pk}&date_from=2026-04-01&date_to=2026-04-30"
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("rows", res.json())
