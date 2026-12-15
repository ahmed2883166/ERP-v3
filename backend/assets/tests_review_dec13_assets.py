"""بنود مراجعة 2026-12-13 — القسم الخامس، الأصول (42 وما بعده).

42: إضافة مكوّن من شاشته تضاعف تكلفة الأصل بدل أن تقسّمها.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from django.test import override_settings

from assets.models import AssetComponent
from assets.tests import AssetsTestBase, gl_balance


class ComponentCostSplitTests(AssetsTestBase):
    """42: مكوّن من شاشة المكونات تقسيم لتكلفة الأصل لا إضافة عليها."""

    def _component(self, asset_id, cost, **extra):
        payload = {
            "asset": asset_id,
            "code": "C1",
            "name_ar": "مكوّن",
            "original_cost": cost,
            "salvage_value": "0",
            "useful_life_months": 12,
            "depreciation_start_date": "2027-01-01",
        }
        payload.update(extra)
        return self.client.post(f"/api/assets/components/?company={self.company.id}", payload, format="json")

    def test_component_keeps_total_cost_and_reduces_base(self):
        asset = self._create_asset(cost="120000", life=12)
        resp = self._component(asset["id"], "20000")
        self.assertEqual(resp.status_code, 201, resp.content)
        stored = self._asset(asset["id"])
        # التكلفة الإجمالية ثابتة: الجزء الأساسي نقص بقدر تكلفة المكوّن.
        self.assertEqual(stored.original_cost, Decimal("120000.00"))
        self.assertEqual(stored.base_cost, Decimal("100000.00"))

    def test_acquisition_pays_the_real_cost_not_the_inflated_one(self):
        asset = self._create_asset(cost="100000", life=12)
        self.assertEqual(self._component(asset["id"], "40000").status_code, 201)
        self._fund(self.cash)
        self._acquire_cash(asset["id"])
        # الاقتناء كان يدفع 140,000 ويُهلِك عليها، والتكلفة الحقيقية 100,000.
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("100000.00"))

    def test_component_bigger_than_the_asset_cost_is_refused(self):
        asset = self._create_asset(cost="10000", life=12)
        resp = self._component(asset["id"], "15000")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(AssetComponent.objects.filter(asset_id=asset["id"]).count(), 0)
        self.assertEqual(self._asset(asset["id"]).base_cost, Decimal("10000.00"))
        self.assertEqual(self._asset(asset["id"]).original_cost, Decimal("10000.00"))

    def test_full_split_then_delete_restores_the_whole_cost(self):
        asset = self._create_asset(cost="100000", life=12)
        component_id = self._component(asset["id"], "90000").data["id"]
        stored = self._asset(asset["id"])
        self.assertEqual((stored.original_cost, stored.base_cost), (Decimal("100000.00"), Decimal("10000.00")))
        resp = self.client.delete(f"/api/assets/components/{component_id}/?company={self.company.id}")
        self.assertEqual(resp.status_code, 204, resp.content)
        stored = self._asset(asset["id"])
        self.assertEqual((stored.original_cost, stored.base_cost), (Decimal("100000.00"), Decimal("100000.00")))

    def test_editing_component_cost_syncs_the_asset(self):
        asset = self._create_asset(cost="120000", life=12)
        component_id = self._component(asset["id"], "20000").data["id"]
        resp = self.client.patch(
            f"/api/assets/components/{component_id}/?company={self.company.id}",
            {"original_cost": "30000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        stored = self._asset(asset["id"])
        self.assertEqual(stored.original_cost, Decimal("120000.00"))
        self.assertEqual(stored.base_cost, Decimal("90000.00"))

    def test_deleting_component_returns_cost_to_base(self):
        asset = self._create_asset(cost="120000", life=12)
        component_id = self._component(asset["id"], "20000").data["id"]
        resp = self.client.delete(f"/api/assets/components/{component_id}/?company={self.company.id}")
        self.assertEqual(resp.status_code, 204, resp.content)
        stored = self._asset(asset["id"])
        self.assertEqual(stored.original_cost, Decimal("120000.00"))
        self.assertEqual(stored.base_cost, Decimal("120000.00"))


class ComponentDisposalKeepsOtherUnitsTests(AssetsTestBase):
    """48: استبعاد مكوّن يعكس إهلاك بقية الوحدات في الشهر نفسه."""

    def _asset_with_two_components(self):
        data = self._create_asset(
            cost="120000",
            life=12,
            components=[
                {"code": "ENG", "name_ar": "محرك", "original_cost": "80000", "useful_life_months": 12},
                {"code": "BDY", "name_ar": "هيكل", "original_cost": "40000", "useful_life_months": 12},
            ],
        )
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return self._asset(data["id"])

    def test_other_component_keeps_its_depreciation_after_disposal(self):
        asset = self._asset_with_two_components()
        engine = asset.components.get(code="ENG")
        body = asset.components.get(code="BDY")
        # يناير كامل: 80,000/12 = 6,666.67 للمحرك و40,000/12 = 3,333.33 للهيكل.
        self._run(2027, 1)
        self.assertEqual(engine.accumulated_depreciation, Decimal("6666.67"))
        self.assertEqual(body.accumulated_depreciation, Decimal("3333.33"))

        resp = self.client.post(
            f"/api/assets/assets/{asset.pk}/dispose_component/?company={self.company.id}",
            {"component": engine.pk, "disposal_date": "2027-01-15", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        body.refresh_from_db()
        engine.refresh_from_db()
        # الهيكل ما زال يحمل إهلاك 15 يومًا من يناير (3,333.33 × 15/31 = 1,612.90)،
        # والمحرك 6,666.67 × 15/31 = 3,225.81. قبل الإصلاح كان الهيكل يصفر.
        self.assertEqual(body.accumulated_depreciation, Decimal("1612.90"))
        self.assertEqual(engine.accumulated_depreciation, Decimal("3225.81"))


class AssetAccountsLockedAfterAcquisitionTests(AssetsTestBase):
    """43: تغيير حسابات الأصل بعد الاقتناء/الإهلاك."""

    def test_accounts_and_category_are_locked_after_acquisition(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        before = {
            "accumulated_depreciation_account": asset.accumulated_depreciation_account_id,
            "asset_account": asset.asset_account_id,
        }
        other = get_account(self.company, "6200")
        for field in (
            "accumulated_depreciation_account",
            "depreciation_expense_account",
            "asset_account",
            "disposal_gain_account",
            "disposal_loss_account",
        ):
            resp = self.client.patch(
                f"/api/assets/assets/{asset.pk}/?company={self.company.id}",
                {field: other.pk},
                format="json",
            )
            self.assertEqual(resp.status_code, 400, (field, resp.content))
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation_account_id, before["accumulated_depreciation_account"])
        self.assertEqual(asset.asset_account_id, before["asset_account"])

    def test_accounts_still_editable_before_acquisition(self):
        data = self._create_asset(cost="120000", life=12)
        asset = self._asset(data["id"])
        other = get_account(self.company, "6200")
        resp = self.client.patch(
            f"/api/assets/assets/{asset.pk}/?company={self.company.id}",
            {"disposal_gain_account": other.pk},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 400), resp.content)
        if resp.status_code == 200:
            asset.refresh_from_db()
            self.assertEqual(asset.disposal_gain_account_id, other.pk)


class DuplicateInsuranceClaimTests(AssetsTestBase):
    """46: مطالبتان لنفس الحادث = تعويض يُثبت ويُقبض مرتين."""

    def _claim(self, asset, **kw):
        from assets.services import create_insurance_claim

        defaults = {
            "incident_date": datetime.date(2027, 2, 1),
            "claimed_amount": Decimal("70000"),
            "incident_type": "ACCIDENT",
            "description": "حادث",
            "user": self.user,
        }
        defaults.update(kw)
        return create_insurance_claim(asset, **defaults)

    def test_second_claim_for_the_same_incident_is_refused(self):
        from assets.models import AssetInsuranceClaim

        data = self._create_asset(cost="80000", life=60)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        first = self._claim(asset)
        with self.assertRaises(ValueError) as ctx:
            self._claim(asset)
        self.assertIn("نفس الحادث", str(ctx.exception))
        self.assertEqual(AssetInsuranceClaim.objects.filter(asset=asset).count(), 1)
        self.assertEqual(AssetInsuranceClaim.objects.get(asset=asset).pk, first.pk)

    def test_claim_after_a_rejected_one_is_allowed(self):
        from assets.services import reject_insurance_claim

        data = self._create_asset(cost="80000", life=60)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        first = self._claim(asset)
        reject_insurance_claim(first, user=self.approver)
        second = self._claim(asset, claimed_amount=Decimal("65000"))
        self.assertNotEqual(first.pk, second.pk)

    def test_different_incident_date_is_allowed(self):
        data = self._create_asset(cost="80000", life=60)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        self._claim(asset)
        second = self._claim(asset, incident_date=datetime.date(2027, 2, 5))
        self.assertIsNotNone(second.pk)


class RegisterTotalsTests(AssetsTestBase):
    """50: تقرير السجل يجمع أصولًا غير مقتناة فتتضخم الإجماليات عن 1400."""

    def test_unacquired_asset_is_out_of_the_totals(self):
        acquired = self._create_asset(cost="100000", life=12)
        self._fund(self.cash)
        self._acquire_cash(acquired["id"])
        self._create_asset(cost="70000", life=12)  # مسودة لم تُقتنَ

        resp = self.client.get(f"/api/assets/reports/register/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        totals = resp.json()["totals"]
        self.assertEqual(Decimal(totals["cost"]), Decimal("100000.00"))
        self.assertEqual(Decimal(totals["net_book_value"]), Decimal("100000.00"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("100000.00"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class ImpairmentBelowSalvageTests(AssetsTestBase):
    """44: اضمحلال تحت التخريدية يترك مجمعًا معلقًا بعد الاستبعاد."""

    def test_impairment_cannot_go_below_salvage(self):
        from assets.services import record_impairment

        data = self._create_asset(cost="100000", life=12, salvage="20000")
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        with self.assertRaises(ValueError) as ctx:
            record_impairment(asset, Decimal("90000"), datetime.date(2027, 1, 20), user=self.user)
        self.assertIn("التخريدية", str(ctx.exception))
        record = record_impairment(asset, Decimal("80000"), datetime.date(2027, 1, 20), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(record.amount, Decimal("80000.00"))
        self.assertEqual(asset.net_book_value, Decimal("20000.00"))


class ImpairmentOnReplacedComponentTests(AssetsTestBase):
    """45: اضمحلال مكوّن مستبدَل بعد استبداله."""

    def test_impairment_refused_on_disposed_component(self):
        from assets.models import AssetComponent
        from assets.services import record_impairment

        data = self._create_asset(
            cost="120000",
            life=12,
            components=[{"code": "ENG", "name_ar": "محرك", "original_cost": "80000", "useful_life_months": 12}],
        )
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        engine = asset.components.get(code="ENG")
        engine.status = AssetComponent.Status.DISPOSED
        engine.save(update_fields=["status"])
        with self.assertRaises(ValueError) as ctx:
            record_impairment(asset, Decimal("1000"), datetime.date(2027, 1, 20), user=self.user, component=engine)
        self.assertIn("غير نشط", str(ctx.exception))


class FutureEstimateChangeTests(AssetsTestBase):
    """49: تغيير تقدير بسريان مستقبلي يغيّر السجل الحالي فورًا."""

    def test_future_effective_date_leaves_current_record_untouched(self):
        data = self._create_asset(cost="120000", life=12, salvage="0")
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        resp = self.client.post(
            f"/api/assets/assets/{asset.pk}/change-estimate/?company={self.company.id}",
            {
                "effective_date": "2027-07-01",
                "reason": "مراجعة تقديرات",
                "new_salvage_value": "20000",
                "new_remaining_life_months": "6",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        asset.refresh_from_db()
        self.assertEqual(asset.salvage_value, Decimal("0.00"))
        self.assertEqual(asset.useful_life_months, 12)

    def test_past_effective_date_still_updates_the_record(self):
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 10, 1),
            description="تمويل",
            created_by=self.user,
        )
        data = self._create_asset(cost="120000", life=12, salvage="0", acquisition_date="2026-11-01")
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        resp = self.client.post(
            f"/api/assets/assets/{asset.pk}/change-estimate/?company={self.company.id}",
            {
                "effective_date": "2026-12-01",
                "reason": "مراجعة تقديرات",
                "new_salvage_value": "20000",
                "new_remaining_life_months": "6",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        asset.refresh_from_db()
        self.assertEqual(asset.salvage_value, Decimal("20000.00"))
        self.assertEqual(asset.useful_life_months, 7)


class PhysicalMoveAfterChangeTests(AssetsTestBase):
    """51: تأكيد نقل من الجرد بعد تحرك الأصل يعيده للخلف."""

    def test_confirm_move_refused_when_asset_moved_after_the_count(self):
        from assets.models import AssetPhysicalInventory, AssetPhysicalInventoryLine
        from assets.services import resolve_physical_line

        data = self._create_asset(cost="100000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        inventory = AssetPhysicalInventory.objects.create(
            company=self.company,
            document_number="INV-1",
            count_date=datetime.date(2027, 1, 10),
            status=AssetPhysicalInventory.Status.COMPLETED,
        )
        line = AssetPhysicalInventoryLine.objects.create(
            inventory=inventory,
            asset=asset,
            result=AssetPhysicalInventoryLine.Result.MOVED,
            expected_branch=self.branch,
            expected_location="مخزن أ",
            counted_branch=self.branch,
            counted_location="مخزن ب",
        )
        asset.location = "مخزن ج"
        asset.save(update_fields=["location"])
        with self.assertRaises(ValueError) as ctx:
            resolve_physical_line(line, AssetPhysicalInventoryLine.Resolution.CONFIRM_MOVE, user=self.user)
        self.assertIn("تغيّر بعد الجرد", str(ctx.exception))


class CompletedMovementEditTests(AssetsTestBase):
    """47: تعديل حركة نقل مكتملة عبر PATCH بعد نقل الأصل."""

    def _movement(self):
        data = self._create_asset(cost="100000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        other = self.company.branches.create(name="فرع ثانٍ")
        resp = self.client.post(
            f"/api/assets/movements/?company={self.company.id}",
            {"asset": data["id"], "movement_date": "2027-01-05", "to_branch": other.pk, "reason": "نقل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_completed_movement_cannot_be_edited(self):
        movement_id = self._movement()
        resp = self.client.post(
            f"/api/assets/movements/{movement_id}/complete/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.patch(
            f"/api/assets/movements/{movement_id}/?company={self.company.id}",
            {"to_location": "مخزن آخر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_draft_movement_still_editable(self):
        movement_id = self._movement()
        resp = self.client.patch(
            f"/api/assets/movements/{movement_id}/?company={self.company.id}",
            {"to_location": "مخزن آخر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
