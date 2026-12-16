"""مراجعة 16/12 — البند 7: إقفال سنة أحدث قبل أقدم مفتوحة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, preview_close
from accounting.services import post_journal
from accounting.tests import make_company
from core.services import create_fiscal_year


class CloseOrderTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)
        self.fy25 = create_fiscal_year(self.company, 2025)
        for day, amount in ((datetime.date(2024, 6, 15), "1000"), (datetime.date(2025, 6, 15), "2000")):
            post_journal(
                company=self.company,
                entry_date=day,
                description="إيراد",
                lines=[
                    {"account": "1000", "debit": Decimal(amount)},
                    {"account": "4000", "credit": Decimal(amount)},
                ],
            )

    def test_closing_2025_before_open_2024_is_refused(self):
        with self.assertRaises(ValueError):
            close_fiscal_year(self.company, self.fy25, user=self.user)
        self.fy25.refresh_from_db()
        self.assertFalse(self.fy25.is_closed)
        self.assertIsNone(self.fy25.closing_entry_id)

    def test_preview_lists_prior_open_year_blocker(self):
        preview = preview_close(self.company, self.fy25)
        self.assertFalse(preview["can_close"])
        self.assertIn("prior_year_open", [b["kind"] for b in preview["blockers"]])

    def test_closing_in_order_works(self):
        close_fiscal_year(self.company, self.fy24, user=self.user)
        fy, entry = close_fiscal_year(self.company, self.fy25, user=self.user)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry)
