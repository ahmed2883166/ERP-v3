"""اختبارات إصلاحات مراجعة 2026-12-12 (دورات العمل):

1) شاشة الأصول كانت تقبل حسابًا من نوع غير مناسب (حساب إيراد كحساب
   إهلاك، حساب مصروف كحساب أصل) فتُرحَّل الإهلاكات على الإيرادات بلا
   أي رفض. الآن يُرفض الطلب برسالة تسمّي الحقل والنوع المطلوب.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from assets.models import Asset, AssetCategory
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name="شركة الأصول", currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="asset-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin


class AssetAccountKindTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.category = AssetCategory.objects.create(
            company=self.company,
            code="VEH",
            name_ar="سيارات",
            asset_account=get_account(self.company, "1400"),
            accumulated_depreciation_account=get_account(self.company, "1410"),
            depreciation_expense_account=get_account(self.company, "6400"),
            disposal_gain_account=get_account(self.company, "4210"),
            disposal_loss_account=get_account(self.company, "6401"),
        )

    def _payload(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "category": self.category.pk,
            "name_ar": "سيارة",
            "acquisition_date": "2026-01-01",
            "depreciation_start_date": "2026-01-01",
            "original_cost": "120000",
            "useful_life_months": 60,
            "asset_account": get_account(self.company, "1400").pk,
            "accumulated_depreciation_account": get_account(self.company, "1410").pk,
            "depreciation_expense_account": get_account(self.company, "6400").pk,
            "disposal_gain_account": get_account(self.company, "4210").pk,
            "disposal_loss_account": get_account(self.company, "6401").pk,
        }
        payload.update(overrides)
        return payload

    def test_correct_kinds_are_accepted(self):
        resp = self.client.post("/api/assets/assets/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Asset.objects.filter(company=self.company).count(), 1)

    def test_revenue_account_as_depreciation_expense_is_rejected(self):
        resp = self.client.post(
            "/api/assets/assets/",
            self._payload(depreciation_expense_account=get_account(self.company, "4100").pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("depreciation_expense_account", resp.data)
        self.assertEqual(Asset.objects.filter(company=self.company).count(), 0)

    def test_expense_account_as_asset_account_is_rejected(self):
        resp = self.client.post(
            "/api/assets/assets/",
            self._payload(asset_account=get_account(self.company, "6000").pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("asset_account", resp.data)

    def test_revenue_account_as_disposal_loss_is_rejected(self):
        resp = self.client.post(
            "/api/assets/assets/",
            self._payload(disposal_loss_account=get_account(self.company, "4300").pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("disposal_loss_account", resp.data)

    def test_category_with_wrong_kind_is_rejected(self):
        resp = self.client.post(
            "/api/assets/categories/",
            {
                "code": "BAD",
                "name_ar": "فئة خاطئة",
                "asset_account": get_account(self.company, "1400").pk,
                "accumulated_depreciation_account": get_account(self.company, "1410").pk,
                "depreciation_expense_account": get_account(self.company, "4000").pk,
                "disposal_gain_account": get_account(self.company, "4210").pk,
                "disposal_loss_account": get_account(self.company, "6401").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("depreciation_expense_account", resp.data)
