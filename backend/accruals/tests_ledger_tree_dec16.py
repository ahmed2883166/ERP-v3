"""حساب الدليل في المقدمات والمستحقات والعهد: شجرة لا كود حرفي.

شكوى المالك: أنشأ حسابًا فرعيًا في دليل الحسابات فلم يجده في شاشات
المقدمات والمستحقات — لأن الترحيل كان يستخدم 1300/2120 حرفيًا. هنا
نثبت أن المستند يحمل حسابه، وأن الجذر يبقى الافتراضي، وأن حسابًا
خارج الشجرة يُرفض، وأن قائمة الشجرة تُرجع الجذر وكل فروعه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    effective_journal_lines,
    get_account,
    seed_default_chart,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual, Prepayment


def account_balance(company, account):
    lines = effective_journal_lines(company).filter(account=account)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class LedgerTreeBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2025)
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
            transaction_date=datetime.date(2025, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def sub_account(self, root_code, code, name):
        parent = get_account(self.company, root_code)
        return ChartOfAccount.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            kind="asset" if parent.kind == "asset" else parent.kind,
            parent=parent,
        )


class PrepaymentLedgerTests(LedgerTreeBase):
    def _create(self, **extra):
        payload = {
            "expense_account": self.expense.pk,
            "total_amount": "12000",
            "months": 12,
            "start_month": "2025-01-01",
            "description": "تأمين سنوي",
            "treasury_account": self.cash.pk,
            "record_date": "2025-01-05",
            **extra,
        }
        return self.client.post("/api/accruals/prepayments/", payload, format="json")

    def test_default_stays_on_root_account(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["ledger_account_code"], "1300")

    def test_sub_account_is_used_for_the_asset_side(self):
        sub = self.sub_account("1300", "1301", "تأمينات مدفوعة مقدمًا")
        response = self._create(ledger_account=sub.pk)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["ledger_account_code"], "1301")
        prepayment = Prepayment.objects.get(pk=response.data["id"])
        self.assertEqual(prepayment.ledger_account_id, sub.pk)
        # الدفع خرج على الحساب الفرعي، والجذر لم يتحرك.
        self.assertEqual(account_balance(self.company, sub), Decimal("12000"))
        self.assertEqual(account_balance(self.company, get_account(self.company, "1300")), Decimal("0"))

    def test_amortization_follows_the_same_sub_account(self):
        sub = self.sub_account("1300", "1302", "إيجارات مدفوعة مقدمًا")
        created = self._create(ledger_account=sub.pk)
        response = self.client.post(
            f"/api/accruals/prepayments/{created.data['id']}/amortize/", {"year": 2025, "month": 1}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(account_balance(self.company, sub), Decimal("11000"))

    def test_account_outside_the_tree_is_rejected(self):
        outside = get_account(self.company, "1100")
        response = self._create(ledger_account=outside.pk)
        self.assertEqual(response.status_code, 400, response.content)


class AccrualLedgerTests(LedgerTreeBase):
    def _create(self, **extra):
        payload = {
            "expense_account": self.expense.pk,
            "amount": "5000",
            "description": "كهرباء ديسمبر",
            "due_date": "2025-01-31",
            "record_date": "2025-01-10",
            **extra,
        }
        return self.client.post("/api/accruals/accruals/", payload, format="json")

    def test_sub_account_is_used_for_the_liability_side(self):
        sub = self.chart_liability("2121", "مستحقات كهرباء")
        response = self._create(ledger_account=sub.pk)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["ledger_account_code"], "2121")
        self.assertEqual(account_balance(self.company, sub), Decimal("-5000"))

    def test_payment_settles_the_same_sub_account(self):
        sub = self.chart_liability("2122", "مستحقات إيجار")
        created = self._create(ledger_account=sub.pk)
        response = self.client.post(
            f"/api/accruals/accruals/{created.data['id']}/pay/",
            {"treasury_account": self.cash.pk, "amount": "5000", "payment_date": "2025-01-20"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(account_balance(self.company, sub), Decimal("0"))

    def test_settings_account_is_used_when_configured(self):
        mapped = self.chart_liability("2123", "مستحقات مرتبات")
        settings_row = accounting_settings(self.company)
        settings_row.accrued_expense_account = mapped
        settings_row.save(update_fields=["accrued_expense_account"])
        response = self._create()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["ledger_account_code"], "2123")
        self.assertEqual(account_balance(self.company, mapped), Decimal("-5000"))

    def test_default_stays_on_root_account(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["ledger_account_code"], "2120")

    def chart_liability(self, code, name):
        parent = get_account(self.company, "2120")
        return ChartOfAccount.objects.create(
            company=self.company, code=code, name_ar=name, kind="liability", parent=parent
        )


class TreePickerTests(LedgerTreeBase):
    def test_tree_filter_returns_root_and_children_only(self):
        self.sub_account("1300", "1305", "مقدمات إيجار")
        response = self.client.get("/api/accounting/accounts/", {"company": self.company.pk, "tree": "1300"})
        self.assertEqual(response.status_code, 200, response.content)
        codes = {row["code"] for row in response.json()}
        self.assertEqual(codes, {"1300", "1305"})

    def test_list_filters_by_ledger_account(self):
        sub = self.sub_account("1300", "1306", "مقدمات تأمين")
        self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.expense.pk,
                "total_amount": "1200",
                "months": 12,
                "start_month": "2025-01-01",
                "description": "تأمين",
                "treasury_account": self.cash.pk,
                "record_date": "2025-01-05",
                "ledger_account": sub.pk,
            },
            format="json",
        )
        response = self.client.get("/api/accruals/prepayments/", {"ledger_account": sub.pk})
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        rows = body["results"] if isinstance(body, dict) else body
        self.assertEqual(len(rows), 1)

    def test_untouched_accrual_reports_root_in_list(self):
        self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.expense.pk,
                "amount": "100",
                "description": "كهرباء",
                "due_date": "2025-01-31",
                "record_date": "2025-01-10",
            },
            format="json",
        )
        body = self.client.get("/api/accruals/accruals/").json()
        rows = body["results"] if isinstance(body, dict) else body
        self.assertEqual(rows[0]["ledger_account_code"], "2120")
        self.assertEqual(Accrual.objects.count(), 1)
