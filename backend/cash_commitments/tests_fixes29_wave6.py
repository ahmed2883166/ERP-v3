"""fixes29 wave6 — cash_commitments: `_money` يرفض غير الرقمي/NaN، تاريخ دفع
مستقبلي مرفوض، سنة التخطيط غير الصحيحة 400، سيولة الفرع في التقرير، وإنشاء
الالتزام بنطاق الشركة كلها."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from core.models import Branch, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction
from treasury.models import TreasuryTransaction

from .services import _money
from .tests import CashCommitmentTestBase


class MoneyValidationTests(CashCommitmentTestBase):
    def test_non_numeric_and_non_finite_amounts_are_rejected(self):
        for raw in ("abc", "NaN", "Infinity", "-Infinity", None):
            with self.assertRaises(ValidationError, msg=str(raw)):
                _money(raw)

    def test_three_decimals_are_rejected_instead_of_rounded(self):
        with self.assertRaises(ValidationError):
            _money("10.005")


class FuturePaymentDateTests(CashCommitmentTestBase):
    def test_paying_with_a_future_date_is_refused(self):
        data = self._create()
        future = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        resp = self._pay(data["id"], "1000", date=future)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المستقبل", str(resp.content, "utf-8"))


class PlanningValidationTests(CashCommitmentTestBase):
    def test_non_numeric_year_is_400(self):
        resp = self.client.get("/api/cash_commitments/commitments/planning/", {"year": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_out_of_range_year_is_400(self):
        resp = self.client.get("/api/cash_commitments/commitments/planning/", {"year": "0"})
        self.assertEqual(resp.status_code, 400, resp.content)


class PlanningBranchScopeTests(CashCommitmentTestBase):
    def test_branch_limited_user_sees_only_his_branch_liquidity(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع الثاني",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash.account,
            branch=other_branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=other_cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=datetime.date(2025, 1, 5),
            description="تمويل فرع آخر",
        )
        role = Role.objects.create(company=self.company, code="cc_limited", name_ar="محدود")
        for permission in Permission.objects.filter(module__code="cash_commitments"):
            if permission.action == "branch_all":
                continue
            RolePermission.objects.create(role=role, permission=permission)
        limited = User.objects.create_user(
            username="cc_limited", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(limited, role, self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=limited)
        resp = client.get("/api/cash_commitments/commitments/planning/", {"year": "2025"})
        self.assertEqual(resp.status_code, 200, resp.content)
        # سيولة فرعه فقط: صندوقه (بلا فرع = يظهر لكل الفروع، قاعدة المشروع)
        # بـ100000، وصندوق الفرع الآخر بـ50000 لا يدخل.
        self.assertEqual(Decimal(resp.data["cash_available"]), Decimal("100000"))


class CompanyWideCreateTests(CashCommitmentTestBase):
    def test_branch_limited_user_cannot_create_a_commitment(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثالث")
        role = Role.objects.create(company=self.company, code="cc_writer", name_ar="كاتب")
        for permission in Permission.objects.filter(module__code="cash_commitments"):
            if permission.action == "branch_all":
                continue
            RolePermission.objects.create(role=role, permission=permission)
        limited = User.objects.create_user(
            username="cc_writer", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=other_branch
        )
        assign_role(limited, role, self.company, other_branch)
        client = APIClient()
        client.force_authenticate(user=limited)
        resp = client.post(
            "/api/cash_commitments/commitments/",
            {
                "type": "TAX",
                "title": "ضريبة",
                "amount": "1000",
                "currency": self.company.currency_id,
                "due_date": "2025-03-01",
                "payable_account": self.cash.account_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
