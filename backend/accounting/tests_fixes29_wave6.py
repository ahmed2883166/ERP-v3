"""fixes29 wave6 — accounting: نطاق فرع الافتتاحي (حالة وترحيل)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

STATUS_URL = "/api/accounting/opening-entry/"
POST_URL = "/api/accounting/opening-entry/"


def _branch_limited(company, branch, username):
    role = Role.objects.create(company=company, code=f"acc_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="accounting"):
        if permission.action == "branch_all":
            continue
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(user, role, company, branch)
    return user


class OpeningEntryBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الافتتاحي", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        self.limited = _branch_limited(self.company, self.branch, "acc_limited")
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_status_of_another_branch_is_forbidden(self):
        resp = self.client.get(STATUS_URL, {"branch": self.other.pk})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_status_of_own_branch_is_allowed(self):
        resp = self.client.get(STATUS_URL, {"branch": self.branch.pk})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_status_of_the_whole_company_needs_company_wide(self):
        resp = self.client.get(STATUS_URL, {"branch": "all"})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_posting_another_branch_opening_is_forbidden(self):
        lines = [
            {
                "account": get_account(self.company, "1000").pk,
                "debit": "1000",
                "credit": "0",
            },
            {
                "account": get_account(self.company, "3100").pk,
                "debit": "0",
                "credit": "1000",
            },
        ]
        resp = self.client.post(
            POST_URL,
            {"entry_date": "2025-01-01", "branch": self.other.pk, "lines": lines},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="opening").exists())

    def test_posting_company_wide_opening_needs_company_wide(self):
        lines = [
            {"account": get_account(self.company, "1000").pk, "debit": "1000", "credit": "0"},
            {"account": get_account(self.company, "3100").pk, "debit": "0", "credit": "1000"},
        ]
        resp = self.client.post(POST_URL, {"entry_date": "2025-01-01", "lines": lines}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


class AccountDeactivateAndDeleteTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الحسابات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="acc_admin2", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2025)
        self.account = get_account(self.company, "6000")
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=datetime.date(2025, 2, 1),
            description="مصروف",
            lines=[
                {"account": self.account, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type="test",
            source_id="JE-ACC-1",
            branch=self.branch,
            confirm_negative_treasury=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_deactivating_an_account_with_entries_is_refused(self):
        resp = self.client.patch(f"/api/accounting/accounts/{self.account.pk}/", {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_active", resp.json())
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_active)

    def test_deleting_an_account_with_entries_is_400_not_500(self):
        resp = self.client.delete(f"/api/accounting/accounts/{self.account.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(type(self.account).objects.filter(pk=self.account.pk).exists())
