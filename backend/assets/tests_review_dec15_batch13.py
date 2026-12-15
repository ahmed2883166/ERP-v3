"""مراجعة 15/12/2026 — الدفعة 13 (الأصول): تكلفة أصل غير مقتنى، وحقول
الجرد الفعلي القابلة للكتابة.

كل اختبار كان يفشل على main قبل الإصلاح.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from assets.models import Asset, AssetCategory, AssetComponent, AssetPhysicalInventory
from assets.services import create_physical_inventory, seed_asset_categories
from assets.tests_methods import make_company
from core.services import create_fiscal_year


class AssetCostConsistencyTests(TestCase):
    """D6: تعديل تكلفة أصل غير مقتنى يبقي «الأساسي + المكونات = التكلفة»."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        seed_asset_categories(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        body = {
            "category": self.category.pk,
            "name_ar": "ماكينة",
            "acquisition_date": "2026-01-01",
            "original_cost": "10000",
            "useful_life_months": 60,
            "branch": self.branch.pk,
            "components_data": [
                {"code": "C1", "name_ar": "محرك", "original_cost": "4000", "useful_life_months": 60},
            ],
        }
        resp = self.client.post("/api/assets/assets/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.asset = Asset.objects.get(pk=resp.data["id"])

    def _assert_consistent(self, asset):
        components = asset.components.filter(status=AssetComponent.Status.ACTIVE).aggregate(total=Sum("original_cost"))[
            "total"
        ] or Decimal("0")
        self.assertEqual(
            asset.base_cost + components,
            asset.original_cost,
            "الأساسي + المكونات ≠ التكلفة",
        )

    def test_raising_cost_of_unacquired_asset_rebalances_base_cost(self):
        self.assertFalse(self.asset.is_acquired)
        self._assert_consistent(self.asset)
        resp = self.client.patch(f"/api/assets/assets/{self.asset.pk}/", {"original_cost": "12000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("12000.00"))
        self.assertEqual(self.asset.base_cost, Decimal("8000.00"))
        self._assert_consistent(self.asset)

    def test_cost_below_components_is_refused(self):
        resp = self.client.patch(f"/api/assets/assets/{self.asset.pk}/", {"original_cost": "3000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("10000.00"))
        self._assert_consistent(self.asset)


class PhysicalInventoryWriteGuardTests(TestCase):
    """D9: حالة الجرد وفرعه لا تُكتب بـPATCH (الإتمام خدمة، والنقل بلا خدمة)."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        seed_asset_categories(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.inventory = create_physical_inventory(
            self.company,
            count_date=datetime.date(2026, 6, 1),
            branch=self.branch,
            user=self.user,
        )

    def test_status_cannot_be_patched(self):
        resp = self.client.patch(
            f"/api/assets/physical-inventories/{self.inventory.pk}/",
            {"status": AssetPhysicalInventory.Status.COMPLETED},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.status, AssetPhysicalInventory.Status.DRAFT)

    def test_branch_cannot_be_patched(self):
        from core.models import Branch

        other = Branch.objects.create(company=self.company, name="فرع آخر")
        resp = self.client.patch(
            f"/api/assets/physical-inventories/{self.inventory.pk}/",
            {"branch": other.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.branch_id, self.branch.pk)

    def test_notes_still_editable(self):
        resp = self.client.patch(
            f"/api/assets/physical-inventories/{self.inventory.pk}/",
            {"notes": "ملاحظة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
