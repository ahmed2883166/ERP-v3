"""بنود مراجعة 2026-12-14 — الدفعة السادسة: الأصول (16-23، 29، 30).

كل بند يُثبت بعيب مرئي أولًا: الاختبار يفشل على الشفرة قبل الإصلاح.
"""

from decimal import Decimal

from assets.models import AssetAdjustment, AssetComponent, AssetInsuranceClaim
from assets.tests import AssetsTestBase, gl_balance
from core.models import Branch, User
from permissions.services import assign_role


def _rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class ComponentAssetChangeTests(AssetsTestBase):
    """16: نقل مكوّن لأصل آخر يكسر تكلفتي الأصلين."""

    def _component(self, asset_id, cost, salvage="0"):
        return self.client.post(
            f"/api/assets/components/?company={self.company.id}",
            {
                "asset": asset_id,
                "code": "C1",
                "name_ar": "مكوّن",
                "original_cost": cost,
                "salvage_value": salvage,
                "useful_life_months": 12,
                "depreciation_start_date": "2027-01-01",
            },
            format="json",
        )

    def test_component_cannot_be_moved_to_another_asset(self):
        first = self._create_asset(cost="120000", life=12)
        second = self._create_asset(cost="50000", life=12)
        created = self._component(first["id"], "20000")
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(self._asset(first["id"]).base_cost, Decimal("100000.00"))

        moved = self.client.patch(
            f"/api/assets/components/{created.data['id']}/?company={self.company.id}",
            {"asset": second["id"]},
            format="json",
        )
        self.assertEqual(moved.status_code, 400, moved.content)
        # تكلفة الأصلين تبقى مطابقة لمكوناتهما بعد المحاولة.
        self._asset(first["id"]).check_cost_consistent()
        self._asset(second["id"]).check_cost_consistent()


