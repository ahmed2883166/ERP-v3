"""بنود موديول الخزينة — دفعة ١٩ ديسمبر.

M-108: مستخدم فرع يقدر يختار وجهة تحويل في فرع آخر من الشاشة — القائمة
الجديدة `transfer-destinations` ترجع كل حسابات الشركة (بلا أرصدة) لمن يملك
صلاحية الترحيل، والمصدر يبقى مقيّدًا بفرع المستخدم كما في الخدمة.
"""

from rest_framework.test import APIClient
from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class TransferDestinationsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.branch_a = self.company.branches.filter(is_main=True).first()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        self.cash_a = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch_a,
        )
        self.cash_b = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch_b,
        )
        roles = seed_default_roles(self.company)
        self.user = User.objects.create_user(
            username="branch-a",
            password="pass1234",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch_a,
        )
        assign_role(self.user, roles["accountant"], self.company, self.branch_a)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _get(self, branch=None):
        path = f"/api/treasury/accounts/transfer-destinations/?company={self.company.pk}"
        if branch is not None:
            path += f"&branch={branch.pk}"
        return self.client.get(path)

    def test_branch_user_sees_other_branch_accounts_as_destinations(self):
        resp = self._get(self.branch_a)
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.json()}
        # القائمة العادية مفلترة بالفرع، لكن الوجهات تشمل كل الفروع.
        self.assertIn(self.cash_a.pk, ids)
        self.assertIn(self.cash_b.pk, ids)
        row_b = [row for row in resp.json() if row["id"] == self.cash_b.pk][0]
        self.assertEqual(row_b["branch_name"], "فرع ب")
        # بلا أرصدة في القائمة — بيانات تعريفية فقط.
        self.assertNotIn("balance", row_b)

    def test_regular_account_list_stays_branch_scoped(self):
        resp = self.client.get(f"/api/treasury/accounts/?company={self.company.pk}&branch={self.branch_a.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        rows = rows.get("results", rows) if isinstance(rows, dict) else rows
        ids = {row["id"] for row in rows}
        self.assertIn(self.cash_a.pk, ids)
        self.assertNotIn(self.cash_b.pk, ids)
