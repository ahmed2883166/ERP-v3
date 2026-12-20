"""بند 53: سلسلة الكشف لا تحجب مطابقة صحيحة بعد شهر بلا مطابقة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount

from .services import add_statement_line, complete_reconciliation, compute_summary, create_reconciliation


class GapMonthChainTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الفجوة ٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
        )

    def _recon(self, month, balance):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=month,
            statement_balance=Decimal(balance),
        )

    def test_gap_month_lines_are_part_of_the_chain(self):
        january_done = self._recon(1, "100000")
        complete_reconciliation(january_done)
        # يناير بلا إكمال لكن بنوده مسجَّلة: حركتها +10,000.
        february = self._recon(2, "110000")
        add_statement_line(
            recon=february, line_date=datetime.date(2026, 2, 15), description="إيداع فبراير", amount=Decimal("10000")
        )
        march = self._recon(3, "110000")
        summary = compute_summary(march)
        self.assertEqual(summary["statement_chain"]["lines_total"], "10000.00")
        self.assertEqual(summary["statement_chain"]["gap_months"], [])
        self.assertTrue(summary["statement_chain"]["ok"])
        self.assertNotIn("statement_chain", [b["kind"] for b in summary["blockers"]])
        self.assertNotIn("statement_chain_gap", [b["kind"] for b in summary["blockers"]])

    def test_missing_month_asks_for_months_in_order_not_a_wrong_balance(self):
        january_done = self._recon(1, "100000")
        complete_reconciliation(january_done)
        # لا مطابقة ليناير أصلًا: حركته غير مسجَّلة، فالرسالة «طابق يناير أولًا»
        # لا «رصيد الكشف غير متسلسل».
        march = self._recon(3, "110000")
        summary = compute_summary(march)
        self.assertFalse(summary["statement_chain"]["ok"])
        kinds = [b["kind"] for b in summary["blockers"]]
        self.assertIn("statement_chain_gap", kinds)
        self.assertNotIn("statement_chain", kinds)
        gap_blocker = next(b for b in summary["blockers"] if b["kind"] == "statement_chain_gap")
        self.assertIn("2026-02", gap_blocker["items"][0]["detail"])
        self.assertFalse(summary["can_complete"])

    def test_no_gap_keeps_the_plain_chain_blocker(self):
        january = self._recon(1, "100000")
        complete_reconciliation(january)
        february = self._recon(2, "99000")
        summary = compute_summary(february)
        self.assertFalse(summary["statement_chain"]["ok"])
        self.assertIn("statement_chain", [b["kind"] for b in summary["blockers"]])
        self.assertNotIn("statement_chain_gap", [b["kind"] for b in summary["blockers"]])
