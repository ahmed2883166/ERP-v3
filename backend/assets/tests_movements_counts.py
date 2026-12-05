"""اختبارات نقل الأصول بين الفروع/الأمناء + الجرد الفعلي المقارن (البند 9).

قواعد مثبتة هنا:
- النقل مرحلتان (مفتوح ← مكتمل/ملغى)؛ الإكمال وحده يطبّق الوجهة على الأصل.
- أصل مستبعد لا يُنقل؛ ونقل مفتوح واحد فقط لكل أصل.
- الجرد الفعلي يقارن المتوقع بالمعدود (موجود/مفقود/منقول)، والتسوية
  سطرًا سطرًا: تأكيد نقل (ينشئ نقلًا مكتملًا)، تصحيح عدّ، تثبيت فقدان
  بملاحظة — دون استبعاد تلقائي للأصل المفقود.
"""
import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from core.models import Branch
from hr.models import Employee
from hr.services import assign_default_components

from assets.models import AssetMovement, AssetPhysicalInventory
from assets.tests import AssetsTestBase, make_user


class MovementCountTestBase(AssetsTestBase):
    def _branch(self, name="فرع ثانٍ"):
        return Branch.objects.create(
            company=self.company, name=name, is_main=False)

    def _employee(self, code="E001", name="موظف اختبار"):
        employee = Employee.objects.create(
            company=self.company, code=code, full_name_ar=name,
            branch=self.branch, hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency)
        assign_default_components(employee)
        return employee

    def _acquired_asset(self, location="مخزن أ", custodian="أمين أول"):
        data = self._create_asset()
        self._fund(self.cash, "200000")
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        asset.location = location
        asset.custodian = custodian
        asset.save(update_fields=["location", "custodian"])
        return asset

    def _move_url(self, suffix=""):
        return f"/api/assets/movements/{suffix}?company={self.company.id}"

    def _create_movement(self, asset, **body):
        payload = {"asset": asset.id, "movement_date": "2027-02-01"}
        payload.update(body)
        return self.client.post(self._move_url(), payload, format="json")

    def _inventory_url(self, suffix=""):
        return (f"/api/assets/physical-inventories/{suffix}"
                f"?company={self.company.id}")

    def _create_inventory(self, **body):
        payload = {"count_date": "2027-02-10"}
        payload.update(body)
        return self.client.post(self._inventory_url(), payload, format="json")


