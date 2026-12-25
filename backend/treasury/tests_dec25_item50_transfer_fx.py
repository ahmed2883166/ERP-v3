"""بند ٥٠ — التحويل بين خزينتين بعملتين مختلفتين.

قبل الإصلاح كان مرفوضًا برسالة «غير مدعوم؛ سجّله قبضًا وصرفًا». الآن:
سعر الصرف على التحويل، والمصدر الأجنبي يُستهلك بسعر دفتره، والوجهة
تُقيَّد بسعر التحويل، والفرق بينهما فرق عملة محقق على حساب فروق العملة
(4710/5710) — لا إيراد ولا مصروف تشغيلي. وتحويل العملة الواحدة كما كان
بالحرف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from core.clock import today as clock_today
from reconciliation.services import fx_book_balance
from treasury.models import TreasuryAccount, TreasuryTransfer
from treasury.services import (
    create_treasury_fx,
    post_treasury_transaction,
    post_treasury_fx,
    post_treasury_transfer,
    reverse_treasury_transfer,
)
from treasury.tests_dec17_partials import make_company

DAY = datetime.date(2026, 3, 10)


def _gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class TransferFxTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.usd_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        self.egp_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مصري",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1000"),
        )
        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.realized_fx_gain_account = get_account(self.company, "4710")
        settings.realized_fx_loss_account = get_account(self.company, "5710")
        settings.save()
        # رصيد أجنبي مُسجَّل: 1,000 دولار بسعر دفتر 48 = 48,000.
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.usd_bank,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal("1000"),
            exchange_rate=Decimal("48"),
            transaction_date=datetime.date(2026, 3, 1),
            description="شراء دولار",
            counterpart_account=get_account(self.company, "3000"),
            created_by=self.user,
        )
        post_treasury_fx(doc, created_by=self.user)
        # رصيد مصري 50,000 ليخرج منه التحويل.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.egp_bank,
            kind="RECEIPT",
            amount=Decimal("50000"),
            transaction_date=datetime.date(2026, 3, 1),
            description="تمويل البنك المصري",
            created_by=self.user,
        )

    def _balances(self):
        self.usd_bank.refresh_from_db()
        self.egp_bank.refresh_from_db()
        return self.usd_bank.current_balance, self.egp_bank.current_balance

    def _transfer(self, **kwargs):
        params = {
            "company": self.company,
            "from_account": self.usd_bank,
            "to_account": self.egp_bank,
            "from_amount": Decimal("400"),
            "exchange_rate": Decimal("50"),
            "transfer_date": DAY,
            "created_by": self.user,
        }
        params.update(kwargs)
        return post_treasury_transfer(**params)

    def test_same_currency_transfer_is_unchanged(self):
        """نفس العملة زي الأول بالحرف: لا سعر ولا فرق، والطرفان بالمبلغ نفسه."""
        usd_cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق دولار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.usd_bank,
            to_account=usd_cash,
            amount=Decimal("4800"),
            amount_fc=Decimal("100"),
            exchange_rate=Decimal("48"),
            transfer_date=DAY,
            created_by=self.user,
        )
        self.assertEqual(transfer.status, TreasuryTransfer.Status.POSTED)
        usd_cash.refresh_from_db()
        self.usd_bank.refresh_from_db()
        self.assertEqual(self.usd_bank.current_balance, Decimal("43200.00"))
        self.assertEqual(usd_cash.current_balance, Decimal("4800.00"))
        # سطران فقط بلا فرق عملة، والمبلغ الأساسي = المبلغ الأجنبي × السعر.
        self.assertEqual(transfer.journal_entry.lines.count(), 2)
        self.assertEqual(transfer.fx_difference, Decimal("0.00"))
        self.assertEqual(transfer.amount, Decimal("4800.00"))
        self.assertEqual(transfer.from_amount, Decimal("100.00"))
        self.assertEqual(transfer.to_amount, Decimal("100.00"))
        self.assertEqual(transfer.to_base_amount, Decimal("4800.00"))
        self.assertEqual(_gl_balance(self.company, "4710"), Decimal("0.00"))

    def test_cross_currency_transfer_moves_each_side_in_its_own_currency(self):
        transfer = self._transfer()
        # المرسل: 400 دولار بسعر دفتره 48 = 19,200. المستلم: 400 × 50 = 20,000.
        self.assertEqual(self._balances(), (Decimal("28800.00"), Decimal("70000.00")))
        self.assertEqual(transfer.from_amount, Decimal("400.00"))
        self.assertEqual(transfer.exchange_rate, Decimal("50.000000"))
        self.assertEqual(transfer.to_amount, Decimal("20000.00"))
        self.assertEqual(transfer.to_base_amount, Decimal("20000.00"))
        self.assertEqual(transfer.amount, Decimal("19200.00"))
        lines = {line.account.code: (line.debit, line.credit) for line in transfer.journal_entry.lines.all()}
        self.assertEqual(lines["1000"], (Decimal("20000.00"), Decimal("0.00")))
        self.assertEqual(lines["1010"], (Decimal("0.00"), Decimal("19200.00")))
        # فرق العملة المحقق 800 ربحًا على 4710 — لا إيراد تشغيلي.
        self.assertEqual(lines["4710"], (Decimal("0.00"), Decimal("800.00")))
        self.assertEqual(transfer.fx_difference, Decimal("800.00"))
        # الرصيد الأجنبي المتبقي بالدولار: 600.
        self.assertEqual(fx_book_balance(self.usd_bank, DAY), Decimal("600.00"))

    def test_fx_loss_goes_to_the_loss_account(self):
        transfer = self._transfer(exchange_rate=Decimal("46"))
        # المستلم 400 × 46 = 18,400، والدفتر 19,200: خسارة 800.
        self.assertEqual(transfer.fx_difference, Decimal("-800.00"))
        self.assertEqual(self._balances(), (Decimal("28800.00"), Decimal("68400.00")))
        lines = {line.account.code: (line.debit, line.credit) for line in transfer.journal_entry.lines.all()}
        self.assertEqual(lines["5710"], (Decimal("800.00"), Decimal("0.00")))
        self.assertEqual(lines["1000"], (Decimal("18400.00"), Decimal("0.00")))

    def test_base_to_foreign_transfer_books_the_foreign_amount(self):
        # من بنك مصري (بالأساسية) إلى بنك الدولار: 50,000 جنيه بسعر 50 = 1,000 دولار.
        transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.egp_bank,
            to_account=self.usd_bank,
            from_amount=Decimal("50000"),
            exchange_rate=Decimal("50"),
            transfer_date=DAY,
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(transfer.to_amount, Decimal("1000.00"))
        self.assertEqual(transfer.fx_difference, Decimal("0.00"))
        self.assertEqual(transfer.to_base_amount, Decimal("50000.00"))
        self.assertEqual(fx_book_balance(self.usd_bank, DAY), Decimal("2000.00"))
        self.assertEqual(self._balances(), (Decimal("98000.00"), Decimal("0.00")))
        self.assertEqual(_gl_balance(self.company, "4710"), Decimal("0.00"))

    def test_zero_or_negative_rate_refused(self):
        for rate in (Decimal("0"), Decimal("-5")):
            with self.assertRaises(ValueError):
                self._transfer(exchange_rate=rate)
        self.assertEqual(self._balances(), (Decimal("48000.00"), Decimal("50000.00")))
        self.assertEqual(TreasuryTransfer.objects.count(), 0)

    def test_rate_required_between_two_currencies(self):
        with self.assertRaises(ValueError):
            self._transfer(exchange_rate=None)
        self.assertEqual(TreasuryTransfer.objects.count(), 0)

    def test_reverse_restores_both_sides_and_the_fx_entry(self):
        transfer = self._transfer()
        reverse_treasury_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, TreasuryTransfer.Status.REVERSED)
        self.assertEqual(self._balances(), (Decimal("48000.00"), Decimal("50000.00")))
        # العكس بتاريخ اليوم: التحويل كان فعّالًا يوم 10 مارس وحده.
        self.assertEqual(fx_book_balance(self.usd_bank, DAY), Decimal("600.00"))
        self.assertEqual(fx_book_balance(self.usd_bank, clock_today()), Decimal("1000.00"))
        self.assertEqual(_gl_balance(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(_gl_balance(self.company, "1010"), Decimal("48000.00"))

    def test_api_create_cross_currency_and_reject_zero_rate(self):
        client = APIClient()
        client.force_authenticate(self.user)
        payload = {
            "company": self.company.pk,
            "from_account": self.usd_bank.pk,
            "to_account": self.egp_bank.pk,
            "from_amount": "400",
            "exchange_rate": "50",
            "transfer_date": str(DAY),
        }
        resp = client.post("/api/treasury/transfers/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["to_amount"]), Decimal("20000.00"))
        self.assertEqual(Decimal(resp.data["fx_difference"]), Decimal("800.00"))
        bad = dict(payload, exchange_rate="0")
        resp = client.post("/api/treasury/transfers/", bad, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سعر الصرف", str(resp.data))
