"""قسم ١ من المراجعة العميقة ١٧ ديسمبر — بندان في إعادة تقييم العملة.

١) إعادة تقييم بتاريخ رجعي بعد إعادة تقييم لاحقة مرحّلة كانت تُقبل
   فتُضاعف رصيد الحساب في تاريخ القيد اللاحق (1,000$: 52,000 ثم رجعية
   51 تجعل 1010 في 31/12 = 53,000 بدل 52,000).
٢) إعادة تقييم على مستوى الشركة تعمل مرة واحدة فقط: الثانية بتاريخ
   لاحق كانت تُرفض بحارس «إعادة تقييم بلا توزيع على الفروع» رغم أن
   القيد الأول نفسه هو الذي وزّع سطوره على الفروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, get_or_create_currency
from core.testing import unique_company_name
from currency.models import ExchangeRate
from currency.services import revalue_currency
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class BackdatedRevaluationTests(TestCase):
    """البند ١: لا إعادة تقييم رجعية تُبطل إعادة تقييم مرحّلة بعدها."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 11, 30), rate=Decimal("51")
        )
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 12, 31), rate=Decimal("52")
        )
        # 1,000$ على البنك الدولاري (بلا فرع) بسعر 50.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 1),
            description="إيداع دولاري",
            currency=self.usd,
            exchange_rate=Decimal("50"),
            lines=[
                {"account": self.bank, "debit_fc": Decimal("1000"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("1000")},
            ],
        )

    def test_backdated_revaluation_after_posted_one_is_refused(self):
        entry, _preview = revalue_currency(self.company, self.usd, datetime.date(2026, 12, 31), user=self.user)
        self.assertIsNotNone(entry)
        # 1,000$ × 52 = 52,000.
        balance_after = sum(
            (
                line.debit - line.credit
                for line in JournalLine.objects.filter(
                    entry__company=self.company, account=self.bank, entry__status=JournalEntry.Status.POSTED
                )
            ),
            Decimal("0"),
        )
        self.assertEqual(balance_after, Decimal("52000.00"))
        # إعادة تقييم رجعية بتاريخ أسبق: تُرفض صراحةً، ولا يتغيّر رصيد 31/12.
        with self.assertRaises(ValueError):
            revalue_currency(self.company, self.usd, datetime.date(2026, 11, 30), user=self.user)
        balance_final = sum(
            (
                line.debit - line.credit
                for line in JournalLine.objects.filter(
                    entry__company=self.company, account=self.bank, entry__status=JournalEntry.Status.POSTED
                )
            ),
            Decimal("0"),
        )
        self.assertEqual(balance_final, Decimal("52000.00"))


class CompanyLevelRevaluationTwiceTests(TestCase):
    """البند ٢: إعادة تقييم الشركة تعمل في كل تاريخ، لا مرة واحدة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 6, 30), rate=Decimal("52")
        )
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 12, 31), rate=Decimal("55")
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 1),
            description="إيداع دولاري",
            currency=self.usd,
            exchange_rate=Decimal("50"),
            lines=[
                {"account": self.bank, "debit_fc": Decimal("1000"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("1000")},
            ],
        )

    def test_second_company_revaluation_at_later_date_posts(self):
        first, _ = revalue_currency(self.company, self.usd, datetime.date(2026, 6, 30), user=self.user)
        self.assertIsNotNone(first)
        # 1,000$ × 52 = 52,000.
        self.assertEqual(self._bank_balance(), Decimal("52000.00"))
        second, _ = revalue_currency(self.company, self.usd, datetime.date(2026, 12, 31), user=self.user)
        self.assertIsNotNone(second)
        # 1,000$ × 55 = 55,000 — لا 52,000 عالقًا ولا رفض.
        self.assertEqual(self._bank_balance(), Decimal("55000.00"))

    def _bank_balance(self):
        return sum(
            (
                line.debit - line.credit
                for line in JournalLine.objects.filter(
                    entry__company=self.company, account=self.bank, entry__status=JournalEntry.Status.POSTED
                )
            ),
            Decimal("0"),
        )
