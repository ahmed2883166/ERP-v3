"""CB-03: عكس دفعة التزام لا يمرّ على حساب خزينة فرع آخر.

الإصلاح (fixes36) قيّد مسار الدفع نفسه، وبقي مسار العكس: مستخدم محدود
بفرع كان يعكس دفعة مسجّلة على حساب خزينة فرع آخر فيُعيد المبلغ على
ذلك الحساب بصلاحية عكس فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, Currency, User
from modules.tests import make_company
from permissions.models import Permission, Role
from permissions.services import assign_role
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import CashCommitmentPayment
from .services import create_commitment, pay_commitment


class ReverseBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ب")
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("10000"),
        )
        self.other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.other_branch,
            current_balance=Decimal("10000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.other_cash,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=self.today,
            description="تمويل صندوق الفرع ب",
            created_by=self.admin,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=self.today,
            description="تمويل صندوق الفرع أ",
            created_by=self.admin,
        )
        self.branch_user = User.objects.create_user(
            username="branch_cash",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        role = Role.objects.create(company=self.company, code="cb03_cash", name_ar="عكس الالتزامات")
        for action in ("view", "reverse", "post"):
            role.role_permissions.create(
                permission=Permission.objects.get(module__code="cash_commitments", action=action)
            )
        assign_role(self.branch_user, role, self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.branch_user)

    def _payment(self, treasury_account):
        commitment = create_commitment(
            company=self.company,
            type="OTHER",
            title="التزام اختبار",
            description="",
            amount=Decimal("100"),
            currency=Currency.objects.get(code="EGP"),
            exchange_rate=Decimal("1"),
            due_date=self.today,
            payable_account=get_account(self.company, "2200"),
            created_by=self.admin,
        )
        return pay_commitment(
            commitment,
            amount=Decimal("100"),
            treasury_account=treasury_account,
            payment_date=self.today,
            exchange_rate=Decimal("1"),
            created_by=self.admin,
        )

    def test_branch_user_cannot_reverse_other_branch_payment(self):
        payment = self._payment(self.other_cash)
        before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance

        res = self.client.post(f"/api/cash_commitments/payments/{payment.pk}/reverse/", {}, format="json")

        # الدفعة فرعُها فرعُ حساب خزينتها (branch_field)، فمستخدم الفرع أ
        # لا يراها أصلًا: الرفض يأتي 404 من نطاق الفرع لا 400 من حارس العكس.
        # حارس العكس (assert_treasury_in_branch) يبقى ظهيرًا لو صار الحساب
        # مرئيًا بعد نقل الحساب بين الفروع.
        self.assertEqual(res.status_code, 404)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, before)
        self.assertEqual(CashCommitmentPayment.objects.filter(pk=payment.pk).count(), 1)

    def test_branch_user_can_reverse_own_branch_payment(self):
        payment = self._payment(self.cash)

        res = self.client.post(f"/api/cash_commitments/payments/{payment.pk}/reverse/", {}, format="json")

        self.assertEqual(res.status_code, 200)
