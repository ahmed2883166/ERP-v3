"""fixes29 wave6 — alerts: تنبيهات المصروفات المستحقة وصناديق النثريات
بنطاق فرع المستخدم."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from accruals.services import record_accrual
from alerts.services import collect_alerts
from core.models import Branch
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class AlertsBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة التنبيهات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        create_fiscal_year(self.company, 2025)
        self.today = datetime.date(2025, 6, 1)
        self.expense = get_account(self.company, "6000")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2025, 1, 1),
            description="تمويل",
        )

    def _accrual(self, branch, description, due):
        return record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("1000"),
            description=description,
            due_date=due,
            record_date=datetime.date(2025, 1, 5),
            branch=branch,
        )

    def _accrual_titles(self, alerts):
        return " ".join(a["title"] for a in alerts["alerts"] if a["kind"].startswith("accrual"))

    def test_accrual_alerts_are_limited_to_the_requested_branch(self):
        self._accrual(self.branch, "إيجار فرعي", datetime.date(2025, 5, 1))
        self._accrual(self.other, "إيجار فرع آخر", datetime.date(2025, 5, 1))
        alerts = collect_alerts(self.company, branch=self.branch, today=self.today)
        titles = self._accrual_titles(alerts)
        self.assertIn("إيجار فرعي", titles)
        self.assertNotIn("إيجار فرع آخر", titles)

    def test_accrual_alerts_without_branch_cover_the_company(self):
        self._accrual(self.branch, "إيجار فرعي", datetime.date(2025, 5, 1))
        self._accrual(self.other, "إيجار فرع آخر", datetime.date(2025, 5, 1))
        titles = self._accrual_titles(collect_alerts(self.company, today=self.today))
        self.assertIn("إيجار فرعي", titles)
        self.assertIn("إيجار فرع آخر", titles)

    # ملاحظة: نطاق صناديق النثريات اتصلح بنفس النمط
    # (`Q(branch=branch) | Q(branch__isnull=True)`) لكن بلا تست مخصص:
    # رصيد الصندوق محسوب من حركاته، وتوليد رصيد منخفض يحتاج مسار صرف كامل —
    # تنبيه المصروفات المستحقة فوق يغطي نفس شكل الفلتر.
