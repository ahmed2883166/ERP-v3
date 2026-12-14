"""مراجعة 14/12 — الدفعة 5: تسوية إقرار القيمة المضافة بعد إقفال السنة.

قيد التسوية اليدوية كان يُرحَّل بتاريخ نهاية فترة الإقرار؛ فإن كانت
تلك الفترة (أو سنتها) مقفلة رُفض الإقرار كله بلا مسار. الآن تُرحَّل
التسوية في فترة مفتوحة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.models import Period
from core.services import create_fiscal_year
from tax.models import VatReturn
from tax.services import _post_manual_adjustment
from tax.tests import VatReturnTests


class AdjustmentAfterYearCloseTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)
        # سنة 2025 بفتراتها، وفترة يناير منها مقفلة.
        self.fy25 = create_fiscal_year(self.company, 2025)
        self.jan = Period.objects.filter(fiscal_year=self.fy25, start_date__month=1).first()
        self.assertIsNotNone(self.jan)
        self.jan.is_closed = True
        self.jan.save(update_fields=["is_closed"])
        # سنة مفتوحة تغطي اليوم.
        create_fiscal_year(self.company, timezone.localdate().year)
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_key="2025-01",
            period_start=datetime.date(2025, 1, 1),
            period_end=datetime.date(2025, 1, 31),
            adjustment=Decimal("100"),
            status=VatReturn.Status.DRAFT,
        )

    def test_adjustment_posts_in_an_open_period(self):
        entry = _post_manual_adjustment(self.vat, user=self.user)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, "POSTED")
        self.assertNotEqual(entry.entry_date, datetime.date(2025, 1, 31))
        self.assertLessEqual(entry.entry_date, timezone.localdate())
        lines = list(entry.lines.all())
        self.assertEqual(sum(l.debit for l in lines), Decimal("100.00"))
        self.assertEqual(sum(l.credit for l in lines), Decimal("100.00"))
