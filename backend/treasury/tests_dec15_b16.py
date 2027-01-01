"""دفعة 16 — الحركة المؤرخة في المستقبل مرفوضة (قاعدة ١٨ ديسمبر).

كان الأصل هنا أن الصرف المجدول لا ينقص نقد اليوم ويظهر في posted_balance.
بعد قاعدة ١٨ ديسمبر صار التاريخ المستقبلي مرفوضًا قبل الترحيل، فصار
الاختبار يؤكد الرفض وبقاء الرصيدين (المعروض والمخزَّن) كما هما.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction, treasury_balance_as_of


def make_company():
    company = create_company_with_setup(name="شركة اختبار الخزينة")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin-treasury",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class FutureDatedTreasuryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الاختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _pay(self, when, amount="400"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal(amount),
            transaction_date=when,
            description="صرف اختبار",
            counterpart_account=get_account(self.company, "6000"),
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_future_payment_is_refused_and_todays_balance_unchanged(self):
        # قاعدة ١٨ ديسمبر: لا حركة خزينة بتاريخ مستقبلي — تُرفض قبل الترحيل،
        # فلا تتغيّر لا النقود المعروضة ولا الرصيد المخزَّن.
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValueError):
            self._pay(tomorrow)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000.00"))
        self.assertEqual(treasury_balance_as_of(self.cash), Decimal("1000.00"))

    def test_todays_payment_reduces_balance(self):
        self._pay(timezone.localdate())
        self.cash.refresh_from_db()
        self.assertEqual(treasury_balance_as_of(self.cash), Decimal("600.00"))

    def test_api_returns_balance_as_of_today(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValueError):
            self._pay(tomorrow)
        resp = self.client.get(f"/api/treasury/accounts/{self.cash.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        # الحركة المستقبلية المرفوضة لا تظهر في أي من الرصيدين.
        self.assertEqual(Decimal(resp.data["current_balance"]), Decimal("1000.00"))
        self.assertEqual(Decimal(resp.data["posted_balance"]), Decimal("1000.00"))

    def test_refused_future_payment_does_not_block_todays_payment(self):
        """صرف مستقبلي مرفوض لا يستهلك رصيد اليوم: صرف اليوم يمرّ كاملًا."""
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValueError):
            self._pay(tomorrow, amount="900")
        self._pay(timezone.localdate(), amount="800")
        self.cash.refresh_from_db()
        self.assertEqual(treasury_balance_as_of(self.cash), Decimal("200.00"))
