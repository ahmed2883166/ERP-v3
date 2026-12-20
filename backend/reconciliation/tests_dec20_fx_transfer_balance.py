"""بند ٢٠٩ — تحويل بعملة الحساب الأجنبية خارج رصيد المطابقة.

التحويل بين حسابين بعملة أجنبية واحدة يحمل `amount_fc` وسعر الصرف على
المستند، لكن رصيد مطابقة الحساب الأجنبي كان يُبنى من مستندات العملة
وحدها: بنك استقبل ١٠٠ دولار بتحويل ظهر رصيده الدفتري ٠٫٠٠، والمستند
نفسه ظهر في مانع «قيود بعملة الشركة على حساب بعملة أجنبية» — فتُستحيل
مطابقة البنك الأجنبي مع أي تحويل، والمانع يوصف مستندًا معروف المبلغ
بعملة الحساب وصفًا خاطئًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.models import Currency
from modules.tests import make_company
from reconciliation.services import (
    add_statement_line,
    book_balance,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    match_statement_line,
)
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction, post_treasury_transfer


class ForeignTransferBalanceTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", symbol="$")
        self.src = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة دولار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            currency=self.usd,
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        self.today = datetime.date.today()
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.src,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=self.today,
            description="تمويل الخزينة",
        )

    def _transfer(self, amount_fc="100", rate="50"):
        return post_treasury_transfer(
            company=self.company,
            from_account=self.src,
            to_account=self.bank,
            amount=Decimal(amount_fc) * Decimal(rate),
            amount_fc=Decimal(amount_fc),
            exchange_rate=Decimal(rate),
            transfer_date=self.today,
            created_by=self.user,
        )

    def _recon(self, statement_balance):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal(statement_balance),
            created_by=self.user,
        )

    def test_incoming_transfer_is_counted_in_the_foreign_book_balance(self):
        self._transfer()
        self.assertEqual(book_balance(self.company, self.bank, self.today), Decimal("100.00"))

    def test_outgoing_transfer_is_subtracted_from_the_foreign_book_balance(self):
        self._transfer()
        post_treasury_transfer(
            company=self.company,
            from_account=self.bank,
            to_account=self.src,
            amount=Decimal("1500"),
            amount_fc=Decimal("30"),
            exchange_rate=Decimal("50"),
            transfer_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(book_balance(self.company, self.bank, self.today), Decimal("70.00"))

    def test_transfer_is_no_longer_reported_as_a_company_currency_entry(self):
        self._transfer()
        summary = compute_summary(self._recon("100"))
        self.assertNotIn("foreign_manual_entries", [b["kind"] for b in summary["blockers"]])
        self.assertEqual([i["amount"] for i in summary["book_items"]], [Decimal("100.00")])

    def test_foreign_bank_reconciliation_completes_with_the_transfer_matched(self):
        self._transfer()
        recon = self._recon("100")
        summary = compute_summary(recon)
        item = summary["book_items"][0]
        line = add_statement_line(
            recon=recon, line_date=self.today, description="تحويل وارد", amount=Decimal("100"), user=self.user
        )
        from accounting.models import JournalEntry

        match_statement_line(
            recon=recon,
            line=line,
            journal_entry=JournalEntry.objects.get(pk=item["entry_id"]),
            user=self.user,
        )
        recon.refresh_from_db()
        summary = compute_summary(recon)
        self.assertEqual(summary["difference"], Decimal("0.00"))
        self.assertEqual(summary["blockers"], [])
        self.assertEqual(complete_reconciliation(recon, user=self.user).status, "COMPLETED")
