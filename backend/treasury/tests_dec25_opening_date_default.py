"""الرصيد الافتتاحي للخزينة يُقيَّد على بداية أقدم سنة مالية، لا تاريخ التشغيل.

شركة تبدأ ٢٠٢٥ وتفتح خزينتها في ٢٠٢٦ كانت تسجّل رصيدها بتاريخ اليوم، فتدخل
حركة افتتاحية داخل ٢٠٢٦ وتختل مطابقة أول المدة لسنة ٢٠٢٥.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from accounting.services import get_or_create_account
from core.models import FiscalYear
from core.services import create_company_with_setup
from django.test import TestCase
from treasury.models import TreasuryAccount
from treasury.services import default_opening_entry_date, post_treasury_opening

D = Decimal


class OpeningDateDefaultTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة افتتاحي")
        # سنة أقدم من سنة الإنشاء: الرصيد يخص بدايتها.
        FiscalYear.objects.create(
            company=cls.company,
            name="2025",
            start_date=datetime.date(2025, 1, 1),
            end_date=datetime.date(2025, 12, 31),
        )

    def test_default_is_the_oldest_fiscal_year_start(self):
        self.assertEqual(default_opening_entry_date(self.company), datetime.date(2025, 1, 1))

    def test_opening_entry_lands_on_the_fiscal_year_start(self):
        account = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(self.company, "1000"),
            current_balance=D("0"),
            opening_balance=D("100000"),
        )
        post_treasury_opening(account, entry_date=default_opening_entry_date(self.company))
        entry = JournalEntry.objects.get(
            company=self.company, source_type="treasury_opening", source_id=str(account.pk)
        )
        # القيد على ١ يناير ٢٠٢٥ لا على تاريخ التشغيل.
        self.assertEqual(entry.entry_date, datetime.date(2025, 1, 1))
        account.refresh_from_db()
        self.assertEqual(account.current_balance, D("100000.00"))
