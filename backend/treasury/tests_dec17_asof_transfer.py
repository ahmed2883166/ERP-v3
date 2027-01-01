"""المتاح كما في تاريخ وتحويل عُكس لاحقًا (بند ٢/١٣ — تقرير ١٧ ديسمبر).

تحويل 5,000 من الصندوق إلى البنك بتاريخ 5 مارس ثم عُكس في 20 مارس:
«المتاح كما في 10 مارس» كان ينساه (يُستثنى كل تحويل له قيد عكس)، فيظهر
الصندوق كأن التحويل لم يقع. الأثر كما هو اليوم ناقص أثره في ذلك اليوم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from treasury.models import TreasuryAccount
from treasury.services import (
    available_balance_as_of,
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
)

DAY_TRANSFER = datetime.date(2026, 3, 5)
DAY_MID = datetime.date(2026, 3, 10)
DAY_REVERSE = datetime.date(2026, 3, 20)


class AvailableBalanceAsOfTransferTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: بيانات ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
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
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("50000"),
            transaction_date=datetime.date(2026, 3, 1),
            description="تمويل الصندوق",
            created_by=self.user,
        )

    # «النهاردة» مثبتة ٢٠٢٦-١٢-١٧: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يقع في ٢٠٢٧ فلا يرجع الرصيد في ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 17))
    def test_reversed_transfer_still_counts_for_earlier_dates(self):
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("5000"),
            transfer_date=DAY_TRANSFER,
            description="تحويل",
            created_by=self.user,
        )
        self.assertEqual(available_balance_as_of(self.cash, DAY_MID), Decimal("45000"))
        reverse_treasury_transfer(transfer, created_by=self.user)
        # التحويل وقع فعلًا قبل 10 مارس: المتاح في ذلك التاريخ 45,000.
        self.assertEqual(available_balance_as_of(self.cash, DAY_MID), Decimal("45000"))
        # وبعد تاريخ العكس (17 ديسمبر) رجع 50,000.
        self.assertEqual(available_balance_as_of(self.cash, datetime.date(2026, 12, 31)), Decimal("50000"))
