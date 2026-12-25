"""نطاق الفرع في قائمة جرد الأصول — بند 49 (+ بند 65).

الجرد مستند على مستوى الشركة، لكن أسطره أصول فروع: الإنشاء والملخص
يُصفّيان بالفرع، وكانت القائمة تُرجع أسطر كل الفروع وإحصاء المفقود منها
لمستخدم محدود بفرع. هنا نُثبّت تساوي الثلاثة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from assets.models import AssetCategory, AssetCount
from assets.services import seed_asset_categories
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


# السنة المالية ٢٠٢٧ والتمويل بتاريخ 2027-01-01: الساعة الافتراضية في التستات هي
# اليوم الحقيقي، فحركة الخزينة تصير «مستقبلًا» ويرفضها حارس التواريخ. تثبيت
# الساعة على نهاية ٢٠٢٧ يجعل المستند ماضيًا كما كان حين كُتب الاختبار.
@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class AssetCountBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة جرد الأصول", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = User.objects.create_user(
            username="admin-count", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        # محاسب الفرع الثاني: يملك صلاحيات الأصول بلا «كل الفروع».
        self.accountant = User.objects.create_user(
            username="acc-count-b2", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch2
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch2)
        create_fiscal_year(self.company, 2027)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        seed_asset_categories(self.company)
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2027, 1, 1),
            description="تمويل",
            created_by=self.admin,
        )
        self.cash = cash
        self.asset_main = self._asset(self.branch, "أصل الفرع الرئيسي", "100")
        self.asset_second = self._asset(self.branch2, "أصل الفرع الثاني", "200")

    def _asset(self, branch, name, cost):
        resp = self.admin_client.post(
            "/api/assets/assets/",
            {
                "branch": branch.id,
                "category": self._category().id,
                # الاسم مولّد من الشجرة (١٩ ديسمبر) فصار للقراءة فقط.
                "acquisition_date": "2027-01-01",
                "original_cost": cost,
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        acquired = self.admin_client.post(
            f"/api/assets/assets/{resp.data['id']}/acquire_cash/",
            {"treasury_account": self.cash.id},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(acquired.status_code, 200, acquired.content)
        return resp.data

    def _category(self):
        return AssetCategory.objects.get(company=self.company, code="equipment")

    def _company_count(self):
        """جرد على مستوى الشركة ينشئه المدير: أسطره أصول الفرعين."""
        resp = self.admin_client.post("/api/assets/counts/", {"count_date": "2027-01-15"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 2)
        return resp.data["id"]

    def test_branch_user_list_shows_own_branch_lines_only(self):
        count_id = self._company_count()
        resp = self.client.get("/api/assets/counts/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(row for row in rows(resp) if row["id"] == count_id)
        self.assertEqual({line["asset"] for line in row["lines"]}, {self.asset_second["id"]})
        self.assertEqual(row["missing_count"], 0)

    def test_admin_list_still_shows_every_branch(self):
        count_id = self._company_count()
        resp = self.admin_client.get("/api/assets/counts/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(row for row in rows(resp) if row["id"] == count_id)
        self.assertEqual({line["asset"] for line in row["lines"]}, {self.asset_main["id"], self.asset_second["id"]})

    def test_missing_count_matches_list_scope(self):
        count_id = self._company_count()
        line = AssetCount.objects.get(pk=count_id).lines.get(asset_id=self.asset_main["id"])
        line.found = False
        line.save(update_fields=["found"])
        resp = self.client.get("/api/assets/counts/", format="json")
        row = next(row for row in rows(resp) if row["id"] == count_id)
        self.assertEqual(row["missing_count"], 0)
        resp = self.admin_client.get("/api/assets/counts/", format="json")
        row = next(row for row in rows(resp) if row["id"] == count_id)
        self.assertEqual(row["missing_count"], 1)

    def test_list_and_summary_agree_for_branch_user(self):
        count_id = self._company_count()
        summary = self.client.get(f"/api/assets/counts/{count_id}/summary/", format="json")
        self.assertEqual(summary.status_code, 200, summary.content)
        self.assertEqual(summary.data["total"], 1)
        resp = self.client.get("/api/assets/counts/", format="json")
        row = next(row for row in rows(resp) if row["id"] == count_id)
        self.assertEqual(len(row["lines"]), 1)
        self.assertEqual(row["missing_count"], summary.data["missing"])

    def test_branch_user_create_covers_own_branch_only(self):
        resp = self.client.post("/api/assets/counts/", {"count_date": "2027-02-01"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual({line["asset"] for line in resp.data["lines"]}, {self.asset_second["id"]})

    def test_branch_user_cannot_complete_company_count(self):
        count_id = self._company_count()
        count = AssetCount.objects.get(pk=count_id)
        count.lines.filter(asset_id=self.asset_main["id"]).update(found=False)
        resp = self.client.post(f"/api/assets/counts/{count_id}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        count.refresh_from_db()
        self.assertEqual(count.status, AssetCount.Status.DRAFT)

        resp = self.admin_client.post(f"/api/assets/counts/{count_id}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["missing_codes"], [self.asset_main["code"]])
        count.refresh_from_db()
        self.assertEqual(count.status, AssetCount.Status.COMPLETED)

    def test_branch_user_completes_only_own_count(self):
        resp = self.client.post("/api/assets/counts/", {"count_date": "2027-02-01"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        count = AssetCount.objects.get(pk=resp.data["id"])
        count.lines.update(found=False)
        resp = self.client.post(f"/api/assets/counts/{count.pk}/complete/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["missing_codes"], [self.asset_second["code"]])
        count.refresh_from_db()
        self.assertEqual(count.status, AssetCount.Status.COMPLETED)

    def test_branch_user_cannot_edit_company_count_metadata_or_set_status_directly(self):
        count_id = self._company_count()
        path = f"/api/assets/counts/{count_id}/"
        resp = self.client.patch(path, {"notes": "local note"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.admin_client.patch(path, {"status": AssetCount.Status.COMPLETED}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(AssetCount.objects.get(pk=count_id).status, AssetCount.Status.DRAFT)

    def test_branchless_user_denied(self):
        branchless = User.objects.create_user(
            username="acc-count-nobranch", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=None
        )
        client = APIClient()
        client.force_authenticate(user=branchless)
        resp = client.get("/api/assets/counts/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
