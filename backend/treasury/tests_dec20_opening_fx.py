"""الرصيد الافتتاحي بالعملة الأجنبية يدخل إعادة التقييم (بند ٤٩).

قبل الإصلاح: الافتتاحي يُرحَّل كأنه عملة الشركة ويُستبعد من إعادة
التقييم (لا مبلغ أجنبي محفوظ)، فيبقى فرق العملة عليه بلا حساب أبدًا.
الآن: خزينة أجنبية برصيد افتتاحي تحتاج مبلغًا أجنبيًا وسعر صرف،
والافتتاحي يدخل طرفي المقارنة في `unrealized_fx_summary`.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import seed_default_chart
from core.models import Currency
from core.services import create_company_with_setup
from core.testing import unique_company_name

from .models import TreasuryAccount
from .services import post_treasury_opening, unrealized_fx_summary


class OpeningFxTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", symbol="$")
        self.today = datetime.date.today()
        self._seq = 0

    def _ledger(self):
        self._seq += 1
        code = f"19{self._seq:02d}"
        return ChartOfAccount.objects.create(
            company=self.company, code=code, name_ar=f"خزينة اختبار {code}", kind=ChartOfAccount.Kind.ASSET
        )

    def _account(self, *, currency=None, opening="0", fc=None, rate=None):
        account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة أجنبية",
            kind=TreasuryAccount.Kind.CASH,
            account=self._ledger(),
            currency=currency,
            opening_balance=Decimal(opening),
            opening_amount_fc=None if fc is None else Decimal(fc),
            opening_rate=None if rate is None else Decimal(rate),
        )
        return account

    def test_foreign_opening_requires_fc_and_rate(self):
        account = self._account(currency=self.usd, opening="50000")
        with self.assertRaisesMessage(ValidationError, "بالعملة الأجنبية"):
            post_treasury_opening(account, user=None, entry_date=self.today)

    def test_foreign_opening_with_fc_and_rate_posts_converted_entry(self):
        account = self._account(currency=self.usd, opening="0", fc="1000", rate="50")
        entry = post_treasury_opening(account, user=None, entry_date=self.today)
        self.assertIsNotNone(entry)
        account.refresh_from_db()
        self.assertEqual(account.opening_balance, Decimal("50000.00"), "القيد بالعملة الأساسية = fc × السعر")

    def test_mismatched_opening_is_refused(self):
        account = self._account(currency=self.usd, opening="40000", fc="1000", rate="50")
        with self.assertRaisesMessage(ValidationError, "لا يساوي"):
            post_treasury_opening(account, user=None, entry_date=self.today)

    def test_base_currency_opening_unchanged(self):
        account = self._account(currency=None, opening="5000")
        entry = post_treasury_opening(account, user=None, entry_date=self.today)
        self.assertIsNotNone(entry, "خزينة العملة الأساسية تمرّ بلا حقول جديدة")

    def test_foreign_zero_opening_passes(self):
        account = self._account(currency=self.usd, opening="0")
        self.assertIsNone(post_treasury_opening(account, user=None, entry_date=self.today))

    def test_foreign_opening_enters_unrealized_fx(self):
        account = self._account(currency=self.usd, opening="0", fc="1000", rate="50")
        post_treasury_opening(account, user=None, entry_date=self.today)
        # سعر الإقفال 55: الفرق غير المحقق = ١٬٠٠٠ × (٥٥ − ٥٠) = ٥٬٠٠٠
        summary = unrealized_fx_summary(self.company, self.today, rate_by_currency={self.usd.pk: Decimal("55")})
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == account.pk)
        self.assertEqual(Decimal(row["fc_balance"]), Decimal("1000"))
        self.assertEqual(Decimal(row["book_value"]), Decimal("50000.00"))
        self.assertEqual(Decimal(row["difference"]), Decimal("5000.00"))
        self.assertEqual(Decimal(row["unrevalued_base"]), Decimal("0.00"), "الافتتاحي لم يبقَ خارج إعادة التقييم")

    def test_base_only_opening_derives_fc_from_opening_date_rate(self):
        """افتتاحي أُدخل بالمبلغ الأساسي وحده: يُشتق الأجنبي من سعر تاريخه."""
        from currency.models import ExchangeRate

        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("27"))
        account = self._account(currency=self.usd, opening="4050")

        entry = post_treasury_opening(account, user=None, entry_date=self.today)

        self.assertIsNotNone(entry, "حالة مشروعة: المستخدم يعرف المبلغ الأساسي فقط")
        account.refresh_from_db()
        self.assertEqual(account.opening_amount_fc, Decimal("150.00"))
        self.assertEqual(account.opening_rate, Decimal("27.000000"))
        summary = unrealized_fx_summary(self.company, self.today, rate_by_currency={self.usd.pk: Decimal("30")})
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == account.pk)
        self.assertEqual(row["fc_balance"], "150.00")
        self.assertEqual(Decimal(row["difference"]), Decimal("450.00"), "١٥٠ × (٣٠ − ٢٧)")

    def test_derived_opening_keeps_user_amount_with_rate_15_7(self):
        """سعر ١٥٫٧: التقريب لا يرفض رقم المستخدم (٤٬٠٥٠ تفضل ٤٬٠٥٠)."""
        from currency.models import ExchangeRate

        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("15.7"))
        account = self._account(currency=self.usd, opening="4050")

        entry = post_treasury_opening(account, user=None, entry_date=self.today)

        self.assertIsNotNone(entry)
        account.refresh_from_db()
        self.assertEqual(account.opening_balance, Decimal("4050.00"), "رقم المستخدم زي ما كتبه")
        self.assertEqual(account.opening_amount_fc, Decimal("257.96"))
        self.assertEqual(account.opening_rate, Decimal("15.700000"))

    def test_derived_opening_with_non_terminating_rate(self):
        from currency.models import ExchangeRate

        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("15.73"))
        account = self._account(currency=self.usd, opening="4050")

        post_treasury_opening(account, user=None, entry_date=self.today)

        account.refresh_from_db()
        self.assertEqual(account.opening_balance, Decimal("4050.00"))
        self.assertEqual(account.opening_amount_fc, Decimal("257.47"))

    def test_manual_values_keep_the_strict_cent_guard(self):
        """القيم المكتوبة بإيد: الحارس القديم (قرش) زي ما هو."""
        account = self._account(currency=self.usd, opening="4050", fc="257.96", rate="15.7")
        with self.assertRaisesMessage(ValidationError, "لا يساوي"):
            post_treasury_opening(account, user=None, entry_date=self.today)
