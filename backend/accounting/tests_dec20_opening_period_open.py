"""القيد الافتتاحي: فحص السنة المالية قبل الإرسال (period_open).

الحارس الأهم: نفس التاريخ الذي يرفضه الترحيل لازم يظهر ``period_open=False``
— الشرط والفحص من دالة واحدة (``period_open_for``)، فلو تفرّقا يفشل التست.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year
from accounting.services import post_journal
from accounting.tests import make_company
from core.services import create_fiscal_year


class OpeningEntryPeriodOpenTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2024)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 15),
            description="إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
        )

    def _status(self, day):
        response = self.client.get(
            f"/api/accounting/opening-entry/?company={self.company.pk}&branch=company&date={day}"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def _post(self, day):
        return self.client.post(
            f"/api/accounting/opening-entry/?company={self.company.pk}&branch=company",
            {
                "entry_date": day,
                "lines": [
                    {"account": "1300", "debit": "100", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )

    def test_open_period_reports_true(self):
        data = self._status("2024-07-10")
        self.assertTrue(data["period_open"])
        self.assertEqual(data["period_name"], self.fy.name)

    def test_closed_year_reports_false_with_its_name(self):
        close_fiscal_year(self.company, self.fy, user=self.user)
        data = self._status("2024-07-10")
        self.assertFalse(data["period_open"])
        self.assertEqual(data["period_name"], self.fy.name)

    def test_flag_agrees_with_the_posting_refusal(self):
        """نفس التاريخ: period_open=False ⟺ الترحيل يرفض."""
        close_fiscal_year(self.company, self.fy, user=self.user)
        day = "2024-07-10"
        self.assertFalse(self._status(day)["period_open"])
        response = self._post(day)
        self.assertEqual(response.status_code, 400, response.data)

    def test_flag_agrees_on_an_open_date(self):
        day = "2024-07-10"
        self.assertTrue(self._status(day)["period_open"])
        response = self._post(day)
        self.assertEqual(response.status_code, 201, response.data)

    def test_without_date_the_response_is_unchanged(self):
        """توافق خلفي: بلا ?date= لا يظهر أي مفتاح جديد بقيمة تُغيّر السلوك."""
        response = self.client.get(
            f"/api/accounting/opening-entry/?company={self.company.pk}&branch=company"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["period_open"])

    def test_bad_date_format_is_rejected(self):
        response = self.client.get(
            f"/api/accounting/opening-entry/?company={self.company.pk}&branch=company&date=10/07/2024"
        )
        self.assertEqual(response.status_code, 400)
