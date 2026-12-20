"""ب-2: فرق عملة محقق عند قبض يُقفل ذمة أجنبية."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from treasury.models import TreasuryAccount
from treasury.services import create_treasury_fx, post_treasury_fx, reverse_treasury_fx
from treasury.tests_dec17_partials import make_company


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((line.debit for line in lines), Decimal("0")) - sum(
        (line.credit for line in lines), Decimal("0")
    )


class RealizedFxOnReceiptTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار ب-2",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.realized_fx_gain_account = get_account(self.company, "4710")
        settings_row.realized_fx_loss_account = get_account(self.company, "5710")
        settings_row.save()

    def _receipt(self, *, rate="46", book="45000"):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal("1000"),
            exchange_rate=Decimal(rate),
            transaction_date=datetime.date(2026, 1, 10),
            description="تحصيل ذمة أجنبية",
            counterpart_account=get_account(self.company, "1100"),
            counterpart_book_amount=Decimal(book) if book is not None else None,
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def test_receipt_above_book_recognizes_gain_and_closes_receivable(self):
        self._receipt()
        # مدين بنك 46,000 / دائن ذمة 45,000 / دائن ربح محقق 1,000
        self.assertEqual(_balance(self.company, "1100"), Decimal("-45000.00"))
        self.assertEqual(_balance(self.company, "4710"), Decimal("-1000.00"))
        self.assertEqual(_balance(self.company, "1010"), Decimal("46000.00"))

    def test_receipt_below_book_recognizes_loss(self):
        self._receipt(rate="44")
        self.assertEqual(_balance(self.company, "1100"), Decimal("-45000.00"))
        self.assertEqual(_balance(self.company, "5710"), Decimal("1000.00"))

    def test_receipt_without_book_amount_unchanged(self):
        self._receipt(book=None)
        self.assertEqual(_balance(self.company, "1100"), Decimal("-46000.00"))
        self.assertEqual(_balance(self.company, "4710"), Decimal("0"))

    def test_reverse_mirrors_realized_gain(self):
        doc = self._receipt()
        reverse_treasury_fx(doc, created_by=self.user)
        self.assertEqual(_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(_balance(self.company, "4710"), Decimal("0"))
        self.assertEqual(_balance(self.company, "1010"), Decimal("0"))

    def test_book_amount_rejected_on_payment(self):
        with self.assertRaisesMessage(ValueError, "القبض فقط"):
            create_treasury_fx(
                company=self.company,
                treasury_account=self.account,
                kind="PAYMENT",
                currency=self.usd,
                amount_fc=Decimal("100"),
                exchange_rate=Decimal("46"),
                transaction_date=datetime.date(2026, 1, 10),
                counterpart_account=get_account(self.company, "6000"),
                counterpart_book_amount=Decimal("4500"),
                created_by=self.user,
            )
