"""عزل الفروع في الأصول: قراءة إهلاك فرع آخر، تعديل مكوّناته، عكس
استبعاده، ونقل أصله — كلها مرفوضة على مسار الكتابة لا على القائمة وحدها.

القاعدة المطبَّقة: السجل التابع لفرع مقصور على فرعه قراءةً وكتابةً،
ومستخدم «كل الفروع» (branch:all) يعمل كما كان عبر الفروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from assets.models import Asset, AssetCategory, AssetComponent
from assets.services import (
    create_asset_movement,
    reverse_disposal,
    seed_asset_categories,
)
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة عزل الأصول", currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="admin-assets", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def rows(resp):
    """صفوف قائمة مُصفَّحة أو غير مُصفَّحة."""
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))  # إهلاك 2027-01/02 ماضٍ
class AssetsBranchIsolationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.branch3 = Branch.objects.create(company=self.company, name="فرع ثالث")
        # مستخدم محدود بفرع (محاسب فرع ثانٍ) — بلا صلاحية «كل الفروع».
        self.user = User.objects.create_user(
            username="acc-b2", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch2
        )
        assign_role(self.user, self.roles["accountant"], self.company, self.branch2)
        create_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2027, 1, 1),
            description="تمويل",
            created_by=self.admin,
        )
        seed_asset_categories(self.company)
        # مفيش حساب افتراضي في الكود: فئات الجذر تربط حساباتها هنا.
        for category in AssetCategory.objects.filter(company=self.company, parent__isnull=True):
            for field, code in (
                ("asset_account", "1400"),
                ("accumulated_depreciation_account", "1410"),
                ("depreciation_expense_account", "6400"),
                ("disposal_gain_account", "4210"),
                ("disposal_loss_account", "6401"),
            ):
                setattr(category, field, get_account(self.company, code))
            category.save()
        self.asset_main = self._asset(self.branch, "أصل الفرع الرئيسي", "100")
        self.asset_second = self._asset(self.branch2, "أصل الفرع الثاني", "200")
        self._acquire(self.asset_main)
        self._acquire(self.asset_second)

    # ------------------------------------------------------------ أدوات
    def _category(self):
        return AssetCategory.objects.get(company=self.company, code="equipment")

    def _asset(self, branch, name, cost):
        resp = self.client.post(
            "/api/assets/assets/",
            {
                "branch": branch.id,
                "category": self._category().id,
                "acquisition_date": "2027-01-01",
                "original_cost": cost,
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _acquire(self, asset):
        # صاحب «كل الفروع» يعمل على فرع الأصل بترويسة all (القائمة مصفّاة بفرعه افتراضيًا).
        resp = self.client.post(
            f"/api/assets/assets/{asset['id']}/acquire_cash/",
            {"treasury_account": self.cash.id},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def _as_branch_user(self):
        self.client.force_authenticate(user=self.user)

    def _as_admin(self):
        self.client.force_authenticate(user=self.admin)

    # ------------------------------------------- ١) تفاصيل إهلاك فرع آخر
    def test_depreciation_list_is_branch_scoped(self):
        resp = self.client.post("/api/assets/depreciation-runs/", {"year": 2027, "month": 1}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self._as_branch_user()
        resp = self.client.get("/api/assets/depreciations/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        assets = {row["asset"] for row in rows(resp)}
        self.assertEqual(assets, {self.asset_second["id"]})
        # صاحب «كل الفروع» يرى الفروع كلها كما كان.
        self._as_admin()
        resp = self.client.get("/api/assets/depreciations/", format="json")
        self.assertEqual({row["asset"] for row in rows(resp)}, {self.asset_main["id"], self.asset_second["id"]})

    # ---------------------------------------- ٢) تعديل مكوّنات أصل فرع آخر
    def test_component_of_other_branch_is_hidden_and_refused(self):
        component = AssetComponent.objects.create(
            asset=Asset.objects.get(pk=self.asset_main["id"]),
            code="C1",
            name_ar="مكوّن",
            original_cost=Decimal("10"),
            useful_life_months=12,
        )
        self._as_branch_user()
        resp = self.client.get("/api/assets/components/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(rows(resp), [])
        resp = self.client.patch(f"/api/assets/components/{component.pk}/", {"name_ar": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(
            "/api/assets/components/",
            {
                "asset": self.asset_main["id"],
                "code": "C2",
                "original_cost": "10",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(AssetComponent.objects.filter(code="C2").exists())

    # -------------------------------------- ٣) عكس استبعاد أصل فرع آخر
    def test_disposal_reversal_of_other_branch_is_refused(self):
        # الاستبعاد بتاريخ ماضٍ (٢٠٢٧-٠٢-٢٨ < TEST_TODAY 2027-03-01): قاعدة
        # «لا مستند مالي بتاريخ لم يأت بعد» (core.posting_dates.assert_not_future
        # في dispose_asset) صحيحة ومقصودة، وتاريخ ٢٠٢٧-٠٦-٣٠ القديم كان يخالفها.
        # الغرض من التست كما هو: عكس استبعاد فرع آخر مرفوض على المسارين.
        resp = self.client.post(
            f"/api/assets/assets/{self.asset_main['id']}/dispose/",
            {"disposal_date": "2027-02-28", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        disposal_id = resp.data["id"]
        self._as_branch_user()
        resp = self.client.post(f"/api/assets/disposals/{disposal_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        # والخدمة نفسها ترفض ولو عُرف رقم المستند.
        from assets.models import AssetDisposal

        with self.assertRaises(ValueError):
            reverse_disposal(AssetDisposal.objects.get(pk=disposal_id), user=self.user, branch=self.branch2)
        self._as_admin()
        resp = self.client.post(f"/api/assets/disposals/{disposal_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_future_disposal_date_is_refused(self):
        """القاعدة اللي كسرها تاريخ التست القديم — مقاسة صراحةً."""
        resp = self.client.post(
            f"/api/assets/assets/{self.asset_main['id']}/dispose/",
            {"disposal_date": "2027-06-30", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("في المستقبل", str(resp.data))
        self.assertEqual(Asset.objects.get(pk=self.asset_main["id"]).status, Asset.Status.ACTIVE)

    # ------------------------- ٤) إنشاء/إكمال نقل أصل من فرع آخر
    def test_movement_from_other_branch_is_refused(self):
        self._as_branch_user()
        resp = self.client.post(
            "/api/assets/movements/",
            {
                "asset": self.asset_main["id"],
                "to_branch": self.branch2.pk,
                "movement_date": "2027-03-01",
                "reason": "نقل",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        with self.assertRaises(ValueError):
            create_asset_movement(
                self.company,
                Asset.objects.get(pk=self.asset_main["id"]),
                to_branch=self.branch2,
                movement_date=datetime.date(2027, 3, 1),
                user=self.user,
                branch=self.branch2,
            )

    def test_movement_completion_by_unrelated_branch_is_refused(self):
        self._as_admin()
        resp = self.client.post(
            "/api/assets/movements/",
            {
                "asset": self.asset_main["id"],
                "to_branch": self.branch3.pk,
                "movement_date": "2027-03-01",
                "reason": "نقل",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        movement_id = resp.data["id"]
        self._as_branch_user()
        # النقل لا يظهر لفرع ثالث أصلًا، والخدمة ترفضه ولو عُرف رقمه.
        resp = self.client.post(f"/api/assets/movements/{movement_id}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        from assets.models import AssetMovement
        from assets.services import complete_asset_movement

        with self.assertRaises(ValueError):
            complete_asset_movement(AssetMovement.objects.get(pk=movement_id), user=self.user, branch=self.branch2)
        asset = Asset.objects.get(pk=self.asset_main["id"])
        self.assertEqual(asset.branch_id, self.branch.pk)

    def test_movement_to_own_branch_can_be_received(self):
        """فرع الوجهة يستقبل النقل الوارد إليه (لا ينقل أصل غيره لثالث)."""
        self._as_admin()
        resp = self.client.post(
            "/api/assets/movements/",
            {
                "asset": self.asset_main["id"],
                "to_branch": self.branch2.pk,
                "movement_date": "2027-03-01",
                "reason": "نقل",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self._as_branch_user()
        resp = self.client.post(f"/api/assets/movements/{resp.data['id']}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Asset.objects.get(pk=self.asset_main["id"]).branch_id, self.branch2.pk)

    # ------------------------------ ٥) تشغيل الإهلاك لا يمسّ فرعًا آخر
    def test_depreciation_run_posts_own_branch_only(self):
        self._as_branch_user()
        resp = self.client.post("/api/assets/depreciation-runs/", {"year": 2027, "month": 2}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["asset"] for row in resp.data["posted"]}, {self.asset_second["code"]})
        self._as_admin()
        resp = self.client.get("/api/assets/depreciations/", format="json")
        assets = {row["asset"] for row in rows(resp) if row["period_date"] == "2027-02-28"}
        self.assertEqual(assets, {self.asset_second["id"]})

    # ------------------------------------------ ٦) تقرير السجل مقصور
    def test_register_report_is_branch_scoped(self):
        self._as_branch_user()
        resp = self.client.get("/api/assets/reports/register/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["code"] for row in resp.data["rows"]], [self.asset_second["code"]])
        self._as_admin()
        resp = self.client.get("/api/assets/reports/register/", format="json")
        self.assertEqual(
            {row["code"] for row in resp.data["rows"]}, {self.asset_main["code"], self.asset_second["code"]}
        )

    # ------------------------------------ ٧) إنشاء/نقل أصل لفرع آخر
    def test_asset_create_in_other_branch_is_refused(self):
        self._as_branch_user()
        resp = self.client.post(
            "/api/assets/assets/",
            {
                "branch": self.branch.pk,
                "category": self._category().id,
                "acquisition_date": "2027-01-01",
                "original_cost": "50",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(Asset.objects.filter(name_ar="أصل في فرع آخر").exists())

    def test_asset_branch_change_is_refused_for_branch_user(self):
        self._as_branch_user()
        resp = self.client.patch(
            f"/api/assets/assets/{self.asset_second['id']}/", {"branch": self.branch.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Asset.objects.get(pk=self.asset_second["id"]).branch_id, self.branch2.pk)
        # وصاحب «كل الفروع» يعدّل كما كان.
        self._as_admin()
        resp = self.client.patch(
            f"/api/assets/assets/{self.asset_second['id']}/",
            {"branch": self.branch.pk},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Asset.objects.get(pk=self.asset_second["id"]).branch_id, self.branch.pk)
