"""جمع تقارير CSP: نقطة استقبال تسجّل المخالفات بلا مصادقة، والسياسة تشير إليها."""

import json

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import CspReport
from core.privacy_headers import CSP_REPORT_ONLY_POLICY


class CspReportCollectionTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def _post(self, payload, content_type="application/csp-report"):
        return self.client.post(
            "/api/core/csp-report/", data=payload, content_type=content_type
        )

    def test_legacy_report_is_stored_without_authentication(self):
        payload = {
            "csp-report": {
                "document-uri": "https://erp.example/invoices",
                "blocked-uri": "https://cdn.example/lib.js",
                "violated-directive": "script-src 'self'",
                "effective-directive": "script-src",
                "disposition": "report",
                "source-file": "https://erp.example/assets/index.js",
                "line-number": 42,
            }
        }
        resp = self._post(json.dumps(payload))
        self.assertEqual(resp.status_code, 204)
        report = CspReport.objects.get()
        self.assertEqual(report.blocked_uri, "https://cdn.example/lib.js")
        self.assertEqual(report.effective_directive, "script-src")
        self.assertEqual(report.line_number, 42)
        self.assertEqual(report.document_uri, "https://erp.example/invoices")
        self.assertEqual(report.disposition, "report")

    def test_modern_reporting_api_list_is_stored(self):
        payload = [
            {
                "type": "csp-violation",
                "body": {
                    "documentURL": "https://erp.example/hr",
                    "blockedURL": "inline",
                    "effectiveDirective": "style-src",
                    "disposition": "report",
                    "lineNumber": 7,
                },
            }
        ]
        resp = self._post(json.dumps(payload), content_type="application/reports+json")
        self.assertEqual(resp.status_code, 204)
        report = CspReport.objects.get()
        self.assertEqual(report.blocked_uri, "inline")
        self.assertEqual(report.effective_directive, "style-src")
        self.assertEqual(report.document_uri, "https://erp.example/hr")

    def test_garbage_body_is_accepted_silently_and_stores_nothing(self):
        resp = self._post("not json at all")
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(CspReport.objects.count(), 0)

    def test_get_is_refused(self):
        resp = self.client.get("/api/core/csp-report/")
        self.assertEqual(resp.status_code, 405)

    def test_policy_points_at_the_endpoint(self):
        self.assertIn("report-uri /api/core/csp-report/", CSP_REPORT_ONLY_POLICY)
        self.assertIn("report-to csp", CSP_REPORT_ONLY_POLICY)

    def test_report_only_mode_is_kept_and_reports_are_announced(self):
        resp = self.client.get("/api/activities/")
        self.assertIn("Content-Security-Policy-Report-Only", resp)
        self.assertNotIn("Content-Security-Policy", resp)
        self.assertEqual(resp["Reporting-Endpoints"], 'csp="/api/core/csp-report/"')