class AssetMovementTests(MovementCountTestBase):
    def test_create_open_movement_snapshots_current_place(self):
        asset = self._acquired_asset()
        branch2 = self._branch()
        resp = self._create_movement(
            asset, to_branch=branch2.id, to_location="مخزن ب",
            to_custodian="أمين ثانٍ", reason="إعادة توزيع")
        self.assertEqual(resp.status_code, 201, resp.content)
        # الرقم من المفتاح (AMV-#####) — لا يُفترض 00001 لأن تسلسل
        # PostgreSQL لا يتراجع بين الاختبارات.
        self.assertRegex(resp.data["document_number"], r"^AMV-\d{5}$")
        self.assertEqual(resp.data["status"], "OPEN")
        self.assertEqual(resp.data["from_branch"], self.branch.id)
        self.assertEqual(resp.data["from_location"], "مخزن أ")
        self.assertEqual(resp.data["from_custodian"], "أمين أول")
        # الأصل لم يتغير بعد — التطبيق عند الإكمال فقط.
        asset.refresh_from_db()
        self.assertEqual(asset.branch_id, self.branch.id)
        self.assertEqual(asset.location, "مخزن أ")

    def test_complete_applies_destination_to_asset(self):
        asset = self._acquired_asset()
        branch2 = self._branch()
        resp = self._create_movement(
            asset, to_branch=branch2.id, to_location="مخزن ب",
            to_custodian="أمين ثانٍ")
        movement_id = resp.data["id"]
        resp = self.client.post(
            self._move_url(f"{movement_id}/complete/"), {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "COMPLETED")
        asset.refresh_from_db()
        self.assertEqual(asset.branch_id, branch2.id)
        self.assertEqual(asset.location, "مخزن ب")
        self.assertEqual(asset.custodian, "أمين ثانٍ")

    def test_second_open_movement_refused(self):
        asset = self._acquired_asset()
        branch2 = self._branch()
        resp = self._create_movement(asset, to_branch=branch2.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._create_movement(asset, to_location="مكان آخر")
        self.assertEqual(resp.status_code, 400)
        # بعد الإكمال يجوز نقل جديد.
        movement = AssetMovement.objects.get(asset=asset)
        self.client.post(
            self._move_url(f"{movement.id}/complete/"), {}, format="json")
        resp = self._create_movement(asset, to_location="مكان ثالث")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_same_destination_refused(self):
        asset = self._acquired_asset()
        resp = self._create_movement(
            asset, to_branch=self.branch.id, to_location="مخزن أ",
            to_custodian="أمين أول")
        self.assertEqual(resp.status_code, 400)

    def test_cancel_open_movement_leaves_asset_untouched(self):
        asset = self._acquired_asset()
        branch2 = self._branch()
        resp = self._create_movement(asset, to_branch=branch2.id)
        movement_id = resp.data["id"]
        resp = self.client.post(
            self._move_url(f"{movement_id}/cancel/"), {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CANCELLED")
        asset.refresh_from_db()
        self.assertEqual(asset.branch_id, self.branch.id)
        # إكمال الملغى مرفوض، وحذف المكتمل مرفوض.
        resp = self.client.post(
            self._move_url(f"{movement_id}/complete/"), {}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp = self._create_movement(asset, to_location="مكان جديد")
        movement2 = resp.data["id"]
        self.client.post(
            self._move_url(f"{movement2}/complete/"), {}, format="json")
        resp = self.client.delete(self._move_url(f"{movement2}/"))
        self.assertEqual(resp.status_code, 400)

    def test_disposed_asset_cannot_move(self):
        asset = self._acquired_asset()
        resp = self.client.post(
            f"/api/assets/assets/{asset.id}/dispose/"
            f"?company={self.company.id}",
            {"disposal_date": "2027-02-05", "proceeds": "0"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._create_movement(asset, to_location="مكان آخر")
        self.assertEqual(resp.status_code, 400)

    def test_move_to_employee_sets_custodian_to_employee_name(self):
        asset = self._acquired_asset()
        employee = self._employee(name="محمد أحمد")
        resp = self._create_movement(asset, to_employee=employee.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.post(
            self._move_url(f"{resp.data['id']}/complete/"), {}, format="json")
        asset.refresh_from_db()
        self.assertEqual(asset.custodian, "محمد أحمد")

    def test_asset_movement_history_endpoint(self):
        asset = self._acquired_asset()
        self._create_movement(asset, to_location="مخزن ب")
        movement = AssetMovement.objects.get(asset=asset)
        self.client.post(
            self._move_url(f"{movement.id}/complete/"), {}, format="json")
        resp = self.client.get(
            f"/api/assets/assets/{asset.id}/movements/"
            f"?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["status"], "COMPLETED")

    def test_viewer_cannot_create_movement_accountant_can(self):
        asset = self._acquired_asset()
        viewer = make_user(self.company, self.branch, "viewer1",
                           "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(self._move_url(), {
            "asset": asset.id, "movement_date": "2027-02-01",
            "to_location": "مكان آخر"}, format="json")
        self.assertEqual(resp.status_code, 403)
        resp = client.get(self._move_url())
        self.assertEqual(resp.status_code, 200)
        accountant = make_user(self.company, self.branch, "acc1",
                               "accountant", self.roles)
        client.force_authenticate(user=accountant)
        resp = client.post(self._move_url(), {
            "asset": asset.id, "movement_date": "2027-02-01",
            "to_location": "مكان آخر"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class PhysicalInventoryTests(MovementCountTestBase):
    def _complete(self, inventory_id):
        return self.client.post(
            self._inventory_url(f"{inventory_id}/complete/"), {},
            format="json")

    def _line(self, inventory_id, asset):
        inventory = AssetPhysicalInventory.objects.get(pk=inventory_id)
        return inventory.lines.get(asset=asset)

    def test_create_inventory_lines_only_acquired_assets(self):
        acquired = self._acquired_asset()
        self._create_asset()  # غير مقتنًى — لا يدخل الجرد.
        resp = self._create_inventory()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertRegex(resp.data["document_number"], r"^APC-\d{5}$")
        self.assertEqual(len(resp.data["lines"]), 1)
        line = resp.data["lines"][0]
        self.assertEqual(line["asset"], acquired.id)
        self.assertEqual(line["expected_location"], "مخزن أ")
        self.assertEqual(line["counted_location"], "مخزن أ")
        self.assertEqual(line["result"], "FOUND")

    def test_branch_scoped_inventory(self):
        branch2 = self._branch()
        asset1 = self._acquired_asset()
        asset2 = self._create_asset()
        self._fund(self.cash, "200000")
        self._acquire_cash(asset2["id"])
        asset2_obj = self._asset(asset2["id"])
        asset2_obj.branch = branch2
        asset2_obj.save(update_fields=["branch"])
        resp = self._create_inventory(branch=branch2.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)
        self.assertEqual(resp.data["lines"][0]["asset"], asset2_obj.id)
        self.assertEqual(resp.data["branch"], branch2.id)

    def test_mark_line_recomputes_result(self):
        asset = self._acquired_asset()
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line = self._line(inventory_id, asset)
        # تغيير الموقع → منقول.
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"counted_location": "مخزن ب"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["result"], "MOVED")
        # عدم الوجود → مفقود.
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"found": False}, format="json")
        self.assertEqual(resp.data["result"], "MISSING")

    def test_complete_summary_and_found_lines_auto_resolved(self):
        asset1 = self._acquired_asset(location="مخزن أ")
        asset2 = self._acquired_asset(location="مخزن ب")
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line2 = self._line(inventory_id, asset2)
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line2.id}/mark/"),
            {"found": False}, format="json")
        resp = self._complete(inventory_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["total"], 2)
        self.assertEqual(resp.data["found"], 1)
        self.assertEqual(resp.data["missing"], 1)
        self.assertEqual(resp.data["unresolved"], 1)
        self.assertEqual(resp.data["missing_codes"], [asset2.code])
        line1 = self._line(inventory_id, asset1)
        self.assertTrue(line1.resolved)
        line2.refresh_from_db()
        self.assertFalse(line2.resolved)

    def test_resolve_moved_confirm_move_creates_completed_movement(self):
        asset = self._acquired_asset()
        branch2 = self._branch()
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line = self._line(inventory_id, asset)
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"counted_branch": branch2.id, "counted_location": "مخزن ب"},
            format="json")
        self._complete(inventory_id)
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "CONFIRM_MOVE"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["resolved"])
        self.assertEqual(resp.data["resolution"], "CONFIRM_MOVE")
        self.assertIsNotNone(resp.data["movement"])
        movement = AssetMovement.objects.get(pk=resp.data["movement"])
        self.assertEqual(movement.status, "COMPLETED")
        self.assertEqual(movement.from_branch_id, self.branch.id)
        self.assertEqual(movement.to_branch_id, branch2.id)
        asset.refresh_from_db()
        self.assertEqual(asset.branch_id, branch2.id)
        self.assertEqual(asset.location, "مخزن ب")

    def test_resolve_moved_correct_count_restores_expected(self):
        asset = self._acquired_asset()
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line = self._line(inventory_id, asset)
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"counted_location": "مخزن ب"}, format="json")
        self._complete(inventory_id)
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "CORRECT_COUNT"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["result"], "FOUND")
        self.assertEqual(resp.data["counted_location"], "مخزن أ")
        asset.refresh_from_db()
        self.assertEqual(asset.location, "مخزن أ")

    def test_resolve_missing_requires_note_and_keeps_asset_active(self):
        asset = self._acquired_asset()
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line = self._line(inventory_id, asset)
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"found": False}, format="json")
        self._complete(inventory_id)
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "MARK_MISSING"}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "MARK_MISSING",
             "note": "غير موجود في المخزن — قيد البحث"},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["resolved"])
        asset.refresh_from_db()
        self.assertEqual(asset.status, "ACTIVE")

    def test_resolve_rules_rejected_for_wrong_result(self):
        asset = self._acquired_asset()
        resp = self._create_inventory()
        inventory_id = resp.data["id"]
        line = self._line(inventory_id, asset)
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"counted_location": "مخزن ب"}, format="json")
        self._complete(inventory_id)
        # تثبيت فقدان لسطر منقول مرفوض.
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "MARK_MISSING", "note": "x"}, format="json")
        self.assertEqual(resp.status_code, 400)
        # تسوية قبل الإتمام مرفوضة.
        resp2 = self._create_inventory()
        inventory2 = resp2.data["id"]
        line2 = self._line(inventory2, asset)
        resp = self.client.post(
            self._inventory_url(f"{inventory2}/lines/{line2.id}/resolve/"),
            {"resolution": "CORRECT_COUNT"}, format="json")
        self.assertEqual(resp.status_code, 400)
        # تعديل سطر بعد الإتمام مرفوض.
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/mark/"),
            {"counted_location": "مخزن ج"}, format="json")
        self.assertEqual(resp.status_code, 400)
        # تسوية السطر مرتين مرفوضة.
        self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "CORRECT_COUNT"}, format="json")
        resp = self.client.post(
            self._inventory_url(f"{inventory_id}/lines/{line.id}/resolve/"),
            {"resolution": "CORRECT_COUNT"}, format="json")
        self.assertEqual(resp.status_code, 400)
