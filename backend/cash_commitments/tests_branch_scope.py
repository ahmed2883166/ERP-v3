"""نطاق الفرع في الالتزامات النقدية المجدولة.

الالتزام نفسه جدول تخطيط على حساب مستحق (بلا خزينة)، أما الدفعة فصُرفت
من حساب خزينة تابع لفرع: مستخدم محدود بفرع لا يقرأ دفعات فرع آخر ولا
يعكسها، ولا يدفع من خزينة فرع آخر — والمسار السليم (خزينة فرعه) يمر.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import CashCommitmentPayment
from .services import pay_commitment, reverse_payment

COMMITMENTS_URL = "/api/cash_commitments/commitments/"
PAYMENTS_URL = "/api/cash_commitments/payments/"


def _ids(response):
    data = response.data
    rows = data["results"] if isinstance(data, dict) and "results" in data else data
    return sorted(row["id"] for row in rows)


class CashCommitmentPaymentBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الالتزامات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        self.accountant = User.objects.create_user(
            username="accountant",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, self.roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        gl = get_account(self.company, "1000")
        self.cash = self._treasury("صندوق الفرع الأول", gl, self.branch)
        self.other_cash = self._treasury("صندوق الفرع الثاني", gl, self.other_branch)
        self.commitment = self._commitment()
        resp = self.client.post(
            f"{COMMITMENTS_URL}{self.commitment['id']}/pay/",
            {"amount": "1000", "treasury_account": self.cash.pk, "payment_date": "2025-02-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.payment_a = CashCommitmentPayment.objects.get(pk=resp.data["id"])
        # دفعة صُرفت من خزينة الفرع الثاني بصلاحية كل الفروع.
        self.payment_b = pay_commitment(
            self.commitment_obj(),
            amount="1000",
            treasury_account=self.other_cash,
            payment_date=datetime.date(2025, 2, 11),
        )

    def _treasury(self, name, account, branch):
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=account,
            branch=branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=datetime.date(2025, 1, 1),
            description=f"تمويل {name}",
            branch=branch,
        )
        treasury.refresh_from_db()
        return treasury

    def _commitment(self, amount="12000"):
        # إنشاء الالتزام إجراء على مستوى الشركة (الموديل بلا حقل فرع):
        # يُنشأ هنا بمستخدم كل الفروع، والاختبارات تفحص نطاق الفرع على
        # القراءة والدفع والعكس.
        admin = User.objects.create_user(
            username="cc_admin_scope",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(admin, self.roles["admin"], self.company, self.branch)
        self.client.force_authenticate(user=admin)
        resp = self.client.post(
            COMMITMENTS_URL,
            {
                "type": "TAX",
                "title": "ضريبة مستحقة",
                "amount": amount,
                "currency": self.company.currency.pk,
                "due_date": "2025-02-15",
                "payable_account": get_account(self.company, "2100").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.force_authenticate(user=self.accountant)
        return resp.data

    def commitment_obj(self):
        from .models import CashCommitment

        return CashCommitment.objects.get(pk=self.commitment["id"])

    def test_list_shows_only_own_branch_payments(self):
        resp = self.client.get(PAYMENTS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.payment_a.id])

    def test_detail_of_another_branch_payment_is_404(self):
        self.assertEqual(self.client.get(f"{PAYMENTS_URL}{self.payment_a.id}/").status_code, 200)
        self.assertEqual(self.client.get(f"{PAYMENTS_URL}{self.payment_b.id}/").status_code, 404)

    def test_reverse_of_another_branch_payment_is_denied(self):
        balance_before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance
        resp = self.client.post(f"{PAYMENTS_URL}{self.payment_b.id}/reverse/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.payment_b.refresh_from_db()
        self.assertEqual(self.payment_b.status, CashCommitmentPayment.Status.POSTED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_reverse_of_own_branch_payment_passes(self):
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(f"{PAYMENTS_URL}{self.payment_a.id}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.payment_a.refresh_from_db()
        self.assertEqual(self.payment_a.status, CashCommitmentPayment.Status.REVERSED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before + Decimal("1000"))

    def test_service_refuses_reversal_outside_the_branch(self):
        """مصدر الحقيقة: الخدمة نفسها ترفض عكس دفعة خزينتها في فرع آخر."""
        with self.assertRaises(ValidationError) as ctx:
            reverse_payment(self.payment_b.pk, branch=self.branch)
        self.assertIn("فرع آخر", str(ctx.exception))
        self.payment_b.refresh_from_db()
        self.assertEqual(self.payment_b.status, CashCommitmentPayment.Status.POSTED)

    def test_pay_from_another_branch_treasury_is_rejected(self):
        balance_before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance
        resp = self.client.post(
            f"{COMMITMENTS_URL}{self.commitment['id']}/pay/",
            {"amount": "500", "treasury_account": self.other_cash.pk, "payment_date": "2025-02-12"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_service_refuses_payment_from_another_branch(self):
        with self.assertRaises(ValidationError) as ctx:
            pay_commitment(
                self.commitment_obj(),
                amount="500",
                treasury_account=self.other_cash,
                payment_date=datetime.date(2025, 2, 12),
                branch=self.branch,
            )
        self.assertIn("فرع آخر", str(ctx.exception))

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
        resp = client.get(PAYMENTS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [])
        self.assertEqual(client.get(f"{PAYMENTS_URL}{self.payment_a.id}/").status_code, 404)
        self.assertEqual(client.post(f"{PAYMENTS_URL}{self.payment_a.id}/reverse/").status_code, 404)
        self.payment_a.refresh_from_db()
        self.assertEqual(self.payment_a.status, CashCommitmentPayment.Status.POSTED)

    def test_branch_all_user_sees_every_branch(self):
        admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(admin, self.roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.get(f"{PAYMENTS_URL}?branch=all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), sorted([self.payment_a.id, self.payment_b.id]))
