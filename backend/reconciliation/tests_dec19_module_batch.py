"""بنود موديول المطابقة البنكية — دفعة ١٩ ديسمبر.

- LM-004: تسلسل كشف الحساب — رصيد الشهر السابق + حركة الشهر = رصيد الشهر.
- L-033: رسوم بنكية من بند الكشف مباشرة (قيد مصروف + مطابقة البند).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount

from .models import BankReconciliation
from .services import add_statement_line, complete_reconciliation, compute_summary, create_bank_fee_from_line


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class _Base(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            # رصيد افتتاحي على الحساب (المسار القديم) = الرصيد الدفتري بلا قيد.
            opening_balance=Decimal("100000"),
        )

    def _recon(self, month, statement_balance):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=month,
            statement_balance=Decimal(statement_balance),
        )


class StatementChainTests(_Base):
    """LM-004: رصيد الشهر السابق + بنود الشهر = رصيد الكشف."""

    def test_mismatched_chain_blocks_completion(self):
        january = self._recon(1, "100000")
        complete_reconciliation(january)

        february = self._recon(2, "105000")
        add_statement_line(
            recon=february, line_date=datetime.date(2026, 2, 5), description="إيداع", amount=Decimal("5000")
        )
        summary = compute_summary(february)
        # 100,000 + 5,000 = 105,000 — متسلسل.
        self.assertTrue(summary["statement_chain"]["ok"])
        self.assertNotIn("statement_chain", [b["kind"] for b in summary["blockers"]])

        # رصيد كشف مسجَّل خطأ (110,000): التسلسل مكسور ويُمنع الإكمال.
        february.statement_balance = Decimal("110000")
        february.save(update_fields=["statement_balance"])
        summary = compute_summary(february)
        self.assertFalse(summary["statement_chain"]["ok"])
        self.assertIn("statement_chain", [b["kind"] for b in summary["blockers"]])
        self.assertFalse(summary["can_complete"])

    def test_missing_line_is_caught_by_chain(self):
        january = self._recon(1, "100000")
        complete_reconciliation(january)

        # بند سحب 1,000 غير مُدخل، ورصيد الكشف 99,000.
        february = self._recon(2, "99000")
        summary = compute_summary(february)
        self.assertFalse(summary["statement_chain"]["ok"])
        self.assertIn("statement_chain", [b["kind"] for b in summary["blockers"]])


class BankFeeFromLineTests(_Base):
    """L-033: قيد رسوم بنكية من بند الكشف + مطابقته."""

    def test_bank_fee_posts_expense_and_matches_line(self):
        recon = self._recon(1, "99750")
        line = add_statement_line(
            recon=recon,
            line_date=datetime.date(2026, 1, 20),
            description="رسوم إدارة حساب",
            amount=Decimal("-250"),
        )
        entry = create_bank_fee_from_line(recon=recon, line=line)

        self.assertEqual(entry.source_type, "bank_fee")
        self.assertEqual(entry.entry_date, datetime.date(2026, 1, 20))
        by_code = {row.account.code: row for row in entry.lines.all()}
        # الحساب الافتراضي للرسوم هو 6010 «مصروفات بنكية وعمولات»
        # (accounting/services.py:344) — تغيّر عن 6000 في 9f411704 مع تعليق
        # في الخدمة، وبقي التوقع هنا على القديم فسقط بKeyError. و6000
        # «مصروفات عمومية وإدارية» (accounting/services.py:341) مكان آخر
        # تمامًا: خلط عمولات البنك فيه يشوّه تحليل المصروفات.
        self.assertEqual(by_code["6010"].debit, Decimal("250.00"))
        self.assertEqual(by_code["1010"].credit, Decimal("250.00"))
        line.refresh_from_db()
        self.assertEqual(line.matched_entry_id, entry.pk)
        summary = compute_summary(recon)
        self.assertEqual(summary["unmatched_statement_lines"], [])

    def test_bank_fee_refused_on_deposit_line(self):
        recon = self._recon(1, "100000")
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 1, 5), description="إيداع", amount=Decimal("1000")
        )
        with self.assertRaisesMessage(ValueError, "ليس سحبًا"):
            create_bank_fee_from_line(recon=recon, line=line)
        self.assertFalse(JournalEntry.objects.filter(source_type="bank_fee").exists())

    def test_bank_fee_refused_on_matched_line(self):
        recon = self._recon(1, "99750")
        line = add_statement_line(
            recon=recon,
            line_date=datetime.date(2026, 1, 20),
            description="رسوم",
            amount=Decimal("-250"),
        )
        create_bank_fee_from_line(recon=recon, line=line)
        line.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "مطابَق بالفعل"):
            create_bank_fee_from_line(recon=recon, line=line)
