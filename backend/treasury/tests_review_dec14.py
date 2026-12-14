"""مراجعة 14/12/2026 — ترحيل فروق العملة غير المحققة مرة واحدة.

الثغرة: post_unrealized_fx يحسب الفرق بين القيمة الدفترية الأصلية وسعر
الإقفال ثم يُرحّل قيدًا جديدًا في كل نداء؛ إعادة الضغط على «ترحيل الفرق»
كانت ترحّل الفرق نفسه مرة أخرى فيتضاعف ربح/خسارة 4720-5720. الآن: قيد
واحد لكل تاريخ إقفال، والتعديل بعكس القيد ثم ترحيله من جديد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from core.models import Currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import create_treasury_fx, post_treasury_fx, post_unrealized_fx


class UnrealizedFxOnceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.today = datetime.date.today()
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc="100",
            exchange_rate="50",
            transaction_date=self.today,
            description="تحصيل دولاري",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        post_treasury_fx(doc, created_by=self.user)
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=self.today,
            rate=Decimal("55"),
        )

    def test_second_posting_for_same_date_is_refused(self):
        first = post_unrealized_fx(self.company, self.today, user=self.user)
        self.assertIn("journal_entry_id", first)
        with self.assertRaises(ValueError):
            post_unrealized_fx(self.company, self.today, user=self.user)
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="fx_revaluation").count(),
            1,
            "قيد فرق عملة واحد لكل تاريخ إقفال",
        )
