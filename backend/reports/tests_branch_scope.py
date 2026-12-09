"""نطاق الفرع في تقارير الأرصدة والحركة المالية.

القواعد المفحوصة:
- المستخدم المحدود بفرع (بلا branch:all) يرى افتراضيًا فرعه هو فقط:
  ميزان المراجعة، كشف الحركة (دفتر الأستاذ العام)، وميزان شاشة
  المحاسبة — كلها على فرعه لا على الشركة.
- اختيار فرع آخر بالرقم لمستخدم محدود = 403، واختيار all يعود إلى
  فرعه هو لا إلى كل الفروع.
- «كل الفروع» (شاملة القيود بلا فرع) لمدير الشركة أو حامل
  branch:all فقط، وبها تظهر قيود الفرعين والقيود بلا فرع معًا.
- مستخدم بلا فرع وبلا الصلاحية = 403 صريح، لا كل الفروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from core.models import Branch, User
from core.services import create_fiscal_year
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

YEAR = 2026
DAY = datetime.date(YEAR, 6, 15)


class ReportBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.admin = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        create_fiscal_year(self.company, YEAR)
        roles = seed_default_roles(self.company)
        # دور إضافي بنفس صلاحيات المحاسب + branch:all — لمستخدم يُختبر
        # به مسار الصلاحية الصريحة لا مسار حقل role=admin.
        branch_all_role = Role.objects.create(company=self.company, code="branch_all_mgr", name_ar="مدير كل الفروع")
        for rp in RolePermission.objects.filter(role=roles["accountant"]):
            RolePermission.objects.get_or_create(role=branch_all_role, permission=rp.permission)
        roles["branch_all_mgr"] = branch_all_role
        self.roles = roles
        # المحاسب الافتراضي قد لا يملك reports:view — نمنحها حتى يُختبر
        # نطاق الفرع لا غياب الصلاحية أصلًا.
        view_perm = Permission.objects.get(module__code="reports", action="view")
        RolePermission.objects.get_or_create(role=roles["accountant"], permission=view_perm)
        self.limited = self._user("limited", self.branch_a)
        # مستخدم عنده branch:all صريحة عبر دوره (حقل role عنده محاسب،
        # فالصلاحية وحدها هي ما يفتح كل الفروع).
        self.branch_all = self._user("branch_all", self.branch_a)
        RolePermission.objects.get_or_create(
            role=roles["branch_all_mgr"],
            permission=Permission.objects.get(module__code="core", action="branch_all"),
        )
        self.no_branch = User.objects.create_user(
            username="no_branch",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=None,
        )
        assign_role(self.no_branch, roles["accountant"], self.company, None)
        self._entry(self.branch_a, "500")
        self._entry(self.branch_b, "900")
        self._entry(None, "200")

    def _user(self, username, branch):
        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        role = self.roles["branch_all_mgr"] if username == "branch_all" else self.roles["accountant"]
        assign_role(user, role, self.company, branch)
        return user

    def _entry(self, branch, amount):
        post_journal(
            company=self.company,
            entry_date=DAY,
            description=f"قيد فرع {branch.pk if branch else 'بلا فرع'}",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            branch=branch,
        )

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _trial_balance(self, user, **params):
        query = {"company": self.company.pk, "date_from": f"{YEAR}-01-01", "date_to": f"{YEAR}-12-31"}
        query.update(params)
        return self._client(user).get("/api/reports/trial-balance/", query)

    def test_limited_user_default_trial_balance_is_own_branch(self):
        resp = self._trial_balance(self.limited)
        self.assertEqual(resp.status_code, 200, resp.content)
        # فرع أ وحده: 500 — لا 1400 (الفرعان) ولا 1600 (شامل بلا فرع).
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("500.00"), resp.data["totals"])
        self.assertEqual(Decimal(resp.data["totals"]["credit"]), Decimal("500.00"), resp.data["totals"])

    def test_limited_user_cannot_read_another_branch(self):
        resp = self._trial_balance(self.limited, branch=self.branch_b.pk)
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_limited_user_all_falls_back_to_own_branch(self):
        resp = self._trial_balance(self.limited, branch="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("500.00"), resp.data["totals"])

    def test_branch_all_permission_sees_every_branch_including_branchless(self):
        resp = self._trial_balance(self.branch_all)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("1600.00"), resp.data["totals"])

    def test_admin_sees_every_branch_by_default(self):
        resp = self._trial_balance(self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("1600.00"), resp.data["totals"])

    def test_user_without_branch_and_without_permission_is_denied(self):
        resp = self._trial_balance(self.no_branch)
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_limited_user_general_ledger_is_own_branch(self):
        resp = self._client(self.limited).get(
            "/api/reports/general-ledger/",
            {
                "company": self.company.pk,
                "account": "1000",
                "date_from": f"{YEAR}-01-01",
                "date_to": f"{YEAR}-12-31",
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch_id"], self.branch_a.pk, resp.data["branch_id"])
        self.assertEqual(len(resp.data["lines"]), 1, resp.data["lines"])
        self.assertEqual(Decimal(resp.data["closing_balance"]), Decimal("500.00"), resp.data["closing_balance"])

    def test_accounting_trial_balance_default_is_own_branch(self):
        resp = self._client(self.limited).get(
            "/api/accounting/trial-balance/",
            {"company": self.company.pk, "date_from": f"{YEAR}-01-01", "date_to": f"{YEAR}-12-31"},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["totals"]["debit"]), Decimal("500.00"), resp.data["totals"])
