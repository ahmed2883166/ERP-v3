"""نطاق الفرع في مسارات الخزينة بالاستحقاقات والمقدمات.

مستخدم محدود بفرع لا يدفع استحقاقًا ولا يسجّل مصروفًا مقدمًا من خزينة
فرع آخر — حتى لو أرسل رقم حسابها. المسار السليم (خزينة فرعه) يمر
ويحدّث الرصيد بقيده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class AccrualBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الاختبار", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2027)
        # محاسب محدود بالفرع الأول (ليس مديرًا — لا يرى فرعًا آخر).
        self.accountant = User.objects.create_user(
            username="accountant",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        gl = get_account(self.company, "1000")
        self.cash = self._treasury("صندوق الفرع الأول", gl, self.branch)
        self.other_cash = self._treasury("صندوق الفرع الثاني", gl, self.other_branch)
        self.expense = get_account(self.company, "6000")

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
            transaction_date=datetime.date(2027, 1, 1),
            description=f"تمويل {name}",
            branch=branch,
        )
        treasury.refresh_from_db()
        return treasury

    def _accrual(self):
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.expense.pk,
                "amount": "1000",
                "description": "إيجار يناير",
                "due_date": "2027-01-31",
                "record_date": "2027-01-10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _pay(self, accrual_id, treasury_account):
        return self.client.post(
            f"/api/accruals/accruals/{accrual_id}/pay/",
            {"treasury_account": treasury_account.pk, "amount": "1000", "payment_date": "2027-01-20"},
            format="json",
        )

    def test_pay_from_another_branch_treasury_is_rejected(self):
        accrual_id = self._accrual()
        balance_before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance
        resp = self._pay(accrual_id, self.other_cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        # لم يُرحَّل شيء: لا حركة خزينة ولا تغيّر في الرصيد.
        self.assertFalse(
            TreasuryTransaction.objects.filter(treasury_account=self.other_cash, amount=Decimal("1000")).exists()
        )
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_pay_from_own_branch_treasury_passes(self):
        accrual_id = self._accrual()
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self._pay(accrual_id, self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before - Decimal("1000"))

    def _prepayment(self, treasury_account):
        return self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.expense.pk,
                "total_amount": "1200",
                "months": "12",
                "start_month": "2027-01-01",
                "description": "تأمين سنوي",
                "treasury_account": treasury_account.pk,
                "record_date": "2027-01-05",
            },
            format="json",
        )

    def test_prepayment_from_another_branch_treasury_is_rejected(self):
        balance_before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance
        resp = self._prepayment(self.other_cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_prepayment_from_own_branch_treasury_passes(self):
        resp = self._prepayment(self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, Decimal("48800"))
