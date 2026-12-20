"""فرق العملة المحقق عند الصرف من خزينة أجنبية (بند ٥٠).

قبل الإصلاح: الصرف بسعر يخالف سعر الدفتر كان يستهلك القيمة الدفترية
بسعر الصرف، فيتبخر الفرق المحقق وتتضخم فروق إعادة التقييم. الآن:
الدفتر يُستهلك بسعر الدفتر، والفرق يُقيَّد على ربط «أرباح/خسائر فروق
عملة محققة»، وغياب الربط يوقف الصرف برسالة تسمّيه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from treasury.models import TreasuryAccount
from treasury.services import (
    create_treasury_fx,
    post_treasury_fx,
    unrealized_fx_summary,
)
from treasury.tests_dec17_partials import make_company


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class RealizedFxOnPaymentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        self.gain = get_account(self.company, "4710")
        self.loss = get_account(self.company, "5710")

    def _link(self, gain=True, loss=True):
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.realized_fx_gain_account = self.gain if gain else None
        settings.realized_fx_loss_account = self.loss if loss else None
        settings.save()

    def _receipt(self, fc="1000", rate="50"):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=datetime.date(2026, 1, 10),
            description="شراء دولار",
            counterpart_account=get_account(self.company, "3000"),
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def _payment(self, fc="500", rate="55"):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="PAYMENT",
            currency=self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=datetime.date(2026, 1, 20),
            description="سداد بسعر أعلى",
            counterpart_account=get_account(self.company, "6000"),
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def test_payment_at_higher_rate_recognizes_realized_gain(self):
        self._link()
        self._receipt()
        self._payment()

        # ٥٠٠$ بسعر دفتر ٥٠ = ٢٥٬٠٠٠ قيمة دفترية، والمدفوع ٢٧٬٥٠٠ ⇒ ربح ٢٬٥٠٠
        self.assertEqual(_balance(self.company, "4710"), Decimal("-2500.00"), "الربح المحقق يُقيَّد وقت الصرف")
        summary = unrealized_fx_summary(
            self.company, datetime.date(2026, 1, 31), rate_by_currency={self.usd.pk: Decimal("55")}
        )
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == self.account.pk)
        self.assertEqual(row["fc_balance"], "500.00")
        self.assertEqual(row["book_value"], "25000.00", "الدفتر المتبقي بسعره الأصلي لا بسعر الصرف")
        self.assertEqual(row["difference"], "2500.00", "غير المحقق على الـ٥٠٠ المتبقية فقط")

    def test_payment_at_lower_rate_recognizes_realized_loss(self):
        self._link()
        self._receipt()
        self._payment(rate="45")

        # ٥٠٠ × ٥٠ = ٢٥٬٠٠٠ دفتر، والمدفوع ٢٢٬٥٠٠ ⇒ خسارة ٢٬٥٠٠
        self.assertEqual(_balance(self.company, "5710"), Decimal("2500.00"))
        summary = unrealized_fx_summary(
            self.company, datetime.date(2026, 1, 31), rate_by_currency={self.usd.pk: Decimal("45")}
        )
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == self.account.pk)
        self.assertEqual(row["book_value"], "25000.00")

    def test_missing_mapping_refuses_payment(self):
        self._link(gain=False, loss=False)
        self._receipt()
        with self.assertRaisesMessage(ValueError, "أرباح فروق عملة محققة"):
            self._payment()

    def test_payment_at_book_rate_needs_no_mapping(self):
        self._link(gain=False, loss=False)
        self._receipt()
        self._payment(rate="50")  # بسعر الدفتر: لا فرق محقق ولا ربط مطلوب

        self.assertEqual(_balance(self.company, "4710"), Decimal("0.00"))
