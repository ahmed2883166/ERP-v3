"""A1/A4: إعادة فتح سنة لاحقتها مقفلة، واستعادة الفترات بدقة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.services import post_journal
from accounting.tests import make_company
from core.services import create_fiscal_year


class ReopenChainTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 6, 15),
            description="إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
        )

    def test_reopen_refused_while_later_year_closed(self):
        close_fiscal_year(self.company, self.fy24, user=self.user)
        fy25 = create_fiscal_year(self.company, 2025)
        close_fiscal_year(self.company, fy25, user=self.user)
        with self.assertRaises(ValueError) as ctx:
            reopen_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertIn("تحذير", str(ctx.exception))
        self.assertIn("الأحدث أولًا", str(ctx.exception))
        self.fy24.refresh_from_db()
        self.assertTrue(self.fy24.is_closed)
        # سلسلة الفتح بالترتيب العكسي تعمل.
        reopen_fiscal_year(self.company, fy25, user=self.user)
        reopen_fiscal_year(self.company, self.fy24, user=self.user)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)

    def test_reopen_restores_only_periods_closed_by_year_close(self):
        june = self.fy24.periods.get(start_date=datetime.date(2024, 6, 1))
        june.is_closed = True
        june.save(update_fields=["is_closed"])
        close_fiscal_year(self.company, self.fy24, user=self.user)
        reopen_fiscal_year(self.company, self.fy24, user=self.user)
        states = {p.start_date.month: p.is_closed for p in self.fy24.periods.all()}
        self.assertTrue(states[6])  # أُغلقت قبل إقفال السنة — تبقى مغلقة
        self.assertEqual(sum(states.values()), 1)

    def test_reopen_required_period_only(self):
        close_fiscal_year(self.company, self.fy24, user=self.user)
        march = self.fy24.periods.get(start_date=datetime.date(2024, 3, 1))
        reopen_fiscal_year(self.company, self.fy24, user=self.user, period=march)
        states = {p.start_date.month: p.is_closed for p in self.fy24.periods.all()}
        self.assertFalse(states[3])
        self.assertEqual(sum(states.values()), 11)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)
