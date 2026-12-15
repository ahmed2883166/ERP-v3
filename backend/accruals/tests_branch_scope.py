"""نطاق الفرع في مسارات الخزينة بالاستحقاقات والمقدمات.

مستخدم محدود بفرع لا يدفع استحقاقًا ولا يسجّل مصروفًا مقدمًا من خزينة
فرع آخر — حتى لو أرسل رقم حسابها. ولا يقرأ دفعات فرع آخر ولا يعكسها،
ولا يعكس مصروفًا مقدمًا ولا قسط استهلاك صُرف من خزينة فرع آخر، ولا
يستهلك بالجملة مصروفات فروع أخرى. المسار السليم (خزينة فرعه) يمر
ويحدّث الرصيد بقيده.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual, AccrualPayment, Amortization, Prepayment
from .services import (
    amortize_prepayment,
    pay_accrual,
    record_prepayment,
    reverse_accrual_payment,
    reverse_amortization,
    reverse_prepayment,
)

PAYMENTS_URL = "/api/accruals/accrual-payments/"
PREPAYMENTS_URL = "/api/accruals/prepayments/"
AMORTIZATIONS_URL = "/api/accruals/amortizations/"
RUN_URL = "/api/accruals/amortization-runs/"


def _ids(response):
    data = response.data
    rows = data["results"] if isinstance(data, dict) and "results" in data else data
    return sorted(row["id"] for row in rows)


class _BranchScopeBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        # محاسب محدود بالفرع الأول (ليس مديرًا — لا يرى فرعًا آخر).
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
            transaction_date=datetime.date(2025, 1, 1),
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
                "due_date": "2025-01-31",
                "record_date": "2025-01-10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _pay(self, accrual_id, treasury_account):
        return self.client.post(
            f"/api/accruals/accruals/{accrual_id}/pay/",
            {"treasury_account": treasury_account.pk, "amount": "1000", "payment_date": "2025-01-20"},
            format="json",
        )

    def _prepayment(self, treasury_account):
        return self.client.post(
            PREPAYMENTS_URL,
            {
                "expense_account": self.expense.pk,
                "total_amount": "1200",
                "months": "12",
                "start_month": "2025-01-01",
                "description": "تأمين سنوي",
                "treasury_account": treasury_account.pk,
                "record_date": "2025-01-05",
            },
            format="json",
        )

    def _prepayment_in_other_branch(self):
        """مصروف مقدم مسجّل على خزينة الفرع الثاني (بصلاحية كل الفروع)."""
        return record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount="1200",
            months=12,
            start_month=datetime.date(2025, 1, 1),
            description="تأمين فرع آخر",
            treasury_account=self.other_cash,
            record_date=datetime.date(2025, 1, 5),
        )

    def _payment_in_other_branch(self):
        """دفعة استحقاق صُرفت من خزينة الفرع الثاني (بصلاحية كل الفروع)."""
        accrual_id = self._accrual()
        return pay_accrual(
            Accrual.objects.get(pk=accrual_id),
            treasury_account=self.other_cash,
            amount="1000",
            payment_date=datetime.date(2025, 1, 20),
        )

    def _other_company_client(self):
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
        return client


class AccrualBranchScopeTests(_BranchScopeBase):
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


class AccrualPaymentBranchScopeTests(_BranchScopeBase):
    """دفعات الاستحقاق: القائمة والسجل والعكس داخل فرع حساب الخزينة."""

    def setUp(self):
        super().setUp()
        accrual_a = Accrual.objects.get(pk=self._accrual())
        self.payment_a = pay_accrual(
            accrual_a,
            treasury_account=self.cash,
            amount="1000",
            payment_date=datetime.date(2025, 1, 20),
            created_by=self.accountant,
        )
        self.payment_b = self._payment_in_other_branch()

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
        self.assertEqual(self.payment_b.status, AccrualPayment.Status.POSTED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_reverse_of_own_branch_payment_passes(self):
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(f"{PAYMENTS_URL}{self.payment_a.id}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.payment_a.refresh_from_db()
        self.assertEqual(self.payment_a.status, AccrualPayment.Status.REVERSED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before + Decimal("1000"))

    def test_service_refuses_reversal_outside_the_branch(self):
        """مصدر الحقيقة: الخدمة نفسها ترفض، لا الواجهة وحدها."""
        with self.assertRaises(ValidationError) as ctx:
            reverse_accrual_payment(self.payment_a.pk, branch=self.other_branch)
        self.assertIn("فرع آخر", str(ctx.exception))
        self.payment_a.refresh_from_db()
        self.assertEqual(self.payment_a.status, AccrualPayment.Status.POSTED)

    def test_other_company_is_denied(self):
        client = self._other_company_client()
        resp = client.get(PAYMENTS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [])
        self.assertEqual(client.get(f"{PAYMENTS_URL}{self.payment_a.id}/").status_code, 404)
        self.assertEqual(client.post(f"{PAYMENTS_URL}{self.payment_a.id}/reverse/").status_code, 404)
        self.payment_a.refresh_from_db()
        self.assertEqual(self.payment_a.status, AccrualPayment.Status.POSTED)


class PrepaymentBranchScopeTests(_BranchScopeBase):
    """المصروف المقدم: قائمته وسجله وعكسه داخل فرع خزينته."""

    def setUp(self):
        super().setUp()
        resp = self._prepayment(self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.prep_a = Prepayment.objects.get(pk=resp.data["id"])
        self.prep_b = self._prepayment_in_other_branch()

    def test_list_shows_only_own_branch_prepayments(self):
        resp = self.client.get(PREPAYMENTS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.prep_a.id])

    def test_detail_of_another_branch_prepayment_is_404(self):
        self.assertEqual(self.client.get(f"{PREPAYMENTS_URL}{self.prep_a.id}/").status_code, 200)
        self.assertEqual(self.client.get(f"{PREPAYMENTS_URL}{self.prep_b.id}/").status_code, 404)

    def test_reverse_of_another_branch_prepayment_is_denied(self):
        balance_before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance
        resp = self.client.post(f"{PREPAYMENTS_URL}{self.prep_b.id}/reverse/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.prep_b.refresh_from_db()
        self.assertEqual(self.prep_b.status, Prepayment.Status.ACTIVE)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, balance_before)

    def test_reverse_of_own_branch_prepayment_passes(self):
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        resp = self.client.post(f"{PREPAYMENTS_URL}{self.prep_a.id}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.prep_a.refresh_from_db()
        self.assertEqual(self.prep_a.status, Prepayment.Status.REVERSED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance_before + Decimal("1200"))

    def test_service_refuses_reversal_outside_the_branch(self):
        with self.assertRaises(ValidationError) as ctx:
            reverse_prepayment(self.prep_b.pk, branch=self.branch)
        self.assertIn("فرع آخر", str(ctx.exception))
        self.prep_b.refresh_from_db()
        self.assertEqual(self.prep_b.status, Prepayment.Status.ACTIVE)

    def test_amortize_of_another_branch_prepayment_is_denied(self):
        resp = self.client.post(
            f"{PREPAYMENTS_URL}{self.prep_b.id}/amortize/", {"year": 2025, "month": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(Amortization.objects.filter(prepayment=self.prep_b).exists())


class AmortizationBranchScopeTests(_BranchScopeBase):
    """قسط الاستهلاك: فرعه فرع خزينة المصروف المقدم الذي يولّده."""

    def setUp(self):
        super().setUp()
        resp = self._prepayment(self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.prep_a = Prepayment.objects.get(pk=resp.data["id"])
        self.prep_b = self._prepayment_in_other_branch()
        resp = self.client.post(
            f"{PREPAYMENTS_URL}{self.prep_a.id}/amortize/", {"year": 2025, "month": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.row_a = Amortization.objects.get(pk=resp.data["id"])
        self.row_b = amortize_prepayment(self.prep_b, 2025, 1)

    def test_list_shows_only_own_branch_amortizations(self):
        resp = self.client.get(AMORTIZATIONS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_ids(resp), [self.row_a.id])

    def test_detail_of_another_branch_amortization_is_404(self):
        self.assertEqual(self.client.get(f"{AMORTIZATIONS_URL}{self.row_a.id}/").status_code, 200)
        self.assertEqual(self.client.get(f"{AMORTIZATIONS_URL}{self.row_b.id}/").status_code, 404)

    def test_reverse_of_another_branch_amortization_is_denied(self):
        resp = self.client.post(f"{AMORTIZATIONS_URL}{self.row_b.id}/reverse/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.row_b.refresh_from_db()
        self.assertEqual(self.row_b.status, Amortization.Status.POSTED)

    def test_reverse_of_own_branch_amortization_passes(self):
        resp = self.client.post(f"{AMORTIZATIONS_URL}{self.row_a.id}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.row_a.refresh_from_db()
        self.assertEqual(self.row_a.status, Amortization.Status.REVERSED)

    def test_service_refuses_reversal_outside_the_branch(self):
        with self.assertRaises(ValidationError) as ctx:
            reverse_amortization(self.row_b.pk, branch=self.branch)
        self.assertIn("فرع آخر", str(ctx.exception))
        self.row_b.refresh_from_db()
        self.assertEqual(self.row_b.status, Amortization.Status.POSTED)


class AmortizationRunBranchScopeTests(_BranchScopeBase):
    """الاستهلاك بالجملة لا يمسّ مصروفات مقدمة صُرفت من خزينة فرع آخر."""

    def setUp(self):
        super().setUp()
        resp = self._prepayment(self.cash)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.prep_a = Prepayment.objects.get(pk=resp.data["id"])
        self.prep_b = self._prepayment_in_other_branch()

    def test_run_amortizes_only_own_branch_prepayments(self):
        resp = self.client.post(RUN_URL, {"year": 2025, "month": 1}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["prepayments_posted"], 1)
        self.assertEqual(Amortization.objects.filter(prepayment=self.prep_a).count(), 1)
        self.assertEqual(Amortization.objects.filter(prepayment=self.prep_b).count(), 0)

    def test_branch_all_run_amortizes_every_branch(self):
        self.roles = seed_default_roles(self.company)
        admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(admin, self.roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(f"{RUN_URL}?branch=all", {"year": 2025, "month": 1}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["prepayments_posted"], 2)
        self.assertEqual(Amortization.objects.filter(prepayment=self.prep_b).count(), 1)
