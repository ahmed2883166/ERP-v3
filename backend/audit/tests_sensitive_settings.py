"""اختبارات انحدار: كل تغيير حسّاس يُسجَّل في سجل التدقيق بمن ومتى وقبل/بعد.

المجموعة: بيانات الشركة والرقم الضريبي، تفعيل/تعطيل موديول، سنة مالية،
كود ضريبي ونسبته، سعر صرف، ربط حساب محاسبي.

كل اختبار هنا يفشل على الكود قبل الإصلاح (لا سطر تدقيق أصلًا) ويمر بعده،
ويتحقق من الفاعل والوقت والقيم القديمة والجديدة، ومن أن السطر لا يظهر
لشركة أخرى.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, seed_default_chart
from audit.models import AuditLog
from core.models import Currency, User
from core.services import create_company_with_setup
from core.tests_branch_scoping import make_company
from modules.services import is_module_active
from permissions.services import assign_role, seed_default_roles
from tax.models import TaxCode
from tax.services import seed_tax_codes


def make_second_company():
    """شركة ثانية بمستخدم مدير — لإثبات عزل سجل التدقيق."""
    company = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
    seed_default_chart(company)
    branch = company.branches.filter(is_main=True).first()
    roles = seed_default_roles(company)
    user = User.objects.create_user(
        username="other-admin",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class SensitiveSettingsAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _last(self, resource_type, action=None):
        qs = AuditLog.objects.filter(resource_type=resource_type, company=self.company)
        if action:
            qs = qs.filter(action=action)
        return qs.order_by("-id").first()

    def _changes(self, entry):
        return {row["field"]: (row["old"], row["new"]) for row in entry.details["changes"]}

    # ١. بيانات الشركة والرقم الضريبي
    def test_company_data_and_tax_number_change_is_audited(self):
        url = f"/api/core/companies/{self.company.pk}/"
        resp = self.client.patch(
            url,
            {"name": "شركة الاختبار الحديثة", "tax_number": "123456789"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("company", "update")
        self.assertIsNotNone(entry, "تعديل بيانات الشركة لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.details.get("event"), "company_updated")
        changes = self._changes(entry)
        self.assertEqual(changes["name"], (self.company.name, "شركة الاختبار الحديثة"))
        self.assertEqual(changes["tax_number"], ("", "123456789"))
        self.assertEqual(entry.user_id, self.user.pk)
        self.assertEqual(entry.details.get("actor_username"), self.user.username)
        self.assertIsNotNone(entry.created_at)

    # ٢. تفعيل/تعطيل موديول
    def test_module_activation_and_deactivation_are_audited(self):
        self.assertFalse(is_module_active(self.company, "medical"))
        resp = self.client.post("/api/modules/activate/", {"code": "medical"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("company_module", "update")
        self.assertIsNotNone(entry, "تفعيل موديول لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.details.get("event"), "module_activated")
        self.assertEqual(entry.details.get("module"), "medical")
        self.assertIs(entry.details.get("old_value"), False)
        self.assertIs(entry.details.get("new_value"), True)
        self.assertEqual(entry.user_id, self.user.pk)

        resp = self.client.post("/api/modules/deactivate/", {"code": "medical"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("company_module", "update")
        self.assertEqual(entry.details.get("event"), "module_deactivated")
        self.assertIs(entry.details.get("old_value"), True)
        self.assertIs(entry.details.get("new_value"), False)

    # ٣. سنة مالية
    def test_fiscal_year_create_update_delete_are_audited(self):
        resp = self.client.post(
            "/api/core/fiscal-years/",
            # سنة أبعد من سنة اليوم: مساعد الاختبار يفتح سنة اليوم والسنة
            # السابقة، فاسم «2027» صار موجودًا بالفعل.
            {"name": "2031", "start_date": "2031-01-01", "end_date": "2031-12-31"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        fiscal_year_id = resp.data["id"]
        entry = self._last("fiscal_year", "create")
        self.assertIsNotNone(entry, "إنشاء سنة مالية لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.details["snapshot"]["name"], "2031")
        self.assertEqual(entry.details["snapshot"]["start_date"], "2031-01-01")

        resp = self.client.patch(
            f"/api/core/fiscal-years/{fiscal_year_id}/",
            {"name": "2031م"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("fiscal_year", "update")
        self.assertEqual(entry.details["changes"], [{"field": "name", "key": "name", "old": "2031", "new": "2031م"}])

        resp = self.client.delete(f"/api/core/fiscal-years/{fiscal_year_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        entry = self._last("fiscal_year", "delete")
        self.assertIsNotNone(entry, "حذف سنة مالية لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.object_id, fiscal_year_id)

    # ٤. كود ضريبي ونسبته
    def test_tax_code_create_and_rate_change_are_audited(self):
        seed_tax_codes(self.company)
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {"code": "VAT-99", "name": "كود اختبار", "rate": "9.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        entry = self._last("tax_code", "create")
        self.assertIsNotNone(entry, "إنشاء كود ضريبي لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.details["snapshot"]["code"], "VAT-99")

        code = TaxCode.objects.filter(company=self.company, code="VAT-14").first()
        resp = self.client.patch(f"/api/tax/tax-codes/{code.pk}/", {"rate": "15.00"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("tax_code", "update")
        self.assertEqual(self._changes(entry)["rate"], ("14.00", "15.00"))
        self.assertEqual(entry.user_id, self.user.pk)

    # ٥. سعر صرف
    def test_exchange_rate_create_and_update_are_audited(self):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار أمريكي"})
        resp = self.client.post(
            "/api/currency/rates/",
            {"currency": usd.pk, "rate_date": "2026-12-13", "rate": "48.500000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        rate_id = resp.data["id"]
        entry = self._last("exchange_rate", "create")
        self.assertIsNotNone(entry, "إدخال سعر صرف لم يُسجَّل في سجل التدقيق")
        self.assertEqual(entry.details["snapshot"]["rate"], "48.500000")

        resp = self.client.patch(f"/api/currency/rates/{rate_id}/", {"rate": "49.100000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("exchange_rate", "update")
        self.assertEqual(self._changes(entry)["rate"], ("48.500000", "49.100000"))

    # ٦. ربط حساب محاسبي
    def test_account_mapping_change_is_audited(self):
        accounting_settings(self.company)
        account = ChartOfAccount.objects.filter(company=self.company, kind=ChartOfAccount.Kind.REVENUE).first()
        resp = self.client.patch(
            "/api/accounting/account-settings/",
            {"unbilled_revenue_account": account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("accounting_settings", "update")
        self.assertIsNotNone(entry, "تغيير ربط حساب محاسبي لم يُسجَّل في سجل التدقيق")
        changes = self._changes(entry)
        self.assertIn("unbilled_revenue_account_id", changes)
        self.assertEqual(changes["unbilled_revenue_account_id"], (None, account.pk))
        self.assertEqual(entry.user_id, self.user.pk)

    # عزل: سطر تدقيق شركةٍ لا يظهر لمدير شركة أخرى (404 على البطاقة)
    def test_audit_rows_are_invisible_to_another_company(self):
        resp = self.client.patch(
            f"/api/core/companies/{self.company.pk}/",
            {"tax_number": "123456789"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        entry = self._last("company", "update")
        self.assertIsNotNone(entry)

        other_company, other_branch, other_user = make_second_company()
        other_client = APIClient()
        other_client.force_authenticate(user=other_user)

        detail = other_client.get(f"/api/audit/logs/{entry.pk}/")
        self.assertEqual(detail.status_code, 404, detail.content)
        listing = other_client.get("/api/audit/logs/", format="json")
        self.assertEqual(listing.status_code, 200, listing.content)
        ids = {row["id"] for row in listing.data["results"]}
        self.assertNotIn(entry.pk, ids)
