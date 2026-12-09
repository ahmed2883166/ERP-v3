"""نطاق الفرع في مطابقة البنك.

المطابقة تخصّ حساب بنك تابعًا لفرع: مستخدم محدود بفرع لا يقرأ
مطابقة فرع آخر ولا يعدّلها ولا يكملها ولا يعيد فتحها ولا يحذفها،
ولا ينشئ مطابقة على بنك فرع آخر ولو أرسل رقم حسابه. المسار السليم
(بنك فرعه) يمرّ كما كان، وصاحب «كل الفروع» يرى فروع الشركة كلها.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount

from .models import BankReconciliation
from .services import create_reconciliation

LIST_URL = "/api/reconciliation/reconciliations/"


def _ids(response):
    data = response.data
    rows = data["results"] if isinstance(data, dict) and "results" in data else data
    return sorted(row["id"] for row in rows)


class ReconciliationBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة المطابقة", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2027)
        self.accountant = self._user("accountant", self.branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        self.bank = self._bank("بنك الفرع الأول", self.branch)
        self.other_bank = self._bank("بنك الفرع الثاني", self.other_branch)
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2027,
            month=1,
            statement_balance="0",
            created_by=self.accountant,
        )
        self.other_recon = create_reconciliation(
            company=self.company,
            treasury_account=self.other_bank,
            year=2027,
            month=1,
            statement_balance="0",
            created_by=self.accountant,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def _bank(self, name, branch):
        return TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=branch,
        )

    def _grant_delete(self):
        """دور المحاسب الافتراضي بلا حذف مطابقة — يُمنح للاختبار فقط."""
        from permissions.models import Permission, RolePermission

        perm = Permission.objects.get(module__code="reconciliation", action="delete")
        RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=perm)

    # ---------------------------------------------------------- قراءة
    def test_list_shows_only_own_branch(self):
        resp = self.client.get(LIST_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.recon.id])

    def test_detail_of_another_branch_is_404(self):
        resp = self.client.get(f"{LIST_URL}{self.other_recon.id}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_detail_of_own_branch_passes(self):
        resp = self.client.get(f"{LIST_URL}{self.recon.id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["id"], self.recon.id)

    # ---------------------------------------------------------- تعديل
    def test_edit_of_another_branch_is_404(self):
        resp = self.client.patch(f"{LIST_URL}{self.other_recon.id}/", {"statement_balance": "500"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.other_recon.refresh_from_db()
        self.assertEqual(self.other_recon.statement_balance, 0)

    def test_edit_of_own_branch_passes(self):
        resp = self.client.patch(f"{LIST_URL}{self.recon.id}/", {"statement_balance": "500"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.statement_balance, 500)

    def test_delete_of_another_branch_is_404(self):
        self._grant_delete()
        resp = self.client.delete(f"{LIST_URL}{self.other_recon.id}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertTrue(BankReconciliation.objects.filter(pk=self.other_recon.pk).exists())

    def test_delete_of_own_branch_passes(self):
        self._grant_delete()
        resp = self.client.delete(f"{LIST_URL}{self.recon.id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(BankReconciliation.objects.filter(pk=self.recon.pk).exists())

    # ---------------------------------------------------------- إكمال/فتح
    def test_complete_and_reopen_of_own_branch_pass(self):
        resp = self.client.post(f"{LIST_URL}{self.recon.id}/complete/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.COMPLETED)
        resp = self.client.post(f"{LIST_URL}{self.recon.id}/reopen/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.DRAFT)

    def test_complete_of_another_branch_is_404_and_leaves_it_draft(self):
        resp = self.client.post(f"{LIST_URL}{self.other_recon.id}/complete/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.other_recon.refresh_from_db()
        self.assertEqual(self.other_recon.status, BankReconciliation.Status.DRAFT)

    def test_reopen_of_another_branch_is_404(self):
        complete = self.client.post(f"{LIST_URL}{self.other_recon.id}/complete/")
        self.assertEqual(complete.status_code, 404, complete.content)
        resp = self.client.post(f"{LIST_URL}{self.other_recon.id}/reopen/")
        self.assertEqual(resp.status_code, 404, resp.content)

    # ---------------------------------------------------------- إنشاء
    def test_create_on_another_branch_bank_is_refused(self):
        resp = self.client.post(
            LIST_URL,
            {"treasury_account": self.other_bank.pk, "year": 2027, "month": 2, "statement_balance": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        self.assertFalse(BankReconciliation.objects.filter(treasury_account=self.other_bank, month=2).exists())

    def test_create_on_own_branch_bank_passes(self):
        resp = self.client.post(
            LIST_URL,
            {"treasury_account": self.bank.pk, "year": 2027, "month": 2, "statement_balance": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(BankReconciliation.objects.filter(treasury_account=self.bank, month=2).exists())

    # ---------------------------------------------------------- شركة أخرى
    def test_other_company_is_denied(self):
        other_company = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(other_company)
        activate_core_modules(other_company)
        other_roles = seed_default_roles(other_company)
        other_branch = other_company.branches.filter(is_main=True).first()
        outsider = User.objects.create_user(
            username="outsider",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=other_company,
            branch=other_branch,
        )
        assign_role(outsider, other_roles["accountant"], other_company, other_branch)
        client = APIClient()
        client.force_authenticate(user=outsider)
        resp = client.get(LIST_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [])
        self.assertEqual(client.get(f"{LIST_URL}{self.recon.id}/").status_code, 404)
        self.assertEqual(client.post(f"{LIST_URL}{self.recon.id}/complete/").status_code, 404)
        self.assertEqual(
            client.patch(f"{LIST_URL}{self.recon.id}/", {"statement_balance": "1"}, format="json").status_code,
            404,
        )
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.DRAFT)

    # ---------------------------------------------------------- كل الفروع
    def test_branch_all_user_still_sees_every_branch(self):
        admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.get(f"{LIST_URL}?branch=all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), sorted([self.recon.id, self.other_recon.id]))
