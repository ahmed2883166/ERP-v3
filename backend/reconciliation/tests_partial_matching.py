"""المطابقة الجزئية لبنود كشف البنك.

بند الكشف يُطابَق على أجزاء: مجموع المطابَق (matched_total) يُشتق من
التوزيعات + المطابقة المفردة القديمة، وحالته تُشتق منه (UNMATCHED /
PARTIALLY_MATCHED / MATCHED). الإكمال يبقى مشترطًا مطابقة كل بند بالكامل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount

from .models import BankReconciliation
from .services import (
    add_statement_line,
    complete_reconciliation,
    compute_summary,
    create_bank_fee_from_line,
    match_statement_line,
)


class PartialMatchingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
        )
        self.recon = BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=1,
            statement_balance=Decimal("99750"),
        )
        self.line = add_statement_line(
            recon=self.recon,
            line_date=datetime.date(2026, 1, 20),
            description="رسوم وعمولات",
            amount=Decimal("-250"),
        )

    def _bank_entry(self, amount, description="حركة بنكية"):
        """قيد دفتري على حساب البنك بمبلغ موقَّع (سالب = سحب)."""
        expense = get_account(self.company, "6000")
        bank = get_account(self.company, "1010")
        signed = Decimal(amount)
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 21),
            description=description,
            lines=[
                {
                    "account": expense,
                    "debit": abs(signed),
                    "credit": Decimal("0"),
                },
                {
                    "account": bank,
                    "debit": Decimal("0"),
                    "credit": abs(signed),
                },
            ],
            source_type="manual",
        )

    def _line_row(self):
        summary = compute_summary(self.recon)
        return next(row for row in summary["statement_lines"] if row["id"] == self.line.pk)

    def test_fee_less_than_line_leaves_partially_matched(self):
        # سيناريو الطلب: بند 250 سحب، رسوم 100 ← القيد يُرحَّل ويُربط
        # كجزء، والبند يبقى جزئيًا والمتبقي 150.
        entry = create_bank_fee_from_line(recon=self.recon, line=self.line, amount=Decimal("100"))

        self.assertEqual(entry.source_type, "bank_fee")
        self.line.refresh_from_db()
        self.assertIsNone(self.line.matched_entry_id)
        self.assertEqual(self.line.matched_total, Decimal("-100.00"))
        self.assertEqual(self.line.match_status, "PARTIALLY_MATCHED")
        row = self._line_row()
        self.assertEqual(row["matched_total"], Decimal("-100.00"))
        self.assertEqual(row["unmatched_amount"], Decimal("-150.00"))
        self.assertEqual(row["match_status"], "PARTIALLY_MATCHED")
        self.assertEqual(len(row["allocations"]), 1)
        self.assertEqual(row["allocations"][0]["journal_entry"], entry.pk)

    def test_second_entry_covers_remaining_and_matches(self):
        create_bank_fee_from_line(recon=self.recon, line=self.line, amount=Decimal("100"))
        second = self._bank_entry("-150", "عمولة تحويل")

        match_statement_line(recon=self.recon, line=self.line, journal_entry=second)

        self.line.refresh_from_db()
        self.assertEqual(self.line.matched_total, Decimal("-250.00"))
        self.assertEqual(self.line.match_status, "MATCHED")
        row = self._line_row()
        self.assertEqual(row["unmatched_amount"], Decimal("0.00"))
        self.assertEqual(row["match_status"], "MATCHED")
        self.assertEqual(compute_summary(self.recon)["unmatched_statement_lines"], [])

    def test_match_over_remaining_is_refused(self):
        create_bank_fee_from_line(recon=self.recon, line=self.line, amount=Decimal("100"))
        bigger = self._bank_entry("-200", "سحب أكبر من المتبقي")

        with self.assertRaisesMessage(ValueError, "يتجاوز المتبقي من بند الكشف"):
            match_statement_line(recon=self.recon, line=self.line, journal_entry=bigger)
        self.assertEqual(self._line_row()["unmatched_amount"], Decimal("-150.00"))

    def test_completion_refused_with_partial_line(self):
        create_bank_fee_from_line(recon=self.recon, line=self.line, amount=Decimal("100"))
        summary = compute_summary(self.recon)
        self.assertIn("unmatched_statement_lines", [b["kind"] for b in summary["blockers"]])
        with self.assertRaises(ValueError):
            complete_reconciliation(self.recon)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.DRAFT)
        self.assertTrue(JournalEntry.objects.filter(source_type="bank_fee").exists())

    def test_serializing_many_lines_does_not_query_per_line(self):
        """matched_total لا يعمل استعلامًا لكل بند: ٢٠٠ بند بعدد ثابت من الاستعلامات."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from reconciliation.models import StatementLine
        from reconciliation.serializers import StatementLineSerializer

        create_bank_fee_from_line(recon=self.recon, line=self.line, amount=Decimal("100"))
        for index in range(199):
            add_statement_line(
                recon=self.recon,
                line_date=datetime.date(2026, 1, 10),
                description=f"بند {index}",
                amount=Decimal("-1"),
            )
        queryset = StatementLine.objects.filter(reconciliation=self.recon).prefetch_related("match_allocations")
        with CaptureQueriesContext(connection) as captured:
            data = StatementLineSerializer(queryset, many=True).data
        self.assertEqual(len(data), 200)
        fee_row = next(row for row in data if row["id"] == self.line.pk)
        self.assertEqual(fee_row["match_status"], "PARTIALLY_MATCHED")
        self.assertEqual(Decimal(fee_row["matched_total"]), Decimal("-100.00"))
        print("QUERIES_200_LINES", len(captured))
        self.assertLess(len(captured), 10)
