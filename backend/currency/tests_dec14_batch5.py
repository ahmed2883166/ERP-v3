"""مراجعة 14/12 — الدفعة 5: العملات.

- إعادة التقييم تشمل الخزائن على حسابات دليل مخصصة لا 1000/1010 فقط.
- سعر صرف بأكثر من 6 منازل لا ينتج قيدًا غير قابل للعكس.
- امتصاص فرق التقريب لا يصنع سطرًا مدينًا ودائنًا معًا (IntegrityError 500).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal, reverse_journal
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revaluation_preview
from modules.tests import make_company
from treasury.models import TreasuryAccount

DAY = datetime.date(2026, 3, 31)


class CustomTreasuryRevaluationTests(TestCase):
    """(6) خزينة على حساب دليل مخصص تدخل إعادة التقييم."""

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 1, 1), rate=Decimal("5")
        )
        # حساب بنك مخصص 1025 مربوط بخزينة — خارج القائمة الثابتة 1000/1010.
        self.custom = ChartOfAccount.objects.create(
            company=self.company, code="1025", name_ar="بنك مخصص", kind=ChartOfAccount.Kind.ASSET
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مخصص",
            kind=TreasuryAccount.Kind.BANK,
            currency=self.usd,
            account=self.custom,
        )
        self.revenue = get_account(self.company, "4000")
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 2, 1),
            description="تحصيل دولاري",
            currency=self.usd,
            exchange_rate=Decimal("5"),
            lines=[
                {"account": self.custom, "debit": Decimal("5000"), "debit_fc": Decimal("1000")},
                {"account": self.revenue, "credit": Decimal("5000"), "credit_fc": Decimal("1000")},
            ],
            branch=self.branch,
        )
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 3, 1), rate=Decimal("6")
        )

    def test_custom_treasury_account_is_revalued(self):
        preview = revaluation_preview(self.company, self.usd, DAY)
        codes = [d["account_code"] for d in preview["details"]]
        self.assertIn("1025", codes)
        row = [d for d in preview["details"] if d["account_code"] == "1025"][0]
        # 1000 دولار × 6 = 6000 مقابل 5000 مسجّلة → فرق 1000.
        self.assertEqual(row["difference"], "1000.00")


class ReversibleRateTests(TestCase):
    """(8) سعر صرف عشري طويل لا يمنع عكس القيد."""

    def setUp(self):
        self.company, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.ar = get_account(self.company, "1100")
        self.revenue = get_account(self.company, "4000")

    def test_entry_with_long_rate_is_reversible(self):
        entry = post_journal(
            company=self.company,
            entry_date=DAY,
            description="فاتورة دولارية بسعر طويل",
            currency=self.usd,
            exchange_rate=Decimal("15.123456789"),
            lines=[
                {"account": self.ar, "debit_fc": Decimal("10000000")},
                {"account": self.revenue, "credit_fc": Decimal("10000000")},
            ],
        )
        reversal = reverse_journal(entry, created_by=self.user)
        self.assertIsNotNone(reversal.pk)
        self.assertEqual(reversal.reversal_of_id, entry.pk)


class RoundingAbsorptionTests(TestCase):
    """(9) امتصاص الفرق لا يصنع سطرًا بالجانبين."""

    def setUp(self):
        self.company, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.ar = get_account(self.company, "1100")

    def test_absorption_without_opposite_side_is_a_balance_error(self):
        with self.assertRaisesMessage(ValueError, "غير متوازن"):
            post_journal(
                company=self.company,
                entry_date=DAY,
                description="سطر واحد بمبلغ أجنبي",
                currency=self.usd,
                exchange_rate=Decimal("1"),
                lines=[{"account": self.ar, "debit_fc": Decimal("0.01")}],
            )
