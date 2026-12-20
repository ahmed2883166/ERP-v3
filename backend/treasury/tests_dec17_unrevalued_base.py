"""مراجعة 16/12 — القسم ١ بند ٣ (الجزء الباقي): الجزء غير المُعاد تقييمه كان يُستبعد بصمت.

حساب دولار عليه رصيد افتتاحي 5,000 بالعملة الأساسية وقبض 100$ بسعر 50:
إعادة التقييم تُعيد تقييم الـ100$ فقط (5,500) وتترك الـ5,000 كما هي —
وهذا صحيح، لكن الأستاذ كان يبقى 10,500 بلا أي سطر يفسّر الفرق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    available_balance_as_of,
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
    post_treasury_opening,
    unrealized_fx_summary,
)

JAN_05 = datetime.date(2026, 1, 5)
JAN_10 = datetime.date(2026, 1, 10)
JAN_31 = datetime.date(2026, 1, 31)


class UnrevaluedBaseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.usd_account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("5000"),
            current_balance=Decimal("0"),
        )

    def _receipt(self, fc, rate, day):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.usd_account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=day,
            description="تحصيل",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def test_foreign_account_with_only_opening_balance_is_not_skipped(self):
        """خزينة أجنبية رصيدها كله افتتاحي: تُعرض ولا تُسقَط من الإجمالي."""
        # بند ٤٩: الافتتاحي بعملة أجنبية يُرحَّل بمبلغ أجنبي وسعر صرف، ثم
        # يُفرَّغان هنا لمحاكاة سجل قديم (قبل الإصلاح) ليبقى مغطًّى مسار
        # العرض الصريح في unrevalued_base بدل أن يُفقد بصمت.
        self.usd_account.opening_amount_fc = Decimal("100")
        self.usd_account.opening_rate = Decimal("50")
        self.usd_account.save(update_fields=["opening_amount_fc", "opening_rate"])
        post_treasury_opening(self.usd_account, user=self.user, entry_date=JAN_05)
        self.usd_account.opening_amount_fc = None
        self.usd_account.opening_rate = None
        self.usd_account.save(update_fields=["opening_amount_fc", "opening_rate"])
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JAN_31, rate=Decimal("55"))

        summary = unrealized_fx_summary(self.company, JAN_31)
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == self.usd_account.pk)

        # لا مستندات أجنبية: لا رصيد أجنبي ولا قيمة دفترية، فكل شيء غير مُعاد تقييمه.
        self.assertEqual(row["fc_balance"], "0")
        self.assertEqual(row["book_value"], "0")
        self.assertEqual(row["revalued"], "0.00")
        self.assertEqual(row["difference"], "0.00")
        self.assertEqual(row["ledger_balance"], "5000.00")
        self.assertEqual(row["unrevalued_base"], "5000.00")
        self.assertEqual(summary["total_unrevalued_base"], "5000.00")
        # المعادلة: الأستاذ = المُعاد تقييمه + غير المُعاد تقييمه.
        self.assertEqual(
            Decimal(row["ledger_balance"]),
            Decimal(row["revalued"]) + Decimal(row["unrevalued_base"]),
        )

    def test_opening_balance_on_foreign_account_is_reported_not_lost(self):
        # بند ٤٩: الافتتاحي بعملة أجنبية يُرحَّل بمبلغ أجنبي وسعر صرف، ثم
        # يُفرَّغان هنا لمحاكاة سجل قديم (قبل الإصلاح) ليبقى مغطًّى مسار
        # العرض الصريح في unrevalued_base بدل أن يُفقد بصمت.
        self.usd_account.opening_amount_fc = Decimal("100")
        self.usd_account.opening_rate = Decimal("50")
        self.usd_account.save(update_fields=["opening_amount_fc", "opening_rate"])
        post_treasury_opening(self.usd_account, user=self.user, entry_date=JAN_05)
        self.usd_account.opening_amount_fc = None
        self.usd_account.opening_rate = None
        self.usd_account.save(update_fields=["opening_amount_fc", "opening_rate"])
        self._receipt("100", "50", JAN_10)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JAN_31, rate=Decimal("55"))

        summary = unrealized_fx_summary(self.company, JAN_31)
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == self.usd_account.pk)

        # الـ100$ فقط تُعاد تقييمها: 5,000 + 500.
        self.assertEqual(row["book_value"], "5000.00")
        self.assertEqual(row["revalued"], "5500.00")
        self.assertEqual(row["difference"], "500.00")
        # والـ5,000 الافتتاحية تظهر صريحة لا مفقودة.
        self.assertEqual(row["unrevalued_base"], "5000.00")
        self.assertEqual(row["ledger_balance"], "10000.00")
        self.assertEqual(summary["total_unrevalued_base"], "5000.00")

        post_unrealized_fx(self.company, JAN_31, user=self.user)
        self.usd_account.refresh_from_db()
        # الأستاذ = المُعاد تقييمه + غير المُعاد تقييمه، بالضبط.
        self.assertEqual(
            available_balance_as_of(self.usd_account, JAN_31),
            Decimal(row["revalued"]) + Decimal(row["unrevalued_base"]),
        )
