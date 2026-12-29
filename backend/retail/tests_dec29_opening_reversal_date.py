"""عكس الرصيد الافتتاحي: أثر العكس كله بتاريخ العكس لا بتاريخ الافتتاح.

العيب: `reverse_opening_stock` كانت تسجّل حركة المخزون وعكس فروق التكلفة
بتاريخ `opening_date` بينما عكس القيد يقع بتاريخ يوم العكس — فيظهر أثر العكس
في فترتين مختلفتين، ويفشل العكس كله إذا كانت فترة الافتتاح مقفلة (`post_journal`
يرفض الترحيل في فترة مقفلة)، فيبقى المستخدم بلا مسار تصحيح للرصيد الافتتاحي.

الإصلاح: تاريخ عكس واحد (الصريح أو يوم العكس) لحركة المخزون وفروق التكلفة
والقيد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.clock import today as clock_today
from core.services import create_fiscal_year
from retail.models import OpeningStock, Product, StockMovement
from retail.services import create_opening_stock, reverse_opening_stock
from retail.tests import make_company


class OpeningReversalDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.opening_date = datetime.date(2026, 1, 5)
        cls.reversal_date = datetime.date(2026, 2, 20)
        create_fiscal_year(cls.company, 2026)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف افتتاحي",
            sku="OPEN-REV-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("500"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _opening(self):
        return create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("400"),
            opening_date=self.opening_date,
            created_by=self.user,
        )

    def _movement(self, entry):
        return StockMovement.objects.get(
            company=self.company,
            kind=StockMovement.Kind.OPENING_REVERSAL,
            source_type="opening_stock",
            source_id=str(entry.pk),
        )

    def test_stock_movement_and_journal_follow_the_reversal_date(self):
        entry = self._opening()
        entry = reverse_opening_stock(
            entry,
            reason="تصحيح رصيد افتتاحي",
            created_by=self.user,
            entry_date=self.reversal_date,
        )
        self.assertEqual(entry.status, OpeningStock.Status.REVERSED)
        self.assertEqual(self._movement(entry).movement_date, self.reversal_date)
        self.assertEqual(entry.reversal_journal_entry.entry_date, self.reversal_date)

    def test_without_an_explicit_date_the_reversal_is_dated_today(self):
        entry = self._opening()
        entry = reverse_opening_stock(entry, reason="تصحيح رصيد افتتاحي", created_by=self.user)
        self.assertEqual(self._movement(entry).movement_date, clock_today())
        self.assertEqual(entry.reversal_journal_entry.entry_date, clock_today())