class BranchlessInventoryTests(AssetsTestBase):
    """17: جرد بلا فرع يتسرب لمستخدم فرع ويُتمم منه."""

    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.branch_user = User.objects.create_user(
            username="acc-b2", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch2
        )
        assign_role(self.branch_user, self.roles["accountant"], self.company, self.branch2)

    def _branchless_inventory(self):
        self._create_asset(cost="1000")
        created = self.client.post(
            f"/api/assets/physical-inventories/?company={self.company.id}",
            {"count_date": "2027-01-10"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.assertIsNone(created.data.get("branch"), created.data)
        return created.data["id"]

    def test_branchless_inventory_is_not_listed_to_a_branch_user(self):
        inventory_id = self._branchless_inventory()
        self.client.force_authenticate(user=self.branch_user)
        listing = self.client.get(f"/api/assets/physical-inventories/?company={self.company.id}")
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertNotIn(inventory_id, [row["id"] for row in _rows(listing)])

    def test_branch_user_cannot_complete_a_branchless_inventory(self):
        inventory_id = self._branchless_inventory()
        self.client.force_authenticate(user=self.branch_user)
        done = self.client.post(
            f"/api/assets/physical-inventories/{inventory_id}/complete/?company={self.company.id}", {}, format="json"
        )
        self.assertIn(done.status_code, (403, 404), done.content)


class OpenMovementEditTests(AssetsTestBase):
    """18: تعديل حركة نقل مفتوحة يتجاوز قواعد الإنشاء."""

    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")

    def _open_movement(self, asset_id):
        created = self.client.post(
            f"/api/assets/movements/?company={self.company.id}",
            {
                "asset": asset_id,
                "movement_date": "2027-01-05",
                "to_branch": self.branch2.id,
                "reason": "نقل",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        return created.data

    def test_open_movement_cannot_be_edited_into_a_no_op_destination(self):
        asset = self._create_asset(cost="1000")
        movement = self._open_movement(asset["id"])
        resp = self.client.patch(
            f"/api/assets/movements/{movement['id']}/?company={self.company.id}",
            {"to_branch": self.branch.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_open_movement_cannot_change_its_asset(self):
        first = self._create_asset(cost="1000")
        second = self._create_asset(cost="2000")
        movement = self._open_movement(first["id"])
        resp = self.client.patch(
            f"/api/assets/movements/{movement['id']}/?company={self.company.id}",
            {"asset": second["id"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class SalvageAllocationTests(AssetsTestBase):
    """19: توزيع التخريدية على الوحدات لا يكتمل فيترك إهلاكًا ناقصًا."""

    def test_salvage_shortfall_is_fully_allocated_to_units(self):
        data = self._create_asset(
            cost="100000",
            salvage="95000",
            life=12,
            components=[
                {
                    "code": "A",
                    "name_ar": "وحدة أ",
                    "original_cost": "10000",
                    "salvage_value": "0",
                    "useful_life_months": 12,
                },
                {
                    "code": "B",
                    "name_ar": "وحدة ب",
                    "original_cost": "90000",
                    "salvage_value": "89000",
                    "useful_life_months": 12,
                },
            ],
        )
        asset = self._asset(data["id"])
        units = asset.units()
        self.assertEqual(sum(u[2] for u in units), asset.salvage_value)
        self.assertEqual(sum(u[1] - u[2] for u in units), asset.depreciable_amount)


class RevaluationSurplusTests(AssetsTestBase):
    """20: احتياطي إعادة التقييم يحسب ما رُدّ للمصروف احتياطيًا فيُستهلك مرتين."""

    def setUp(self):
        super().setUp()
        self.asset = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(self.asset["id"])
        self._run(2027, 1)  # مجمع 10000

    def _revalue(self, new_book_value, event_date):
        return self.client.post(
            f"/api/assets/assets/{self.asset['id']}/revalue/?company={self.company.id}",
            {"new_book_value": new_book_value, "event_date": event_date},
            format="json",
        )

    def test_surplus_balance_equals_what_was_actually_credited(self):
        impaired = self.client.post(
            f"/api/assets/assets/{self.asset['id']}/impair/?company={self.company.id}",
            {"amount": "20000", "event_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(impaired.status_code, 200, impaired.content)
        # زيادة تعيد الاضمحلال كله للمصروف: لا شيء يُقيَّد على الاحتياطي 3210.
        up = self._revalue("100000", "2027-02-20")
        self.assertEqual(up.status_code, 200, up.content)
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("0.00"))
        # نقص لاحق: الاحتياطي صفر، فيُحمَّل النقص كله على المصروف ولا يصير 3210 مدينًا.
        down = self._revalue("85000", "2027-02-25")
        self.assertEqual(down.status_code, 200, down.content)
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("0.00"))


class RevaluationFloorTests(AssetsTestBase):
    """21: إعادة تقييم تحت التخريدية أو على مكوّن غير نشط."""

    def test_revaluation_below_salvage_is_refused(self):
        asset = self._create_asset(cost="120000", life=12, salvage="30000")
        self._fund(self.cash)
        self._acquire_cash(asset["id"])
        self._run(2027, 1)
        self._run(2027, 2)  # مجمع 15000، القيمة الدفترية 105000
        resp = self.client.post(
            f"/api/assets/assets/{asset['id']}/revalue/?company={self.company.id}",
            {"new_book_value": "20000", "event_date": "2027-03-05"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_revaluation_on_a_disposed_component_is_refused(self):
        asset = self._create_asset(
            cost="120000",
            life=12,
            components=[
                {
                    "code": "C1",
                    "name_ar": "مكوّن أول",
                    "original_cost": "60000",
                    "salvage_value": "0",
                    "useful_life_months": 12,
                },
                {
                    "code": "C2",
                    "name_ar": "مكوّن ثانٍ",
                    "original_cost": "60000",
                    "salvage_value": "0",
                    "useful_life_months": 12,
                },
            ],
        )
        self._fund(self.cash)
        self._acquire_cash(asset["id"])
        component = AssetComponent.objects.get(asset_id=asset["id"], code="C1")
        AssetComponent.objects.filter(pk=component.pk).update(status=AssetComponent.Status.DISPOSED)
        resp = self.client.post(
            f"/api/assets/assets/{asset['id']}/revalue/?company={self.company.id}",
            {"new_book_value": "70000", "event_date": "2027-03-05", "component": component.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class ImpairmentJournalReversalTests(AssetsTestBase):
    """22: عكس قيد اضمحلال من اليومية يفصل السجل عن الأستاذ."""

    def test_impairment_entry_cannot_be_reversed_from_the_journal(self):
        asset = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(asset["id"])
        self._run(2027, 1)
        impaired = self.client.post(
            f"/api/assets/assets/{asset['id']}/impair/?company={self.company.id}",
            {"amount": "20000", "event_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(impaired.status_code, 200, impaired.content)
        adjustment = AssetAdjustment.objects.get(asset_id=asset["id"], kind=AssetAdjustment.Kind.IMPAIRMENT)
        resp = self.client.post(
            f"/api/accounting/journals/{adjustment.journal_entry_id}/reverse/?company={self.company.id}",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.journal_entry.status, "POSTED")


class InsuranceClaimTests(AssetsTestBase):
    """23: قيمة المطالبة بيوم التسجيل لا يوم الحادث، والتسوية لا تُعكس."""

    def _claim(self, **extra):
        payload = {
            "asset": self.asset["id"],
            "incident_date": "2027-01-31",
            "claimed_amount": "50000",
        }
        payload.update(extra)
        return self.client.post(f"/api/assets/insurance-claims/?company={self.company.id}", payload, format="json")

    def setUp(self):
        super().setUp()
        self.asset = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(self.asset["id"])
        self._run(2027, 1)
        self._run(2027, 2)  # مجمع 20000، القيمة الدفترية اليوم 100000

    def test_claim_stores_the_net_book_value_at_the_incident_date(self):
        created = self._claim()
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(Decimal(str(created.data["net_book_value_at_incident"])), Decimal("110000.00"))

    def test_settled_claim_can_be_reversed(self):
        created = self._claim()
        claim_id = created.data["id"]
        rejected = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/reject/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(rejected.status_code, 200, rejected.content)
        disputed = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/dispute/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(disputed.status_code, 200, disputed.content)
        # التسوية تحتاج معتمِدًا غير المنشئ (فصل الأدوار).
        self.client.force_authenticate(user=self.approver)
        settled = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/settle/?company={self.company.id}",
            {"settlement_amount": "40000", "settlement_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(settled.status_code, 200, settled.content)
        reversed_resp = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/reverse-approval/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(reversed_resp.status_code, 200, reversed_resp.content)
        claim = AssetInsuranceClaim.objects.get(pk=claim_id)
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.DISPUTED)


class AcquisitionDateTests(AssetsTestBase):
    """29: تاريخ اقتناء 2030 يُقبل بلا حد."""

    def test_acquisition_date_beyond_the_last_fiscal_year_is_refused(self):
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category().id,
                "name_ar": "أصل مستقبلي",
                "acquisition_date": "2030-01-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class DuplicateIncidentClaimTests(AssetsTestBase):
    """30: منع المطالبة المكررة يُتجاوز بتغيير نوع الحادث."""

    def test_second_claim_for_the_same_incident_with_another_type_is_refused(self):
        asset = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(asset["id"])
        kinds = list(AssetInsuranceClaim.IncidentType.values)
        first = self.client.post(
            f"/api/assets/insurance-claims/?company={self.company.id}",
            {
                "asset": asset["id"],
                "incident_date": "2027-01-05",
                "claimed_amount": "10000",
                "incident_type": kinds[0],
            },
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(
            f"/api/assets/insurance-claims/?company={self.company.id}",
            {
                "asset": asset["id"],
                "incident_date": "2027-01-05",
                "claimed_amount": "10000",
                "incident_type": kinds[1],
            },
            format="json",
        )
        self.assertEqual(second.status_code, 400, second.content)
