"""بند 17 (المطابقة البنكية): حساب بنكي بعملة أجنبية.

كشف البنك بعملة الحساب (دولار مثلًا) والأرصدة الدفترية بالعملة الأساسية
(جنيه): مقارنتهما مباشرة تُنتج فرقًا وهميًا، ومطابقة بند كشف 1,000 دولار
مع قيد 48,500 جنيه مرفوضة دائمًا. الآن تُحسب المطابقة على الحساب الأجنبي
بعملة الحساب نفسها من مستندات حركة العملة الأجنبية المرحّلة، والقيود
اليدوية بالعملة الأساسية على نفس الحساب تُعرض مانعًا صريحًا بدل أن تُسقَط.
حساب العملة المحلية يعمل كما هو.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import get_or_create_currency
from modules.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import create_treasury_fx, post_treasury_fx

from .services import (
    add_statement_line,
    book_balance,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    match_statement_line,
)


class ForeignCurrencyReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd = get_or_create_currency("USD")
        self.revenue = get_account(self.company, "4000")

    def _account(self, currency=None):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الدولار" if currency else "بنك محلي",
            kind=TreasuryAccount.Kind.BANK,
            currency=currency,
            account=get_account(self.company, "1010"),
        )

    def _usd_receipt(self, account, amount_fc="1000", rate="50", day=None):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            currency=self.usd,
            amount_fc=Decimal(amount_fc),
            exchange_rate=Decimal(rate),
            transaction_date=day or datetime.date(2026, 1, 10),
            description="تحصيل دولاري",
            counterpart_account=self.revenue,
            created_by=self.user,
        )
        post_treasury_fx(doc, created_by=self.user)
        return doc

    def test_foreign_account_book_balance_is_in_the_account_currency(self):
        account = self._account(currency=self.usd)
        self._usd_receipt(account, amount_fc="1000", rate="50")
        # 1,000 دولار — لا 50,000 جنيه.
        self.assertEqual(book_balance(self.company, account, datetime.date(2026, 1, 31)), Decimal("1000.00"))

    def test_foreign_reconciliation_completes_when_statement_matches_in_usd(self):
        account = self._account(currency=self.usd)
        self._usd_receipt(account, amount_fc="1000", rate="50")
        recon = create_reconciliation(
            company=self.company,
            treasury_account=account,
            year=2026,
            month=1,
            statement_balance=Decimal("1000"),
            created_by=self.user,
        )
        line = add_statement_line(
            recon=recon,
            line_date=datetime.date(2026, 1, 10),
            description="إيداع دولاري بالكشف",
            amount=Decimal("1000"),
            user=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["currency_code"], "USD")
        self.assertEqual(summary["book_balance"], Decimal("1000.00"))
        # قبل المطابقة: القيد إيداع بالطريق، فيصبح المعدّل صفرًا والفرق 1,000.
        self.assertEqual(summary["deposits_in_transit"], Decimal("1000.00"))
        item = next(i for i in summary["book_items"] if i["amount"] == Decimal("1000.00"))
        match_statement_line(
            recon=recon,
            line=line,
            journal_entry=__import__("accounting.models", fromlist=["JournalEntry"]).JournalEntry.objects.get(
                pk=item["entry_id"]
            ),
            user=self.user,
        )
        recon.refresh_from_db()
        after = compute_summary(recon)
        self.assertEqual(after["difference"], Decimal("0.00"), after["blockers"])
        self.assertTrue(after["can_complete"], after["blockers"])
        completed = complete_reconciliation(recon, user=self.user)
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(completed.book_balance, Decimal("1000.00"))

    def test_manual_base_currency_entry_blocks_foreign_reconciliation(self):
        from accounting.services import post_journal

        account = self._account(currency=self.usd)
        self._usd_receipt(account, amount_fc="1000", rate="50")
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="قيد يدوي بالجنيه على حساب الدولار",
            lines=[
                {"account": account.account, "debit": Decimal("500")},
                {"account": "4000", "credit": Decimal("500")},
            ],
            created_by=self.user,
        )
        recon = create_reconciliation(
            company=self.company,
            treasury_account=account,
            year=2026,
            month=1,
            statement_balance=Decimal("1000"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        kinds = [b["kind"] for b in summary["blockers"]]
        self.assertIn("foreign_manual_entries", kinds)
        self.assertFalse(summary["can_complete"])

    def test_local_account_math_is_unchanged(self):
        account = self._account()
        recon = create_reconciliation(
            company=self.company,
            treasury_account=account,
            year=2026,
            month=1,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        self.assertIsNone(summary["currency_code"])
        self.assertEqual(summary["difference"], Decimal("0.00"))
        self.assertTrue(summary["can_complete"], summary["blockers"])
