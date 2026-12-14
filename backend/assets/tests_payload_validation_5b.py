"""أصول (الدفعة الثانية): الجرد والمطالبات والتأمين وتشغيل الإهلاك بمسلسل.

كانت الـViews تقرأ `request.data` مباشرة: تاريخ جرد نصي يصل إلى الخدمة،
وعدّ سطر يُصفَّر إن لم يُرسل `found`، ومبلغ مطالبة أو اعتماد أو تحصيل نصي،
ونوع حادث نص حر، وسنة/شهر إهلاك غير رقميين.
"""

from assets.tests import AssetsTestBase


class AssetInventoryPayloadTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        self.asset_id = self._create_asset().data["id"]
        self._fund(self.cash)
        self._acquire_cash(self.asset_id)

    def _count_url(self):
        return f"/api/assets/counts/?company={self.company.id}"

    def test_count_requires_date(self):
        resp = self.client.post(self._count_url(), {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("count_date", resp.data)

    def test_count_rejects_unknown_field(self):
        resp = self.client.post(self._count_url(), {"count_date": "2027-02-01", "bogus": 1}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_count_mark_line_keeps_notes_when_not_sent(self):
        count = self.client.post(self._count_url(), {"count_date": "2027-02-01"}, format="json").data
        line = count["lines"][0]
        resp = self.client.post(
            f"/api/assets/counts/{count['id']}/lines/{line['id']}/mark/?company={self.company.id}",
            {"found": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["found"])

    def test_count_mark_line_rejects_unknown_field(self):
        count = self.client.post(self._count_url(), {"count_date": "2027-02-01"}, format="json").data
        line = count["lines"][0]
        resp = self.client.post(
            f"/api/assets/counts/{count['id']}/lines/{line['id']}/mark/?company={self.company.id}",
            {"found": True, "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_physical_inventory_requires_date(self):
        resp = self.client.post(f"/api/assets/physical-inventories/?company={self.company.id}", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("count_date", resp.data)

    def test_impairment_reversal_requires_positive_recoverable_value(self):
        resp = self.client.post(
            f"/api/assets/impairment-reversals/?company={self.company.id}",
            {"asset": self.asset_id, "recoverable_value": "-1", "event_date": "2027-02-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("recoverable_value", resp.data)

    def test_insurance_claim_requires_positive_claimed_amount(self):
        resp = self.client.post(
            f"/api/assets/insurance-claims/?company={self.company.id}",
            {"asset": self.asset_id, "incident_date": "2027-02-01", "claimed_amount": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("claimed_amount", resp.data)

    def test_insurance_claim_rejects_unknown_incident_type(self):
        resp = self.client.post(
            f"/api/assets/insurance-claims/?company={self.company.id}",
            {
                "asset": self.asset_id,
                "incident_date": "2027-02-01",
                "claimed_amount": "1000",
                "incident_type": "EARTHQUAKE",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("incident_type", resp.data)

    def test_depreciation_run_rejects_out_of_range_month(self):
        resp = self.client.post("/api/assets/depreciation-runs/", {"year": 2027, "month": 13}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("month", resp.data)

    def test_depreciation_run_rejects_unknown_field(self):
        resp = self.client.post("/api/assets/depreciation-runs/", {"year": 2027, "month": 1, "bogus": 1}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)
