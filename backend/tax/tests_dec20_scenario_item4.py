"""سيناريو بند ٤ (مش متأكد): عكس تسوية إقرار فيه تسوية يدوية.

السؤال: هل عكس التسوية يصفّر التسوية اليدوية ويغيّر صافي الإقرار المقدَّم؟
السيناريو: مخرجات 700 + تسوية يدوية 100 = صافي 800، مقدَّم ومسدد، ثم عكس
التسوية — نقيس الصافي والتسوية ورصيد 2100 قبل وبعد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from tax.models import VatReturn
from tax.services import (
    create_vat_return,
    reverse_vat_settlement,
    settle_vat_return,
    submit_vat_return,
    vat_account_balance,
)
from treasury.models import TreasuryAccount

JAN = (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))


class Item4ScenarioTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: بيانات يناير ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 20),
            description="ضريبة مخرجات",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("700")},
            ],
            created_by=self.user,
        )

    def test_reversing_settlement_with_manual_adjustment(self):
        vat = create_vat_return(self.company, *JAN, user=self.user)
        vat.adjustment = Decimal("100")
        vat.adjustment_reason = "تسوية يدوية"
        vat.save(update_fields=["adjustment", "adjustment_reason"])
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        print("بعد التقديم:", vat.net_payable, "adjustment", vat.adjustment, "2100", vat_account_balance(self.company))
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 2, 5),
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        print(
            "بعد السداد:",
            vat.net_payable,
            "adjustment",
            vat.adjustment,
            "2100",
            vat_account_balance(self.company),
            vat.status,
        )
        reverse_vat_settlement(vat, user=self.user)
        vat.refresh_from_db()
        print(
            "بعد العكس:",
            "net",
            vat.net_payable,
            "adjustment",
            vat.adjustment,
            "2100",
            vat_account_balance(self.company),
            "status",
            vat.status,
            "settlement_entry",
            vat.settlement_entry_id,
        )
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        # السلوك بعد قرار ٢٠ ديسمبر: الإقرار المقدَّم بيفضل ٨٠٠ والتسوية
        # اليدوية ١٠٠ زي ما أُعلنوا، ورصيد 2100 رجع ٨٠٠، والإقرار قابل
        # لإعادة السداد بالصافي المقدَّم نفسه.
        self.assertEqual(vat.net_payable, Decimal("800.00"))
        self.assertEqual(vat.adjustment, Decimal("100.00"))
        self.assertEqual(vat_account_balance(self.company), Decimal("800.00"))
        resettled = settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 2, 6),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertIsNotNone(resettled.settlement_entry_id)
