"""ربط حسابات فئة الأصل بالأصول + مزامنتها بعد تغيير الفئة.

الفئة تحمل خمسة حسابات (الأصل، مجمع الإهلاك، مصروف الإهلاك، أرباح وخسائر
الاستبعاد). الأصل يرثها وقت الإنشاء، وتغييرها على الفئة يُزامن الأصول التي
ورثتها فقط، ولا يُنشئ البرنامج أي حساب في دليل الشركة من نفسه: الفئة
الناقصة والافتراضي الغائب يرفعان رسالة واضحة.
"""

from decimal import Decimal

from assets.models import Asset, AssetCategory
from accounting.models import ChartOfAccount
from accounting.services import get_account
from core.testing import unique_company_name

from .tests import AssetsTestBase


def _account(company, code, name, kind):
    return ChartOfAccount.objects.create(company=company, code=code, name_ar=name, kind=kind)


class AssetCategoryAccountsTests(AssetsTestBase):
    def test_asset_inherits_category_accounts(self):
        category = self._category("equipment")
        vehicles_expense = _account(self.company, "6450", "إهلاك معدات", ChartOfAccount.Kind.EXPENSE)
        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"depreciation_expense_account": vehicles_expense.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = self._create_asset()
        asset = self._asset(data["id"])
        self.assertEqual(asset.depreciation_expense_account_id, vehicles_expense.id)
        # الباقي على الحسابات الافتراضية لأن الفئة لا تحددها.
        self.assertEqual(asset.asset_account.code, "1400")

    def test_category_without_accounts_uses_defaults_and_reports_missing(self):
        category = self._category("land")
        resp = self.client.get(f"/api/assets/categories/{category.id}/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["missing_accounts"]), 5)

    def test_missing_default_account_is_clear_error_and_creates_nothing(self):
        # فئة بلا حسابات + دليل بلا حساب الإهلاك الافتراضي: رسالة واضحة،
        # ولا يُنشأ الحساب تلقائيًا في شجرة العميل.
        category = self._category("other")
        ChartOfAccount.objects.filter(company=self.company, code="6400").delete()
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": category.id,
                "name_ar": "أصل بلا حساب",
                "acquisition_date": "2027-01-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مصروف الإهلاك", str(resp.data))
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="6400").exists())

    def test_category_update_syncs_inherited_assets_only(self):
        category = self._category("equipment")
        inherited = self._create_asset()
        manual = self._create_asset()
        own_account = _account(self.company, "6460", "إهلاك خاص", ChartOfAccount.Kind.EXPENSE)
        resp = self.client.patch(
            f"/api/assets/assets/{manual['id']}/?company={self.company.id}",
            {"depreciation_expense_account": own_account.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._asset(manual["id"]).accounts_source, Asset.AccountsSource.MANUAL)

        new_expense = _account(self.company, "6450", "إهلاك معدات", ChartOfAccount.Kind.EXPENSE)
        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"depreciation_expense_account": new_expense.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["accounts_sync"]["updated"], 1)
        self.assertEqual(resp.data["accounts_sync"]["skipped"], 1)
        self.assertEqual(self._asset(inherited["id"]).depreciation_expense_account_id, new_expense.id)
        self.assertEqual(self._asset(manual["id"]).depreciation_expense_account_id, own_account.id)

    def test_manual_sync_action_can_force_all_assets(self):
        category = self._category("equipment")
        asset = self._create_asset()
        own_account = _account(self.company, "6460", "إهلاك خاص", ChartOfAccount.Kind.EXPENSE)
        self.client.patch(
            f"/api/assets/assets/{asset['id']}/?company={self.company.id}",
            {"depreciation_expense_account": own_account.id},
            format="json",
        )
        new_expense = _account(self.company, "6450", "إهلاك معدات", ChartOfAccount.Kind.EXPENSE)
        self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"depreciation_expense_account": new_expense.id},
            format="json",
        )
        # بلا force: الأصل المحدد يدويًا لا يُمسّ.
        resp = self.client.post(
            f"/api/assets/categories/{category.id}/sync-accounts/?company={self.company.id}", {}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["updated"], 0)
        self.assertEqual(self._asset(asset["id"]).depreciation_expense_account_id, own_account.id)
        # بـ force: يُفرض حساب الفئة بقرار صريح.
        resp = self.client.post(
            f"/api/assets/categories/{category.id}/sync-accounts/?company={self.company.id}",
            {"force": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(self._asset(asset["id"]).depreciation_expense_account_id, new_expense.id)

    def test_asset_created_with_explicit_account_is_marked_manual(self):
        expense = _account(self.company, "6470", "إهلاك آخر", ChartOfAccount.Kind.EXPENSE)
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category().id,
                "name_ar": "أصل بحساب صريح",
                "acquisition_date": "2027-01-01",
                "original_cost": "5000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "depreciation_expense_account": expense.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._asset(resp.data["id"]).accounts_source, Asset.AccountsSource.MANUAL)
        self.assertEqual(self._asset(resp.data["id"]).depreciation_expense_account_id, expense.id)


class UnlinkedAssetAccountTests(AssetsTestBase):
    """بانر فئات الأصول: حسابات شجرة الأصول بلا فئة تربطها."""

    def setUp(self):
        super().setUp()
        root = get_account(self.company, "1400")
        self.child = _account(self.company, "1401", "أثاث ومفروشات", ChartOfAccount.Kind.ASSET)
        self.child.parent = root
        self.child.save(update_fields=["parent"])

    def _unlinked(self):
        resp = self.client.get(f"/api/assets/categories/unlinked/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_child_account_of_asset_tree_is_listed(self):
        rows = {(row["code"], row["field"]) for row in self._unlinked()}
        self.assertIn(("1401", "asset_account"), rows)
        self.assertNotIn(("1400", "asset_account"), rows)

    def test_adopt_creates_category_and_links_account(self):
        resp = self.client.post(
            f"/api/assets/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": self.child.id, "field": "asset_account"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        category = AssetCategory.objects.get(company=self.company, code="cat-1401")
        self.assertEqual(category.asset_account_id, self.child.id)
        self.assertNotIn("1401", {row["code"] for row in self._unlinked()})
