"""ربط الـendpoints الأربعة الجديدة: مسار + صلاحية + سطر في REPORT_SPECS.

قاعدة ملزمة: كل تقرير جديد له سطر في `REPORT_SPECS` من أول يوم — وإلا خرج
ملف تصديره بالشكل التلقائي بلا عنوان عربي. التست يثبت الربط والتسمية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_or_create_account, post_journal
from reports.export_specs import REPORT_SPECS, build_document
from reports.tests import make_company


class NewReportEndpointsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 5),
            description="مبيعات",
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal("1000"), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal("1000")},
            ],
            source_type="sales_invoice",
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _get(self, path, params):
        return self.client.get(path, params)

    def test_endpoints_are_routed_and_return_data(self):
        period = {"date_from": "2026-03-01", "date_to": "2026-03-31"}
        cases = [
            ("/api/reports/unified-aging/", {"as_of": "2026-03-31"}, "settlement"),
            ("/api/reports/period-depreciation/", period, "reconciliation"),
            ("/api/reports/activity-profitability/", period, "reconciliation"),
            ("/api/reports/as-of-snapshot/", {"as_of": "2026-03-31"}, "balance_sheet"),
        ]
        for path, params, key in cases:
            with self.subTest(path=path):
                response = self._get(path, params)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertIn(key, response.data)

    def test_each_new_report_has_a_report_spec_and_exports(self):
        specs = {
            "unified-aging": "أعمار موحدة (عملاء وموردون) — تسوية 1100/2000",
            "period-depreciation": "إهلاك الفترة ومطابقة 1400/1410",
            "activity-profitability": "ربحية النشاط الموحدة",
            "as-of-snapshot": "لقطة بتاريخ",
        }
        period = {"date_from": "2026-03-01", "date_to": "2026-03-31"}
        payloads = {
            "unified-aging": self._get("/api/reports/unified-aging/", {"as_of": "2026-03-31"}).data,
            "period-depreciation": self._get("/api/reports/period-depreciation/", period).data,
            "activity-profitability": self._get("/api/reports/activity-profitability/", period).data,
            "as-of-snapshot": self._get("/api/reports/as-of-snapshot/", {"as_of": "2026-03-31"}).data,
        }
        for key, title in specs.items():
            with self.subTest(key=key):
                self.assertIn(key, REPORT_SPECS)
                self.assertEqual(REPORT_SPECS[key][0], title)
                document = build_document(key, payloads[key])
                self.assertEqual(document.title, title)
