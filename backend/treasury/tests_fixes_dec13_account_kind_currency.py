"""بند 18: تغيير عملة أو نوع حساب خزينة بعد بدء الاستخدام.

تغيير حساب الدليل بعد الحركات كان ممنوعًا (حماية الرصيد)، لكن نوع
الخزينة (نقدية/بنك) وعملتها كانا يُغيَّران بحرية: النوع يحدد تصنيف
التدفقات النقدية وفحوص السداد، والعملة أساس إعادة التقييم — فتغييرهما
بعد الحركات يعيد كتابة التاريخ بأثر رجعي.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import Currency, User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

D = Decimal


def make_company():
    company = create_company_with_setup(name="شركة الخزينة ٢")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class TreasuryKindCurrencyChangeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")

    def _movement(self):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=D("1000"),
            transaction_date=datetime.date(2026, 2, 1),
            description="قبض",
            created_by=self.user,
        )

    def test_kind_change_after_movement_is_refused(self):
        self._movement()
        self.cash.refresh_from_db()
        self.cash.kind = TreasuryAccount.Kind.BANK
        with self.assertRaises(ValidationError):
            self.cash.save(update_fields=["kind"])
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.kind, TreasuryAccount.Kind.CASH)

    def test_currency_change_after_movement_is_refused(self):
        self._movement()
        self.cash.refresh_from_db()
        self.cash.currency = self.usd
        with self.assertRaises(ValidationError):
            self.cash.save(update_fields=["currency"])
        self.cash.refresh_from_db()
        self.assertIsNone(self.cash.currency)

    def test_kind_and_currency_change_before_movement_allowed(self):
        self.cash.kind = TreasuryAccount.Kind.BANK
        self.cash.currency = self.usd
        self.cash.save(update_fields=["kind", "currency"])
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.kind, TreasuryAccount.Kind.BANK)
        self.assertEqual(self.cash.currency_id, self.usd.pk)
