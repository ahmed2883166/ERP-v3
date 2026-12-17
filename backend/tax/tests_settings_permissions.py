"""fixes78: إعدادات الضرائب المشتركة (أكواد الضرائب ونسب الخصم) لا يعدّلها
دور فرعي — القراءة تبقى بصلاحية tax:view، والكتابة تحتاج نطاق الشركة كلها."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, get_user_permissions, seed_default_roles
from tax.models import TaxCode, WithholdingTaxRate
from tax.services import seed_tax_codes, seed_wht_rates


class TaxSettingsPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()

        cls.admin = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)

        # محاسب مسند لفرع واحد: عنده tax:manage بلا نطاق كل الفروع.
        cls.accountant = User.objects.create_user(
            username="acc",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.accountant, cls.roles["accountant"], cls.company, cls.branch)

        cls.codes = {c.code: c for c in seed_tax_codes(cls.company)}
        cls.rates = list(seed_wht_rates(cls.company))

    def setUp(self):
        self.client = APIClient()

    # ---- المحاسب الفرعي: يقرأ ولا يكتب ----

    def test_branch_accountant_has_tax_manage_but_not_branch_all(self):
        """الصلاحية وحدها لم تكن تكفي — الثغرة كانت هنا."""
        perms = get_user_permissions(self.accountant, self.company, self.branch)
        self.assertIn("tax:manage", perms)
        self.assertNotIn("core:branch_all", perms)
        self.assertNotIn("branch:all", perms)

    def test_branch_accountant_can_read_tax_codes(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get("/api/tax/tax-codes/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), len(self.codes))

    def test_branch_accountant_cannot_create_tax_code(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {"code": "VAT-99", "name": "كود فرعي", "rate": "7.35", "category": "GENERAL", "is_recoverable": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(TaxCode.objects.filter(company=self.company, code="VAT-99").exists())

    def test_branch_accountant_cannot_edit_tax_code(self):
        code = self.codes["VAT-14"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.patch(f"/api/tax/tax-codes/{code.pk}/", {"rate": "15"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        code.refresh_from_db()
        self.assertEqual(code.rate, Decimal("14"))

    def test_branch_accountant_cannot_delete_tax_code(self):
        code = self.codes["VAT-5-SCHEDULE"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.delete(f"/api/tax/tax-codes/{code.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(TaxCode.objects.filter(pk=code.pk).exists())

    def test_branch_accountant_can_read_wht_rates_but_not_write(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get("/api/tax/wht-rates/")
        self.assertEqual(resp.status_code, 200, resp.content)

        rate = self.rates[0]
        resp = self.client.patch(f"/api/tax/wht-rates/{rate.pk}/", {"rate": "7"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        rate.refresh_from_db()
        self.assertNotEqual(rate.rate, Decimal("7"))

        resp = self.client.post(
            "/api/tax/wht-rates/",
            {"name": "نسبة فرعية", "rate": "2", "is_active": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(WithholdingTaxRate.objects.filter(company=self.company, name="نسبة فرعية").exists())

    def test_branch_accountant_cannot_delete_wht_rate(self):
        rate = self.rates[-1]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.delete(f"/api/tax/wht-rates/{rate.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(WithholdingTaxRate.objects.filter(pk=rate.pk).exists())

    # ---- صاحب النطاق الكامل: يمر ----

    def test_company_admin_can_create_edit_delete_tax_code(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/tax/tax-codes/",
            {"code": "VAT-99", "name": "كود مدير", "rate": "7.35", "category": "GENERAL", "is_recoverable": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        code_id = resp.data["id"]
        self.assertEqual(TaxCode.objects.get(pk=code_id, company=self.company).rate, Decimal("7.35"))

        resp = self.client.patch(f"/api/tax/tax-codes/{code_id}/", {"rate": "15"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.delete(f"/api/tax/tax-codes/{code_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_company_admin_can_write_wht_rate(self):
        self.client.force_authenticate(user=self.admin)
        rate = self.rates[0]
        resp = self.client.patch(f"/api/tax/wht-rates/{rate.pk}/", {"rate": "7"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rate.refresh_from_db()
        self.assertEqual(rate.rate, Decimal("7"))
