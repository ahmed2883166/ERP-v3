"""أحداث التدقيق في الأصول: قرارات وحركات كانت تمرّ بلا أثر.

المغطّى هنا: تشغيل الإهلاك الشهري، استبعاد مكوّن واستبداله، تسجيل الإنتاج،
إنشاء الجرد والعدّ الفعلي وتسوية سطره، رفض مطالبة التأمين، وتثبيت الاقتناء
من فاتورة مورّد.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from assets import tests_methods
from assets.models import AssetComponent, AssetDisposal, AssetPhysicalInventoryLine, AssetReplacement
from assets.services import (
    create_asset_count,
    create_insurance_claim,
    create_physical_inventory,
    complete_physical_inventory,
    mark_asset_acquired_by_invoice,
    record_production,
    reject_insurance_claim,
    resolve_physical_line,
    update_physical_line,
)
from assets.tests import AssetsTestBase
from audit.models import AuditLog


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


class AssetsTestBaseWithAcquire(AssetsTestBase):
    def _acquired_asset(self, **kwargs):
        data = self._create_asset(**kwargs)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return data["id"]


class DepreciationRunAuditTests(AssetsTestBaseWithAcquire):
    def test_monthly_run_is_logged_once_with_totals(self):
        self._acquired_asset()
        result = self._run(2027, 1)
        self.assertEqual(result["assets_posted"], 1)

        rows = events(self.company, "depreciation_run")
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        row = rows[0]
        self.assertEqual(row.action, "post")
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.label, "إهلاك 2027-01")
        self.assertEqual(row.details["year"], 2027)
        self.assertEqual(row.details["month"], 1)
        self.assertEqual(row.details["assets_posted"], 1)
        self.assertEqual(Decimal(row.details["total_amount"]), Decimal(result["total_amount"]))


class ComponentDisposalAuditTests(AssetsTestBaseWithAcquire):
    def test_component_disposal_is_logged(self):
        asset_id = self._acquired_asset(
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "80000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ]
        )
        self._run(2027, 1)
        component = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/dispose_component/?company={self.company.id}",
            {"component": component.id, "disposal_date": "2027-02-10", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        rows = events(self.company, "asset_disposal")
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        row = rows[0]
        self.assertEqual(row.action, "create")
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.details["asset"], asset_id)
        self.assertEqual(row.details["component"], component.id)
        self.assertEqual(Decimal(row.details["proceeds"]), Decimal("0"))
        disposal = AssetDisposal.objects.get(pk=resp.data["id"])
        self.assertEqual(row.details["journal_entry"], disposal.journal_entry.number)
        self.assertEqual(Decimal(row.details["net_book_value"]), Decimal(resp.data["net_book_value"]))

    def test_component_replacement_is_logged(self):
        asset_id = self._acquired_asset(
            cost="100000",
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "60000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        self._run(2027, 1)
        old = AssetComponent.objects.get(asset_id=asset_id, code="ENG")
        resp = self.client.post(
            f"/api/assets/assets/{asset_id}/replace_component/?company={self.company.id}",
            {
                "old_component": old.id,
                "replacement_date": "2027-02-15",
                "new_code": "ENG2",
                "new_name": "محرك جديد",
                "new_cost": "70000",
                "new_life_months": 12,
                "purchase_source": "CASH",
                "treasury_account": self.cash.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        replacement = AssetReplacement.objects.get(asset_id=asset_id)

        rows = events(self.company, "asset_replacement")
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        row = rows[0]
        self.assertEqual(row.action, "create")
        self.assertEqual(row.object_id, replacement.pk)
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.details["old_component"], old.id)
        self.assertEqual(row.details["new_component"], replacement.new_component_id)
        self.assertEqual(Decimal(row.details["new_cost"]), Decimal("70000"))
        self.assertEqual(row.details["purchase_journal"], replacement.purchase_journal.number)


class PhysicalInventoryAuditTests(AssetsTestBaseWithAcquire):
    def test_asset_count_creation_is_logged(self):
        self._acquired_asset()
        count = create_asset_count(self.company, datetime.date(2027, 3, 1), user=self.user)
        rows = events(self.company, "asset_count", count.pk)
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        self.assertEqual(rows[0].action, "create")
        self.assertEqual(rows[0].user, self.user)
        self.assertGreaterEqual(rows[0].details["lines"], 1)

    def test_physical_inventory_entry_and_resolution_are_logged(self):
        self._acquired_asset()
        inventory = create_physical_inventory(self.company, datetime.date(2027, 3, 1), user=self.user)
        created = events(self.company, "asset_physical_inventory", inventory.pk)
        self.assertEqual(len(created), 1, [e.details for e in created])
        self.assertEqual(created[0].action, "create")
        self.assertGreaterEqual(created[0].details["lines"], 1)

        line = inventory.lines.first()
        update_physical_line(line, found=False, user=self.user)
        updated = [
            e
            for e in events(self.company, "asset_physical_inventory", inventory.pk)
            if e.details.get("event") == "count_line_updated"
        ]
        self.assertEqual(len(updated), 1, [e.details for e in updated])
        self.assertEqual(updated[0].user, self.user)
        self.assertEqual(updated[0].details["line"], line.pk)
        self.assertFalse(updated[0].details["found"])
        self.assertEqual(updated[0].details["result"], AssetPhysicalInventoryLine.Result.MISSING)

        complete_physical_inventory(inventory, user=self.user)
        line.refresh_from_db()
        resolve_physical_line(
            line,
            resolution=AssetPhysicalInventoryLine.Resolution.MARK_MISSING,
            note="لم يُعثر عليه",
            user=self.user,
        )
        resolved = [
            e
            for e in events(self.company, "asset_physical_inventory", inventory.pk)
            if e.details.get("event") == "count_line_resolved"
        ]
        self.assertEqual(len(resolved), 1, [e.details for e in resolved])
        self.assertEqual(resolved[0].user, self.user)
        self.assertEqual(resolved[0].details["resolution"], AssetPhysicalInventoryLine.Resolution.MARK_MISSING)
        self.assertEqual(resolved[0].details["note"], "لم يُعثر عليه")


class InsuranceClaimAuditTests(AssetsTestBaseWithAcquire):
    def test_rejection_is_logged(self):
        asset_id = self._acquired_asset()
        asset = self._asset(asset_id)
        claim = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=Decimal("5000"),
            user=self.user,
        )
        reject_insurance_claim(claim, user=self.user)

        rows = [e for e in events(self.company, "asset_insurance_claim", claim.pk) if e.action == "reject"]
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "asset_insurance_claim", claim.pk)])
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(rows[0].details["asset"], asset_id)
        self.assertEqual(Decimal(rows[0].details["claimed_amount"]), Decimal("5000"))


class AcquiredByInvoiceAuditTests(AssetsTestBase):
    def test_acquisition_from_supplier_invoice_is_logged(self):
        data = self._create_asset()
        asset = self._asset(data["id"])
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 5),
            description="فاتورة اقتناء معدة",
            lines=[
                {"account": get_account(self.company, "1400"), "debit": Decimal("120000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("120000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        mark_asset_acquired_by_invoice(asset, entry, user=self.user)

        rows = [
            e
            for e in events(self.company, "asset", asset.pk)
            if e.details.get("event") == "acquired_by_supplier_invoice"
        ]
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "asset", asset.pk)])
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(rows[0].details["journal_entry"], entry.number)
        self.assertEqual(rows[0].details["source"], "SUPPLIER_INVOICE")


class ProductionAuditTests(tests_methods.AssetMethodsTests):
    def test_production_is_logged_with_units_and_actor(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION", total_units=Decimal("100000"))
        record_production(asset, units=Decimal("1000"), production_date=datetime.date(2026, 1, 15), user=self.user)

        rows = [
            e
            for e in events(self.company, "asset", asset.pk)
            if e.details.get("event") == "record_production"
        ]
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "asset", asset.pk)])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["units"]), Decimal("1000"))
        self.assertEqual(row.details["production_date"], "2026-01-15")
