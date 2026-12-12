"""fixes29 wave5 — وحدات إنتاج غير منتهية (NaN/Infinity) تُرفض 400."""

from decimal import Decimal

from assets.models import Asset

from .tests import AssetsTestBase


class ProductionUnitsValidationTests(AssetsTestBase):
    def test_non_finite_units_refused(self):
        self._fund(self.cash, "500000")
        asset = self._create_asset(cost="120000", life=12)
        self._acquire_cash(asset["id"])
        Asset.objects.filter(pk=asset["id"]).update(
            depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units=Decimal("1000")
        )
        url = f"/api/assets/assets/{asset['id']}/record_production/?company={self.company.id}"
        for raw in ("NaN", "Infinity"):
            resp = self.client.post(url, {"units": raw, "production_date": "2027-02-01"}, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
