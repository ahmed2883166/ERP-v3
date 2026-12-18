"""تجميع مطابقة الخزائن المشتركة + عزل تقارير الخزينة والتحويل بالفرع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, Period, User
from core.services import create_fiscal_year
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
    treasury_reconciliation,
)


class TreasuryBranchReportsTransferTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.admin = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        roles = seed_default_roles(self.company)
        # المحاسب الافتراضي بلا treasury:reverse — نمنحها لدوره في
        # الاختبار حتى يُختبر عزل الفرع لا غياب الصلاحية أصلًا.
        perm = Permission.objects.get(module__code="treasury", action="reverse")
        RolePermission.objects.get_or_create(role=roles["accountant"], permission=perm)
        self.user_a = self._branch_user("user_a", self.branch_a, roles)
        self.user_b = self._branch_user("user_b", self.branch_b, roles)
        self.today = timezone.localdate()
        self.cash_a = self._treasury("صندوق أ", self.branch_a, "1000")
        self.cash_b = self._treasury("صندوق ب", self.branch_b, "1000")

    def _branch_user(self, username, branch, roles):
        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        assign_role(user, roles["accountant"], self.company, branch)
        return user

    def _treasury(self, name, branch, code, kind="CASH"):
        return TreasuryAccount.objects.create(
            company=self.company, name=name, branch=branch, kind=kind, account=get_account(self.company, code)
        )

    def _receipt(self, treasury, amount):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.admin,
        )

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_shared_gl_account_aggregated_once(self):
        self._receipt(self.cash_a, "20000")
        self._receipt(self.cash_b, "30000")
        rows = treasury_reconciliation(self.company)
        self.assertEqual(len(rows), 1, rows)
        row = rows[0]
        self.assertEqual(set(row["treasury_accounts"]), {self.cash_a.pk, self.cash_b.pk})
        self.assertEqual(Decimal(row["current_balance"]), Decimal("50000"))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("50000"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0"))
        self.assertTrue(row["reconciled"], row)

    def test_reconciliation_api_branch_user_sees_own_branch_only(self):
        self._receipt(self.cash_a, "20000")
        self._receipt(self.cash_b, "30000")
        resp = self._client(self.user_b).get("/api/treasury/accounts/reconciliation/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1, resp.data)
        row = resp.data[0]
        self.assertEqual(row["treasury_accounts"], [self.cash_b.pk])
        self.assertEqual(Decimal(row["current_balance"]), Decimal("30000"))
        self.assertEqual(Decimal(row["gl_balance"]), Decimal("30000"))
        self.assertTrue(row["reconciled"], row)
        # طلب فرع آخر صراحة مرفوض لمستخدم الفرع.
        resp = self._client(self.user_b).get(
            "/api/treasury/accounts/reconciliation/", HTTP_X_BRANCH=str(self.branch_a.pk)
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_negative_weekly_api_branch_user_sees_own_branch_only(self):
        for treasury, amount in ((self.cash_a, "700"), (self.cash_b, "900")):
            post_treasury_transaction(
                company=self.company,
                treasury_account=treasury,
                kind="PAYMENT",
                amount=Decimal(amount),
                transaction_date=self.today,
                counterpart_account=get_account(self.company, "6000"),
                created_by=self.admin,
                confirm_negative_treasury=True,
            )
        resp = self._client(self.user_b).get("/api/treasury/transactions/negative-weekly/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1, resp.data)
        self.assertEqual(resp.data["rows"][0]["branch_id"], self.branch_b.pk)
        self.assertEqual(Decimal(resp.data["rows"][0]["resulting_balance"]), Decimal("-900.00"))

    def test_interbranch_transfer_visible_to_both_create_reverse_restricted(self):
        self._receipt(self.cash_a, "10000")
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash_a,
            to_account=self.cash_b,
            amount=Decimal("4000"),
            transfer_date=self.today,
            created_by=self.admin,
        )
        for user in (self.user_a, self.user_b):
            resp = self._client(user).get("/api/treasury/transfers/")
            self.assertEqual(resp.status_code, 200, resp.content)
            rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
            self.assertEqual([r["id"] for r in rows], [transfer.pk])
        # التحويل بين الفروع مدعوم: مستخدم فرع أ يُحوّل من خزينته إلى
        # خزينة فرع ب (M-108) — القيد على المصدر وحده.
        self._receipt(self.cash_a, "1000")
        before_b = TreasuryAccount.objects.get(pk=self.cash_b.pk).current_balance
        resp = self._client(self.user_a).post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash_a.pk,
                "to_account": self.cash_b.pk,
                "amount": "100",
                "transfer_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash_b.refresh_from_db()
        self.assertEqual(self.cash_b.current_balance, before_b + Decimal("100"))

        # لكن لا يُخرج مالًا من خزينة فرع آخر: المصدر خارج نطاقه.
        resp = self._client(self.user_b).post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash_a.pk,
                "to_account": self.cash_b.pk,
                "amount": "50",
                "transfer_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المصدر", resp.data["detail"])
        # فرع الاستقبال يرى التحويل لكن لا يعكسه؛ فرع الإرسال يعكس.
        resp = self._client(self.user_b).post(f"/api/treasury/transfers/{transfer.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, "POSTED")
        resp = self._client(self.user_a).post(f"/api/treasury/transfers/{transfer.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")

    def test_transfer_reversal_after_period_close_uses_actual_date(self):
        bank_a = self._treasury("بنك أ", self.branch_a, "1010", kind="BANK")
        dec20 = datetime.date(self.today.year - 1, 12, 20)
        fy = create_fiscal_year(self.company, dec20.year)
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash_a,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=dec20 - datetime.timedelta(days=1),
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.admin,
        )
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash_a,
            to_account=bank_a,
            amount=Decimal("4000"),
            transfer_date=dec20,
            created_by=self.admin,
        )
        Period.objects.filter(fiscal_year=fy, start_date__month=12).update(is_closed=True)
        reversed_transfer = reverse_treasury_transfer(transfer, created_by=self.admin)
        self.assertEqual(reversed_transfer.status, "REVERSED")
        self.assertEqual(reversed_transfer.reversal_entry.entry_date, self.today)
        self.cash_a.refresh_from_db()
        bank_a.refresh_from_db()
        self.assertEqual(self.cash_a.current_balance, Decimal("10000"))
        self.assertEqual(bank_a.current_balance, Decimal("0"))
