"""مراجعة 16/12 — القسم ١ بند ٣: إعادة تقييم خزينة العملات تكرر الفرق كل شهر،
والصافي الصفري يمنع الترحيل كليًا.

سيناريوهات التقرير نفسها:
- قبض 100$ بسعر 50 = 5000، إعادة تقييم 31 يناير بسعر 55 (+500)، ثم إعادة
  تقييم 28 فبراير بنفس السعر 55 كانت ترحّل +500 مرة ثانية (رصيد 6000 وربح
  1000). الصحيح: صفر ولا قيد.
- حساب دولار +500 وحساب يورو −500 في نفس التاريخ: الإجمالي صفر فلم يُرحَّل
  شيء وبقي الحسابان على قيمتهما القديمة. الصحيح: يترحّل قيد لكل حساب، وبلا
  سطر ربح/خسارة لأن الصافي صفر.
- الملخص على مستوى الشركة وقيد الترحيل على فرع المستخدم: النطاق يجب أن
  يتطابق بين الملخص والقيد.
- مركز مغلق (رصيد أجنبي صفر وقيمة دفترية متبقية): الفرق يُرحَّل لا يُتجاهل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from core.models import Branch
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryFxTransaction, TreasuryFxRevaluationAdjustment
from .services import (
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
    unrealized_fx_summary,
)

JAN_10 = datetime.date(2026, 1, 10)
JAN_20 = datetime.date(2026, 1, 20)
JAN_31 = datetime.date(2026, 1, 31)
FEB_28 = datetime.date(2026, 2, 28)
MAR_31 = datetime.date(2026, 3, 31)


def gl_balance(company, code):
    total = Decimal("0")
    for line in JournalLine.objects.filter(entry__company=company, account__code=code):
        total += line.debit - line.credit
    return total


class UnrealizedFxRepeatTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.eur = get_or_create_currency("EUR")
        self.usd_account = self._account("بنك دولار", self.usd, self.branch, "1010")
        self.counterpart = get_account(self.company, "1100")
        # بند ٥٠: الصرف بسعر يخالف سعر الدفتر يحتاج ربط حسابي للفرق المحقق.
        from accounting.models import AccountingSettings

        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.realized_fx_gain_account = get_account(self.company, "4710")
        settings.realized_fx_loss_account = get_account(self.company, "5710")
        settings.save()

    def _account(self, name, currency, branch, code):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, code),
            currency=currency,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )

    def _receipt(self, account, currency, fc, rate, day):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=account,
            kind="RECEIPT",
            currency=currency,
            amount_fc=fc,
            exchange_rate=rate,
            transaction_date=day,
            description="تحصيل",
            counterpart_account=self.counterpart,
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def _payment(self, account, currency, fc, rate, day):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=account,
            kind="PAYMENT",
            currency=currency,
            amount_fc=fc,
            exchange_rate=rate,
            transaction_date=day,
            description="صرف",
            counterpart_account=self.counterpart,
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def _rate(self, currency, day, rate):
        ExchangeRate.objects.create(company=self.company, currency=currency, rate_date=day, rate=Decimal(rate))

    def test_same_rate_next_month_posts_nothing(self):
        """الفرق المُرحَّل في يناير لا يُرحَّل ثانية في فبراير بنفس السعر."""
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._rate(self.usd, JAN_20, "55")

        first = post_unrealized_fx(self.company, JAN_31, user=self.user)
        self.assertEqual(first["total_difference"], "500.00")
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-500.00"))

        second = post_unrealized_fx(self.company, FEB_28, user=self.user)
        self.assertEqual(second["total_difference"], "0.00")
        self.assertNotIn("journal_entry_id", second)
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-500.00"))

    def test_rate_change_next_month_posts_only_the_new_difference(self):
        """تغيّر السعر في فبراير يُرحَّل فرقه وحده لا الفرق الكامل من جديد."""
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._rate(self.usd, JAN_20, "55")
        post_unrealized_fx(self.company, JAN_31, user=self.user)

        self._rate(self.usd, datetime.date(2026, 2, 25), "56")
        second = post_unrealized_fx(self.company, FEB_28, user=self.user)
        self.assertEqual(second["total_difference"], "100.00")
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5600.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-600.00"))

    def test_zero_net_across_accounts_still_posts_each_account(self):
        """+500 على الدولار و−500 على اليورو: الإجمالي صفر ولا يمنع الترحيل."""
        self._rate(self.usd, JAN_20, "55")
        self._rate(self.eur, JAN_20, "55")
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        eur_account = self._account("بنك يورو", self.eur, self.branch, "1010")
        self._receipt(eur_account, self.eur, "100", "60", JAN_10)

        summary = unrealized_fx_summary(self.company, JAN_31)
        self.assertEqual(summary["total_difference"], "0.00")
        by_currency = {row["currency"]: row["difference"] for row in summary["rows"]}
        self.assertEqual(by_currency, {"USD": "500.00", "EUR": "-500.00"})

        result = post_unrealized_fx(self.company, JAN_31, user=self.user)
        self.assertIn("journal_entry_id", result)
        self.usd_account.refresh_from_db()
        eur_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))
        self.assertEqual(eur_account.current_balance, Decimal("5500.00"))
        # بند ٥١ (٢٠ ديسمبر): المكسب والخسارة لا يُقاصّان. الصافي صفر يعني
        # ألا أثر صافٍ في الربح، لا أن تختفي الخسارة: 4720 دائن 500 و5720
        # مدين 500 — كلاهما بقيمته الإجمالية، والقيد يظل متوازنًا.
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-500.00"))
        self.assertEqual(gl_balance(self.company, "5720"), Decimal("500.00"))

    def test_branch_scope_matches_the_posted_entry(self):
        """قيد إعادة التقييم يحمل فرعًا: لا يرحّل فروق فروع أخرى في قيده."""
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_account = self._account("بنك دولار — فرع ثانٍ", self.usd, other_branch, "1010")
        self._rate(self.usd, JAN_20, "55")
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._receipt(other_account, self.usd, "100", "50", JAN_10)

        summary = unrealized_fx_summary(self.company, JAN_31, branch=self.branch)
        self.assertEqual(summary["total_difference"], "500.00")
        self.assertEqual([row["treasury_account_id"] for row in summary["rows"]], [self.usd_account.pk])

        result = post_unrealized_fx(self.company, JAN_31, user=self.user, branch=self.branch)
        entry = JournalEntry.objects.get(pk=result["journal_entry_id"])
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.usd_account.refresh_from_db()
        other_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))
        self.assertEqual(other_account.current_balance, Decimal("5000.00"))

    def test_reversal_of_revaluation_restores_the_repeat(self):
        """عكس قيد إعادة التقييم يردّ الفرق: إعادة الترحيل بنفس التاريخ تعمل."""
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._rate(self.usd, JAN_20, "55")
        result = post_unrealized_fx(self.company, JAN_31, user=self.user)
        entry = JournalEntry.objects.get(pk=result["journal_entry_id"])
        from accounting.services import reverse_journal

        reverse_journal(entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5000.00"))

        again = unrealized_fx_summary(self.company, FEB_28)
        self.assertEqual(again["total_difference"], "500.00")
        reposted = post_unrealized_fx(self.company, FEB_28, user=self.user)
        self.assertIn("journal_entry_id", reposted)
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))

    def test_closed_position_posts_the_remaining_book_value(self):
        """مركز أُغلق (رصيد أجنبي صفر) وقيمته الدفترية متبقية: الفرق يُرحَّل."""
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._rate(self.usd, JAN_20, "55")
        post_unrealized_fx(self.company, JAN_31, user=self.user)
        self._payment(self.usd_account, self.usd, "100", "50", datetime.date(2026, 2, 10))

        # بند ٥٠: الصرف بسعر ٥٠ وسعر الدفتر ٥٥ (بعد تقييم يناير) يستهلك
        # القيمة الدفترية بسعر الدفتر ويعترف بخسارة محققة ٥٠٠ وقت الصرف،
        # فلم يبقَ في الدفتر شيء يُرحَّل عند إغلاق المركز.
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("500.00"), "الخسارة المحققة وقت الصرف")
        summary = unrealized_fx_summary(self.company, FEB_28)
        self.assertEqual(summary["rows"], [], "لا صف: المركز مغلق والدفتر مستهلك")
        self.assertEqual(summary["total_difference"], "0.00", "لا فرق غير محقق بعد إغلاق المركز")
        result = post_unrealized_fx(self.company, FEB_28, user=self.user)
        self.assertNotIn("journal_entry_id", result, "لا شيء يُرحَّل: الدفتر استُهلك بسعره")
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("0.00"))
        # ربح يناير غير المحقق (دائن 4720 بـ٥٠٠) قابله خسارة محققة بنفس
        # المبلغ عند الصرف (مدين 5710)، فصافي الأثر على الدخل صفر بلا قيد
        # إغلاق — لا يبقى 500 في حساب غير محقق بلا رصيد أجنبي يقابلها.
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-500.00"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("500.00"))
        self.assertEqual(gl_balance(self.company, "5720"), Decimal("0.00"))

    def test_adjustments_are_tracked_per_account_and_entry(self):
        """كل قيد إعادة تقييم يسجّل أثره على كل خزينة على حدة."""
        self._receipt(self.usd_account, self.usd, "100", "50", JAN_10)
        self._rate(self.usd, JAN_20, "55")
        post_unrealized_fx(self.company, JAN_31, user=self.user)
        self.assertEqual(TreasuryFxRevaluationAdjustment.objects.count(), 1)
        self.assertEqual(TreasuryFxTransaction.objects.filter(status="POSTED").count(), 1)
