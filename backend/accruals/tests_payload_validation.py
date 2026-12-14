"""الاستحقاقات والمقدمات: الحمولة تُفحص كمسلسل قبل الخدمة.

كانت الـViews تقرأ `request.data` مباشرة في تسجيل الاستحقاق ودفعه وعكسه
وجدول أقساطه، وفي تسجيل المصروف المقدم واستهلاكه وتشغيل الاستهلاك:
مبلغ نصي أو سالب يصل إلى الخدمة، وحساب المصروف أو الخزينة يُقرأ بـget
بلا تضييق على شركة الطلب، والحقول المجهولة تُسقَط بصمت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual


class AccrualPayloadTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة استحقاقات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "accruals")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="accruals_admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 5),
            description="رصيد افتتاحي",
            created_by=self.user,
            branch=self.branch,
        )
        self.expense = get_account(self.company, "6100")
        self.today = datetime.date.today()

    def _create(self, **overrides):
        body = {
            "expense_account": self.expense.pk,
            "amount": "1200",
            "description": "إيجار",
            "due_date": str(self.today),
            "record_date": "",
        }
        body.update(overrides)
        return self.client.post("/api/accruals/accruals/", body, format="json")

    def test_valid_accrual_is_created(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Accrual.objects.get(pk=resp.data["id"]).amount, Decimal("1200"))

    def test_unknown_field_is_refused(self):
        resp = self._create(bogus="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_non_positive_amount_is_refused(self):
        for amount in ("0", "-10", "كثير"):
            with self.subTest(amount=amount):
                resp = self._create(amount=amount)
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("amount", resp.data)

    def test_missing_due_date_is_refused(self):
        resp = self._create(due_date="")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("due_date", resp.data)

    def test_pay_rejects_non_positive_amount(self):
        accrual_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/accruals/accruals/{accrual_id}/pay/",
            {"treasury_account": self.cash.pk, "amount": "0", "payment_date": ""},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_pay_rejects_unknown_field(self):
        accrual_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/accruals/accruals/{accrual_id}/pay/",
            {"treasury_account": self.cash.pk, "amount": "100", "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_reverse_rejects_unknown_field(self):
        accrual_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/accruals/accruals/{accrual_id}/reverse/",
            {"reversal_date": "", "amount": "5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_installments_reject_malformed_row(self):
        accrual_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/accruals/accruals/{accrual_id}/installments/",
            {"installments": [{"due_date": "", "amount": "0"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("installments", resp.data)

    def test_prepayment_rejects_zero_months(self):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.expense.pk,
                "treasury_account": self.cash.pk,
                "total_amount": "1200",
                "months": 0,
                "start_month": str(self.today),
                "description": "تأمين",
                "record_date": "",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("months", resp.data)

    def test_amortize_rejects_out_of_range_month(self):
        prep = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.expense.pk,
                "treasury_account": self.cash.pk,
                "total_amount": "1200",
                "months": 12,
                "start_month": str(self.today),
                "description": "تأمين",
                "record_date": "",
            },
            format="json",
        )
        self.assertEqual(prep.status_code, 201, prep.content)
        resp = self.client.post(
            f"/api/accruals/prepayments/{prep.data['id']}/amortize/",
            {"year": self.today.year, "month": 13},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("month", resp.data)
