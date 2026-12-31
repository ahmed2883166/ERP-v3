"""بنود الأنشطة: الشاشة التي تخص نشاطًا لا تظهر ولا تُخدَم لشركة نشاطها مختلف.

شاشات أعمار ذمم المرضى (طبي) وأعمار مقاولي الباطن (مقاولات) وتقارير
المبيعات والمخزون (تجارة) تعيش في موديولات النواة المفعّلة لكل شركة؛
القاعدة في core/activity_scope تحصرها بنشاطها، والسيرفر يرفض الوصول.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.activity_scope import (
    ActivityScopeError,
    assert_activity_active,
    company_has_activity,
    visible_menus_for_company,
)
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules, get_company_menus
from permissions.services import assign_role, seed_default_roles


def make_company(activities=(), country="EG", username="admin"):
    company = create_company_with_setup(name=unique_company_name(), country=country)
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    for activity in activities:
        activate_activity(company, activity)
    company.activities = list(activities)
    company.save(update_fields=["activities"])
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, user


class ActivityMenuScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.retail_company, cls.retail_user = make_company(["retail"], username="retail_admin")
        cls.medical_company, cls.medical_user = make_company(["medical"], username="medical_admin")
        cls.bare_company, cls.bare_user = make_company([], username="bare_admin")

    def _paths(self, company):
        return {m["path"] for m in get_company_menus(company)}

    def test_retail_company_has_no_medical_or_contracting_items(self):
        paths = self._paths(self.retail_company)
        self.assertNotIn("/reports/medical-receivables-aging", paths)
        self.assertNotIn("/reports/subcontractor-payables", paths)
        # بنود التجارة موجودة.
        self.assertIn("/reports/sales-by-product", paths)
        self.assertIn("/warehouses/warehouses", paths)

    def test_medical_company_has_medical_item_and_no_retail_items(self):
        paths = self._paths(self.medical_company)
        self.assertIn("/reports/medical-receivables-aging", paths)
        self.assertNotIn("/reports/sales-by-product", paths)
        self.assertNotIn("/warehouses/warehouses", paths)
        self.assertNotIn("/procurement/landed-costs", paths)

    def test_company_without_activity_sees_neither(self):
        paths = self._paths(self.bare_company)
        self.assertNotIn("/reports/medical-receivables-aging", paths)
        self.assertNotIn("/reports/sales-by-product", paths)
        self.assertNotIn("/warehouses/warehouses", paths)
        # القوائم المالية الأساسية تبقى لكل شركة.
        self.assertIn("/reports/income-statement", paths)
        self.assertIn("/reports/balance-sheet", paths)

    def test_my_menus_api_respects_activity(self):
        client = APIClient()
        client.force_authenticate(user=self.retail_user)
        resp = client.get("/api/modules/my-menus/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn("/reports/medical-receivables-aging", {m["path"] for m in resp.data})

    def test_visible_menus_helper(self):
        menus = [
            {"key": "medical", "activity": "medical"},
            {"key": "sales", "activity": "retail"},
            {"key": "core"},
        ]
        self.assertEqual([m["key"] for m in visible_menus_for_company(self.retail_company, menus)], ["sales", "core"])

    def test_activity_rule(self):
        self.assertTrue(company_has_activity(self.retail_company, "retail"))
        self.assertFalse(company_has_activity(self.retail_company, "medical"))
        with self.assertRaises(ActivityScopeError):
            assert_activity_active(self.retail_company, "medical")


class ActivityServerGateTests(TestCase):
    """الوصول المباشر للشاشة مرفوض على السيرفر، لا مخفي في الواجهة فقط."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company(["retail"])

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_medical_report_is_rejected_for_retail_company(self):
        resp = self.client.get("/api/reports/medical-receivables-aging/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("طبي", str(resp.data["detail"]))

    def test_contracting_report_is_rejected_for_retail_company(self):
        resp = self.client.get("/api/reports/subcontractor-payables/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_retail_reports_stay_available(self):
        resp = self.client.get("/api/reports/sales-by-product/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get("/api/reports/stock/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_financial_statements_stay_available_for_every_company(self):
        resp = self.client.get("/api/reports/income-statement/")
        self.assertEqual(resp.status_code, 200, resp.content)
