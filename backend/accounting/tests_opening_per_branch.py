"""الافتتاحي لكل فرع (قرار أحمد): قيد مستقل لكل فرع + قيد واحد مشترك
بلا فرع للمقر، وميزان الفرع يرى أرصدته."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.opening import opening_entry_status, post_opening_entry
from accounting.services import seed_default_chart, trial_balance
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles

TODAY = datetime.date(2025, 1, 1)


def _lines(debit_account, credit_account, amount):
    return [
        {"account": debit_account, "debit": Decimal(amount), "credit": Decimal("0")},
        {"account": credit_account, "debit": Decimal("0"), "credit": Decimal(amount)},
    ]


class OpeningPerBranchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة فروع")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.b1 = self.company.branches.filter(is_main=True).first()
        self.b2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        self.user = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.b1,
        )
        assign_role(self.user, roles["admin"], self.company, self.b1)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _branch_balance(self, branch, code):
        data = trial_balance(
            self.company,
            date_from=TODAY,
            date_to=datetime.date(2025, 12, 31),
            branch=branch,
        )
        rows = {r["code"]: Decimal(r["closing_balance"]) for r in data["rows"]}
        return rows.get(code, Decimal("0"))

    def test_independent_opening_per_branch(self):
        e1 = post_opening_entry(self.company, _lines("1200", "3100", "10000"), TODAY, branch=self.b1)
        e2 = post_opening_entry(self.company, _lines("1200", "3100", "4000"), TODAY, branch=self.b2)
        self.assertNotEqual(e1.pk, e2.pk)
        self.assertEqual(e1.branch_id, self.b1.pk)
        self.assertEqual(e2.branch_id, self.b2.pk)

        # كل فرع يرى أرصدته في ميزانه.
        self.assertEqual(self._branch_balance(self.b1, "1200"), Decimal("10000.00"))
        self.assertEqual(self._branch_balance(self.b2, "1200"), Decimal("4000.00"))

        # ميزان كل الفروع = مجموع الاثنين (لا تضاعف).
        data = trial_balance(
            self.company, date_from=TODAY, date_to=datetime.date(2025, 12, 31)
        )
        rows = {r["code"]: Decimal(r["closing_balance"]) for r in data["rows"]}
        self.assertEqual(rows["1200"], Decimal("14000.00"))

    def test_second_opening_for_same_branch_refused(self):
        post_opening_entry(self.company, _lines("1200", "3100", "1000"), TODAY, branch=self.b1)
        with self.assertRaises(ValueError) as ctx:
            post_opening_entry(self.company, _lines("1200", "3100", "500"), TODAY, branch=self.b1)
        self.assertIn("الفرع", str(ctx.exception))
        self.assertEqual(self._branch_balance(self.b1, "1200"), Decimal("1000.00"))

    def test_company_level_entry_coexists_with_branch_entries(self):
        post_opening_entry(self.company, _lines("1200", "3100", "1000"), TODAY, branch=self.b1)
        shared = post_opening_entry(
            self.company, _lines("1300", "3100", "7000"), TODAY, branch=None
        )
        self.assertIsNone(shared.branch_id)
        # القيد المشترك لا يظهر في ميزان فرع واحد، لكنه في ميزان الشركة.
        self.assertEqual(self._branch_balance(self.b1, "1300"), Decimal("0"))
        data = trial_balance(self.company, date_from=TODAY, date_to=datetime.date(2025, 12, 31))
        rows = {r["code"]: Decimal(r["closing_balance"]) for r in data["rows"]}
        self.assertEqual(rows["1300"], Decimal("7000.00"))
        self.assertEqual(rows["1200"], Decimal("1000.00"))

    def test_company_level_entry_still_single(self):
        post_opening_entry(self.company, _lines("1300", "3100", "7000"), TODAY, branch=None)
        with self.assertRaises(ValueError) as ctx:
            post_opening_entry(self.company, _lines("1300", "3100", "100"), TODAY, branch=None)
        self.assertIn("بلا فرع", str(ctx.exception))

    def test_status_reports_scope_and_all_entries(self):
        post_opening_entry(self.company, _lines("1200", "3100", "1000"), TODAY, branch=self.b1)
        post_opening_entry(self.company, _lines("1300", "3100", "7000"), TODAY, branch=None)

        company_status = opening_entry_status(self.company, None)
        self.assertTrue(company_status["already_posted"])
        self.assertEqual(company_status["scope"], "company")
        self.assertEqual(company_status["branch_id"], None)
        scopes = {row["branch_id"] for row in company_status["entries"]}
        self.assertEqual(scopes, {None, self.b1.pk})

        b1_status = opening_entry_status(self.company, self.b1)
        self.assertTrue(b1_status["already_posted"])
        self.assertEqual(b1_status["scope"], "branch")
        self.assertEqual(b1_status["branch_id"], self.b1.pk)

        b2_status = opening_entry_status(self.company, self.b2)
        self.assertFalse(b2_status["already_posted"])

    def test_api_status_and_post_per_branch(self):
        resp = self.client.get(f"/api/accounting/opening-entry/?company={self.company.pk}&branch={self.b1.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["already_posted"])
        self.assertEqual(resp.data["scope"], "branch")

        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(TODAY),
                "branch": self.b1.pk,
                "lines": [
                    {"account": "1200", "debit": "1000", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "1000"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        # نفس الفرع مرة ثانية مرفوض، وفرع آخر مسموح.
        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(TODAY),
                "branch": self.b1.pk,
                "lines": [
                    {"account": "1200", "debit": "500", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "500"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الفرع", resp.data["detail"])

        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(TODAY),
                "branch": self.b2.pk,
                "lines": [
                    {"account": "1200", "debit": "700", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "700"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._branch_balance(self.b2, "1200"), Decimal("700.00"))
