"""حارسان في إقرار القيمة المضافة — ٢٢ ديسمبر ٢٠٢٦.

البند ٥ (الجزء الثاني): `_vat_prior_declared_outstanding` كانت تقارن تاريخ
المقاصة بـ`period_end` حتى عند قياس **الرصيد الافتتاحي** (as_of_end=False)،
فمقاصة وقعت يوم ٢٥ من الشهر الحالي كانت تُغيّر بأثر رجعي رصيد يوم ١.

البند ٦: `reopen_vat_return_by_offset` كانت تفحص الإقرارات اللاحقة بحالتي
SUBMITTED وSETTLED فقط، فتُسقط OFFSET وREFUND — أي يُفتح إقرار شهر سابق
رغم أن إقرار الشهر التالي أُقفل بالمقاصة أو استُرد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.services import create_fiscal_year
from tax.models import VatReturn
from tax.services import _vat_prior_declared_outstanding, reopen_vat_return_by_offset
from tax.tests import make_company

NOV_START = datetime.date(2026, 11, 1)
NOV_END = datetime.date(2026, 11, 30)
DEC_START = datetime.date(2026, 12, 1)
DEC_END = datetime.date(2026, 12, 31)
SETTLED_INSIDE_DECEMBER = timezone.make_aware(datetime.datetime(2026, 12, 25, 10, 0))


class VatPriorOutstandingOffsetDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.prior = VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=NOV_START,
            period_end=NOV_END,
            net_payable=Decimal("1000.00"),
            status=VatReturn.Status.OFFSET,
            offset_settled_at=SETTLED_INSIDE_DECEMBER,
        )

    def test_opening_balance_ignores_settlement_inside_the_period(self):
        # أول ديسمبر: المقاصة (٢٥ ديسمبر) لم تقع بعد، فالالتزام قائم.
        self.assertEqual(
            _vat_prior_declared_outstanding(self.company, DEC_START, DEC_END, as_of_end=False),
            Decimal("1000.00"),
        )
        # آخر ديسمبر: المقاصة وقعت داخل الفترة، فلا مستحق قائم.
        self.assertEqual(
            _vat_prior_declared_outstanding(self.company, DEC_START, DEC_END, as_of_end=True),
            Decimal("0.00"),
        )


class ReopenEarlierReturnAfterLaterOffsetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.earlier = VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=NOV_START,
            period_end=NOV_END,
            net_payable=Decimal("1000.00"),
            status=VatReturn.Status.OFFSET,
            offset_settled_at=timezone.make_aware(datetime.datetime(2026, 11, 28, 10, 0)),
        )
        # إقرار لاحق أُقفل بالمقاصة — كان لا يمنع فتح الأقدم.
        VatReturn.objects.create(
            company=self.company,
            period_key="2026-12",
            period_start=DEC_START,
            period_end=DEC_END,
            net_payable=Decimal("500.00"),
            status=VatReturn.Status.OFFSET,
            offset_settled_at=SETTLED_INSIDE_DECEMBER,
        )

    def test_later_offset_return_blocks_reopening_the_earlier_one(self):
        with self.assertRaises(ValueError):
            reopen_vat_return_by_offset(self.earlier, reason="محاولة فتح إقرار سابق", user=self.user)
        self.earlier.refresh_from_db()
        self.assertEqual(self.earlier.status, VatReturn.Status.OFFSET)
