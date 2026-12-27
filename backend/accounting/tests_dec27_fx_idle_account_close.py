"""بند متوسط ٧ — حساب عملة أجنبية فارغ بلا حركة كان يحجب إقفال السنة.

`pre_close_check` كان يعدّ كل حساب بعملة أجنبية نشِط (أو رصيده غير صفر)
ناقصَ إعادة تقييم، فيمنع إقفال السنة بسبب حساب مهيأ لم يُستخدم بعد —
وتشغيل إعادة التقييم على رصيد صفر لا يُنشئ سجلًا فيبقى الحجب بلا مخرج.
القاعدة الآن: حساب رصيده صفر **ولم يتحرك خلال السنة الجاري إقفالها** لا
يحجب؛ وحساب تحرك خلال السنة ورصيده صفر يبقى محجوبًا (يحتاج مراجعة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount

from assets.tests_methods import make_company

D = Decimal
YEAR = 2026


def blocker_kinds(company, fiscal_year):
    return {b["kind"] for b in pre_close_check(company, fiscal_year)}


def fx_blocker_accounts(company, fiscal_year):
    for blocker in pre_close_check(company, fiscal_year):
        if blocker["kind"] == "fx_revaluation":
            return {row["label"] for row in blocker.get("items", [])}
    return set()


class IdleForeignCurrencyAccountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, YEAR)
        from core.models import Currency

        self.foreign = Currency.objects.exclude(pk=self.company.currency_id).first()
        if self.foreign is None:
            self.foreign = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")

    def _foreign_account(self, name, balance="0"):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.foreign,
            current_balance=D(balance),
        )

    def test_idle_zero_balance_foreign_account_does_not_block_the_close(self):
        self._foreign_account("بنك الدولار")
        self.assertNotIn("fx_revaluation", blocker_kinds(self.company, self.fy))

    def test_foreign_account_with_movement_this_year_still_blocks(self):
        account = self._foreign_account("بنك الدولار المتحرك")
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, 6, 1),
            description="حركة دولار",
            lines=[
                {"account": "1010", "debit": D("1000"), "credit": D("0")},
                {"account": "4200", "debit": D("0"), "credit": D("1000")},
            ],
        )
        account.current_balance = D("0")
        account.save(update_fields=["current_balance"])
        self.assertIn("fx_revaluation", blocker_kinds(self.company, self.fy))
        self.assertIn("بنك الدولار المتحرك", fx_blocker_accounts(self.company, self.fy))

    def test_foreign_account_with_balance_still_blocks_until_revalued(self):
        """حرس ضد التراجع: الحالة الأصلية (رصيد قائم بلا إعادة تقييم) محجوبة."""
        self._foreign_account("بنك الدولار", balance="10000")
        self.assertIn("fx_revaluation", blocker_kinds(self.company, self.fy))

    def test_movement_outside_the_closed_year_does_not_keep_the_blocker(self):
        """حساب اتحرك سنة سابقة وتصفّر: لا يبقى مانعًا لسنة لاحقة."""
        account = self._foreign_account("بنك قديم")
        create_fiscal_year(self.company, YEAR - 1)
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR - 1, 6, 1),
            description="حركة السنة السابقة",
            lines=[
                {"account": "1010", "debit": D("1000"), "credit": D("0")},
                {"account": "4200", "debit": D("0"), "credit": D("1000")},
            ],
        )
        account.current_balance = D("0")
        account.save(update_fields=["current_balance"])
        self.assertNotIn("fx_revaluation", blocker_kinds(self.company, self.fy))
