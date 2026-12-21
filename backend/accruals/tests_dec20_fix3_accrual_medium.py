"""دفعة إصلاح 3 — أصول-11: حارس عكس المستحق/الإطفاء.

- عكس فاتورة في الشهر لا يرفض تسجيل مستحق مشروع (تصفية بالمصدر).
- عكس مستحق في فترة لاحقة يمنع إعادة تسجيله في شهره الأصلي.
- قسط إطفاء عُكس في فترة لاحقة يُعاد ترحيله بتاريخ العكس لا شهره.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, post_journal, reverse_journal
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .services import amortize_prepayment, record_accrual, record_prepayment, reverse_accrual, reverse_amortization


def gl_balance(company, code, *, through=None):
    lines = effective_journal_lines(company).filter(account__code=code)
    if through is not None:
        lines = lines.filter(entry__entry_date__lte=through)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class AccrualMediumFix3Tests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        from accounting.services import seed_default_chart

        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def test_invoice_reversal_in_month_does_not_block_accrual(self):
        invoice_entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 5),
            description="فاتورة بيع",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            source_type="sales_invoice",
        )
        reverse_journal(invoice_entry, entry_date=datetime.date(2026, 2, 10))
        accrual = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("3000"),
            description="مستحق مشروع",
            due_date=datetime.date(2026, 2, 1),
            record_date=datetime.date(2026, 1, 20),
        )
        self.assertEqual(accrual.amount, Decimal("3000"))

    def test_accrual_reversal_later_blocks_rerecord_in_original_month(self):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("3000"),
            description="إيجار",
            due_date=datetime.date(2026, 2, 1),
            record_date=datetime.date(2026, 1, 10),
        )
        reverse_accrual(accrual.pk, entry_date=datetime.date(2026, 2, 10))
        with self.assertRaisesMessage(ValidationError, "سبق عكس استحقاق"):
            record_accrual(
                company=self.company,
                expense_account=self.expense,
                amount=Decimal("3000"),
                description="إيجار بديل",
                due_date=datetime.date(2026, 2, 1),
                record_date=datetime.date(2026, 1, 20),
            )

    def test_amortization_repost_after_later_reversal_dated_at_reversal(self):
        prep = record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("12000"),
            months=12,
            start_month=datetime.date(2026, 1, 1),
            description="إيجار سنة",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 1, 1),
        )
        row = amortize_prepayment(prep, 2026, 1)
        self.assertEqual(row.journal_entry.entry_date, datetime.date(2026, 1, 31))
        reverse_amortization(row.pk, entry_date=datetime.date(2026, 2, 15))
        reposted = amortize_prepayment(prep, 2026, 1)
        # إعادة الترحيل في فترة التصحيح لا في يناير — مصروف يناير يبقى
        # قسطًا واحدًا (1,000) لا مضاعفًا.
        self.assertEqual(reposted.journal_entry.entry_date, datetime.date(2026, 2, 15))
        self.assertEqual(gl_balance(self.company, "6000", through=datetime.date(2026, 1, 31)), Decimal("1000"))
