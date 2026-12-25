"""TRE-2: القبض من خزينة أجنبية بعد إعادة تقييم يقيّد الفرق المحقق،
ورصيد أجنبي صفر مع بقية دفترية يُسوَّى بدل أن يُترك معلّقًا."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from treasury.models import TreasuryAccount
from treasury.services import create_treasury_fx, post_treasury_fx, unrealized_fx_summary
from treasury.tests_dec17_partials import make_company


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class FxReceiptAfterRevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار TRE-2",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        self.gain = get_account(self.company, "4710")
        self.loss = get_account(self.company, "5710")
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.realized_fx_gain_account = self.gain
        settings.realized_fx_loss_account = self.loss
        settings.save()

    def _doc(self, kind, fc, rate, day, counterpart="3000"):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind=kind,
            currency=self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=day,
            description=f"{kind} {fc} USD بسعر {rate}",
            counterpart_account=get_account(self.company, counterpart),
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def test_payment_above_the_foreign_balance_is_refused(self):
        self._doc("RECEIPT", "1000", "50", datetime.date(2026, 1, 10))
        with self.assertRaises(ValueError) as ctx:
            self._doc("PAYMENT", "1500", "50", datetime.date(2026, 1, 20), counterpart="6000")
        message = str(ctx.exception)
        self.assertIn("بنك دولار TRE-2", message)
        self.assertIn("USD", message)

    def test_receipt_without_currency_tracked_counterpart_has_no_difference(self):
        # الطرف المقابل في حركة الخزينة حساب دليل بلا ربط شريك، فالقيمة
        # الدفترية له غير معروفة: القبض يُرحّل بالمبلغ الأساسي بلا فرق.
        self._doc("RECEIPT", "1000", "50", datetime.date(2026, 1, 10))
        self._doc("RECEIPT", "200", "60", datetime.date(2026, 1, 20))
        self.assertEqual(_balance(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(_balance(self.company, "5710"), Decimal("0.00"))
        # والقيمة الدفترية للخزينة = مجموع ما دُفع فعلًا.
        summary = unrealized_fx_summary(
            self.company, datetime.date(2026, 1, 31), rate_by_currency={self.usd.pk: Decimal("60")}
        )
        row = next(r for r in summary["rows"] if r["treasury_account_id"] == self.account.pk)
        self.assertEqual(row["book_value"], "62000.00")
