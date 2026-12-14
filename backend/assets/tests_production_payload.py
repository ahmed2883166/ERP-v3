"""تسجيل إنتاج أصل: الحمولة تُفحص كمسلسل، والمكوّن مربوط بالأصل.

كان إجراء record_production يقرأ `request.data` مباشرة: كمية نصية تصل إلى
الخدمة، ومكوّن من أصل آخر يُرفض برسالة خدمة لا برسالة حقل، وحقل مجهول يمرّ
صامتًا. والشاشة لم تكن تستدعي الإجراء أصلًا.
"""

from decimal import Decimal

from assets.models import AssetProduction
from assets.tests import AssetsTestBase


class ProductionPayloadTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category().id,
                "name_ar": "خط إنتاج",
                "acquisition_date": "2027-01-01",
                "original_cost": "120000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "depreciation_method": "UNITS_OF_PRODUCTION",
                "total_units": "10000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.asset_id = resp.data["id"]
        self._fund(self.cash)
        self._acquire_cash(self.asset_id)

    def _url(self):
        return f"/api/assets/assets/{self.asset_id}/record_production/?company={self.company.id}"

    def test_production_is_recorded(self):
        resp = self.client.post(
            self._url(),
            {"units": "250", "production_date": "2027-02-01", "notes": "وردية أولى"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        production = AssetProduction.objects.get(pk=resp.data["id"])
        self.assertEqual(production.units, Decimal("250"))
        self.assertEqual(production.notes, "وردية أولى")

    def test_non_numeric_units_refused_at_field_level(self):
        resp = self.client.post(self._url(), {"units": "مئتان", "production_date": "2027-02-01"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("units", resp.data)

    def test_zero_units_refused(self):
        resp = self.client.post(self._url(), {"units": "0", "production_date": "2027-02-01"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("units", resp.data)

    def test_missing_date_refused(self):
        resp = self.client.post(self._url(), {"units": "10"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("production_date", resp.data)

    def test_unknown_field_refused(self):
        resp = self.client.post(
            self._url(),
            {"units": "10", "production_date": "2027-02-01", "bogus": "x"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)
