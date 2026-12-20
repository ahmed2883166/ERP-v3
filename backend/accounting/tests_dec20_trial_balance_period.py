"""فترة معكوسة وصيغة تاريخ خاطئة في ميزان المراجعة على `/accounting` (٢٠ ديسمبر ٢٠٢٦).

العيب: `TrialBalanceView` كان يمرّر `date_from`/`date_to` **نصوصًا خامًا** إلى
`trial_balance` بلا تحليل ولا فحص ترتيب — فالفترة المعكوسة تمرّ، وصيغة خاطئة
تصل إلى `date.fromisoformat` داخل الخدمة فترجع ٥٠٠ بدل ٤٠٠.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from core.services import create_fiscal_year
from retail.tests import make_company

URL = "/api/accounting/trial-balance/"


class TrialBalancePeriodTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        create_fiscal_year(self.company, self.date_from.year + 1)

    def _reversed(self):
        return {"date_from": str(self.date_to), "date_to": str(self.date_from)}

    def test_reversed_period_is_rejected_with_both_dates(self):
        resp = self.client.get(URL, self._reversed())
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الفترة معكوسة", resp.data["detail"])
        self.assertIn(str(self.date_to), resp.data["detail"])
        self.assertIn(str(self.date_from), resp.data["detail"])

    def test_bad_date_format_is_400_not_500(self):
        for bad in ("31-12-2026", "2026-13-01", "abc"):
            with self.subTest(bad=bad):
                resp = self.client.get(URL, {"date_from": bad, "date_to": str(self.date_to)})
                self.assertEqual(resp.status_code, 400, (bad, resp.content))
                self.assertIn("صيغة التاريخ", resp.data["detail"])
                resp = self.client.get(URL, {"date_from": str(self.date_from), "date_to": bad})
                self.assertEqual(resp.status_code, 400, (bad, resp.content))

    def test_single_day_period_is_accepted(self):
        resp = self.client.get(URL, {"date_from": str(self.date_from), "date_to": str(self.date_from)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("rows", resp.data)

    def test_ordered_period_still_works(self):
        resp = self.client.get(URL, {"date_from": str(self.date_from), "date_to": str(self.date_to)})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_open_ended_period_still_works(self):
        """تاريخ بداية وحده (أو نهاية وحدها) نطاق مفتوح مشروع — لا يُرفض."""
        resp = self.client.get(URL, {"date_from": str(self.date_from)})
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(URL, {"date_to": str(self.date_to)})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_reversed_period_does_not_reach_the_service(self):
        """الأرقام لا تُحسب لفترة معكوسة: لا صفوف ولا كاش يُبنى عليها."""
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_to,
            description="قيد اختبار",
            lines=[
                {"account": "1100", "debit": "500", "credit": "0"},
                {"account": "4000", "debit": "0", "credit": "500"},
            ],
            source_type="sale",
            source_id="REV-1",
        )
        resp = self.client.get(URL, self._reversed())
        self.assertEqual(resp.status_code, 400, resp.content)
        # ونفس الفترة مرتبة تعمل وترجع الصفوف.
        resp = self.client.get(URL, {"date_from": str(self.date_from), "date_to": str(self.date_to)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["rows"])


class OpeningEntryDateTests(TestCase):
    """جرد `accounting/views.py`: الموضع الثاني الذي يقرأ تاريخًا — صيغته مرفوضة ٤٠٠ أصلًا."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_bad_opening_entry_date_is_400(self):
        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {"entry_date": "31-12-2026", "lines": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("التاريخ غير صحيح", resp.data["detail"])
