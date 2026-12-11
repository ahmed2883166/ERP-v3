"""حارس «كل الفروع» على كتابة الموازنات (بند في مراجعة ERP-v3).

سطور الموازنة بلا حقل فرع: السطر يعمل به كل فرع، فتعديله من فرع واحد
يغيّر موازنة الشركة كلها. كانت تكفيها budgets:manage وحدها، فصار
مدير فرع واحد يكتب موازنة الشركة. الآن الكتابة تحتاج صلاحية كل
الفروع كأكواد الضرائب والإعدادات المحاسبية، والقراءة تبقى كما هي.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from budgets.models import BudgetLine
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, get_user_permissions, seed_default_roles

LINES_URL = "/api/budgets/lines/"


class BudgetAllBranchesGuardTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الموازنات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # محاسب فرع: عنده budgets:manage بلا صلاحية كل الفروع.
        self.accountant = self._user("acc2", self.other_branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        # صلاحية الموازنات وحدها (بلا كل الفروع) — وهي الثغرة نفسها.
        self._grant(self.roles["accountant"], [("budgets", "view"), ("budgets", "manage")])
        self.client = APIClient()
        self.fiscal_year = create_fiscal_year(self.company, 2027)
        self.account = get_account(self.company, "6100")
        self.line = BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fiscal_year,
            account=self.account,
            month=1,
            amount=Decimal("1000"),
        )

    def _grant(self, role, pairs):
        """منح صلاحيات إضافية للدور داخل الاختبار.

        أدوار الشركة الافتراضية تتغيّر (حُذف currency:manage وbudgets:manage
        من دور المحاسب في تشديد لاحق)، فالاختبار يمنح ما يحتاجه صراحةً
        بدل الاعتماد على محتوى الدور المزروع.
        """
        for module_code, action in pairs:
            permission = Permission.objects.get(module__code=module_code, action=action)
            RolePermission.objects.get_or_create(role=role, permission=permission)

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def test_branch_accountant_has_budgets_manage_but_not_branch_all(self):
        perms = get_user_permissions(self.accountant, self.company, self.other_branch)
        self.assertIn("budgets:manage", perms)
        self.assertNotIn("branch:all", perms)

    def test_branch_accountant_can_read_budget_lines(self):
        self.client.force_authenticate(user=self.accountant)
        # القائمة صارت تطلب السنة المالية (سطور سنة واحدة)؛ المقصود هنا
        # صلاحية القراءة لمدير فرع، فتُطلب سنة الشركة نفسها.
        resp = self.client.get(f"{LINES_URL}?fiscal_year={self.fiscal_year.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_accountant_cannot_create_budget_line(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(
            LINES_URL,
            {"fiscal_year": self.fiscal_year.pk, "account": self.account.pk, "month": 2, "amount": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(BudgetLine.objects.filter(month=2).exists())

    def test_branch_accountant_cannot_edit_or_delete_budget_line(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.patch(f"{LINES_URL}{self.line.pk}/", {"amount": "9"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.delete(f"{LINES_URL}{self.line.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.amount, Decimal("1000"))

    def test_branch_accountant_cannot_save_grid(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(
            f"{LINES_URL}save-grid/",
            {"fiscal_year": self.fiscal_year.pk, "lines": [{"account": self.account.pk, "month": 3, "amount": "700"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(BudgetLine.objects.filter(month=3).exists())

    def test_admin_can_still_write_and_save_grid(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            LINES_URL,
            {"fiscal_year": self.fiscal_year.pk, "account": self.account.pk, "month": 2, "amount": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"{LINES_URL}save-grid/",
            {"fiscal_year": self.fiscal_year.pk, "lines": [{"account": self.account.pk, "month": 3, "amount": "700"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["saved"], 1)
