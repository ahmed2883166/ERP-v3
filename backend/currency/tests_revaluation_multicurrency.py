"""إعادة تقييم عملة واحدة في حساب بنك متعدد العملات.

البنك يحمل 100 USD و50 EUR و1,000 EGP. إعادة تقييم الدولار يجب أن
تقارن قيمة الـ100 دولار بقيمتها الدفترية وحدها (قيود الدولار +
قيود إعادة تقييم الدولار السابقة)، لا بالرصيد الأساسي المجمع
الشامل لليورو والجنيه — وإلا خرج فرق أرباح/خسائر العملة خاطئًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings
from core.clock import today as clock_today

from accounting.services import effective_journal_lines, get_account, post_journal
from core.services import create_fiscal_year, get_or_create_currency

from .models import ExchangeRate
from .services import revaluation_preview, revalue_currency
from .tests import make_company


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class MultiCurrencyRevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.eur = get_or_create_currency("EUR")
        self.today = clock_today()
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        # أسعار الإيداع: دولار 40، يورو 50.
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.eur, rate_date=self.today, rate=Decimal("50"))
        # إيداع 100$ → 4,000 أساسي.
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيداع دولاري",
            currency=self.usd,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
            ],
        )
        # إيداع 50€ → 2,500 أساسي.
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيداع يورو",
            currency=self.eur,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("50"), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("50")},
            ],
        )
        # إيداع 1,000 جنيه بالعملة الأساسية.
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيداع جنيه",
            lines=[
                {"account": self.bank, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
        )
        # رصيد البنك الأساسي المجمع = 4,000 + 2,500 + 1,000 = 7,500.
        self.assertEqual(self._bank_base(), Decimal("7500.00"))

    def _bank_base(self):
        row = (
            effective_journal_lines(self.company)
            .filter(account=self.bank)
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))

    def test_revalue_usd_only_uses_usd_carrying_value(self):
        # الدولار يرتفع 40 → 50 غدًا: 100$ تساوي 5,000 مقابل دفتري
        # 4,000 → ربح 1,000 بالضبط (المقارنة بالرصيد المجمع 7,500
        # كانت ستعطي خسارة وهمية 2,500).
        tomorrow = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=tomorrow, rate=Decimal("50"))
        preview = revaluation_preview(self.company, self.usd, tomorrow)
        self.assertEqual(preview["total_difference"], "1000.00")
        detail = preview["details"][0]
        self.assertEqual(detail["account_code"], "1010")
        self.assertEqual(detail["balance_fc"], "100.00")
        self.assertEqual(detail["balance_base"], "4000.00")
        self.assertEqual(detail["target_base"], "5000.00")

        entry, _ = revalue_currency(self.company, self.usd, tomorrow, user=self.user)
        self.assertIsNotNone(entry)
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1010"], (Decimal("1000.00"), Decimal("0")))
        self.assertEqual(lines["4720"], (Decimal("0"), Decimal("1000.00")))
        # البنك المجمع = 1,000 جنيه + 5,000 دولار + 2,500 يورو.
        self.assertEqual(self._bank_base(), Decimal("8500.00"))

        # إعادة تشغيل الدولار بالسعر نفسه: قيد إعادة التقييم السابق
        # للدولار محسوب في قيمته الدفترية فلا فرق ولا قيد جديد.
        entry2, preview2 = revalue_currency(self.company, self.usd, tomorrow, user=self.user)
        self.assertIsNone(entry2)
        self.assertEqual(preview2["total_difference"], "0.00")

        # اليورو لم يتغير سعره: فرقه صفر رغم وجود قيد إعادة تقييم
        # الدولار في الحساب نفسه — لا يختلط بقيمته الدفترية.
        eur_preview = revaluation_preview(self.company, self.eur, tomorrow)
        self.assertEqual(eur_preview["total_difference"], "0.00")
        self.assertEqual(eur_preview["details"], [])

        # اليورو يرتفع 50 → 60 بعد غد: 50€ تساوي 3,000 مقابل دفتري
        # 2,500 → ربح 500 بالضبط، والجنيه والدولار لا يمسان.
        day_after = self.today + datetime.timedelta(days=2)
        # نهاية ديسمبر: day_after يقع في السنة الميلادية التالية، وسنة
        # الشركة المالية تغطي سنة الإنشاء وحدها — فتُفتح سنة التاريخ
        # الجديد حتى يجد الترحيل فترة مفتوحة تغطيه (كما في يناير الحقيقي).
        if day_after.year != self.today.year:
            create_fiscal_year(self.company, day_after.year)
        ExchangeRate.objects.create(company=self.company, currency=self.eur, rate_date=day_after, rate=Decimal("60"))
        eur_entry, eur_preview2 = revalue_currency(self.company, self.eur, day_after, user=self.user)
        self.assertEqual(eur_preview2["total_difference"], "500.00")
        self.assertEqual(eur_preview2["details"][0]["balance_base"], "2500.00")
        self.assertIsNotNone(eur_entry)
        # البنك المجمع = 1,000 + 5,000 + 3,000 = 9,000.
        self.assertEqual(self._bank_base(), Decimal("9000.00"))
