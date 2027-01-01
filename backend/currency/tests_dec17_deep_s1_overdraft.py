"""البند ٣ من قسم ١: بنك دولاري مكشوف (−200$) لا يُعاد تقييمه.

السيناريو من التقرير: حساب بنك بعملة أجنبية رصيده −200$ بقيمة دفترية
−10,000 (سعر 50)، ثم سعر 55 في 31/12. الفرق المتوقع = (−200 × 55) −
(−10,000) = −1,000 (خسارة) — يجب أن يُرحَّل قيد إعادة تقييم بمقدار
1,000. التقرير يقول إنه لا يُرحَّل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, get_or_create_currency
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from currency.models import ExchangeRate
from currency.services import revaluation_preview, revalue_currency
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


class OverdrawnFxBankRevaluationTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company = company
        self.user = user
        self.usd = get_or_create_currency("USD")
        self.bank = get_account(company, "1010")
        self.expense = get_account(company, "5000")
        ExchangeRate.objects.create(
            company=company, currency=self.usd, rate_date=datetime.date(2026, 12, 31), rate=Decimal("55")
        )
        # سحب 200$ أكثر من الإيداع: الرصيد الأجنبي −200 والأساسي −10,000 (سعر 50).
        post_journal(
            company=company,
            entry_date=datetime.date(2026, 11, 1),
            description="سحب على المكشوف بالدولار",
            currency=self.usd,
            exchange_rate=Decimal("50"),
            confirm_negative_treasury=True,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("0"), "credit_fc": Decimal("200")},
                {"account": self.expense, "debit_fc": Decimal("200"), "credit_fc": Decimal("0")},
            ],
        )

    def test_overdrawn_fx_bank_is_revalued(self):
        preview = revaluation_preview(self.company, self.usd, datetime.date(2026, 12, 31))
        row = next((d for d in preview["details"] if d["account_code"] == "1010"), None)
        self.assertIsNotNone(row, f"الحساب المكشوف غائب عن المعاينة: {preview['details']}")
        self.assertEqual(row["balance_fc"], "-200.00")
        self.assertEqual(row["difference"], "-1000.00")
        entry, _preview = revalue_currency(self.company, self.usd, datetime.date(2026, 12, 31), user=self.user)
        self.assertIsNotNone(entry)
        bank_net = sum(
            (
                line.debit - line.credit
                for line in JournalLine.objects.filter(
                    entry__company=self.company, account=self.bank, entry__status=JournalEntry.Status.POSTED
                )
            ),
            Decimal("0"),
        )
        # −200$ × 55 = −11,000.
        self.assertEqual(bank_net, Decimal("-11000.00"))
