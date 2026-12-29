"""بند ٣ — إقفال السنة مسموح في يوم نهايتها.

من التقرير: «إقفال السنة مرفوض في يوم نهايتها (end_date < today)».

المانع في `_early_close_blocker` صار `end_date <= today → None`، أي أن
الإقفال في يوم نهاية السنة نفسه مسموح، والمرفوض هو ما يسبق النهاية.
هذا الاختبار يثبت السلوك على التاريخ الحقيقي: سنة تنتهي اليوم تُقفل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, preview_close
from accounting.services import post_journal
from accounting.tests import make_company
from core.models import FiscalYear
from core.services import build_periods


class CloseOnEndDateTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        # سنة مالية تنتهي اليوم بالضبط — الحالة التي كان المانع يرفضها.
        self.fy = FiscalYear.objects.create(
            company=self.company,
            name=f"سنة تنتهي {self.today}",
            start_date=self.today - datetime.timedelta(days=364),
            end_date=self.today,
        )
        build_periods(self.fy)

    def test_year_ending_today_can_be_closed(self):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيراد يوم الإقفال",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
        )
        preview = preview_close(self.company, self.fy)
        early = [b for b in preview.get("blockers", []) if b.get("kind") == "early_close"]
        self.assertEqual(early, [], "يوم نهاية السنة لا يُعدّ إقفالًا مبكرًا")

        close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        self.assertIsNotNone(self.fy.closing_entry_id)
